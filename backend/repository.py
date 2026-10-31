"""Transactional persistence of the workbench's explicit business entities."""

from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path
import copy
from sqlalchemy import select, insert, update, delete, func
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from backend import models as m
from backend.database import initialize_database
from backend.domain import WorkbenchError, require, DomainRules

STATE_KIND = "fde-local-workbench-v1"
COLLECTIONS = (
    "requirements",
    "iterations",
    "tasks",
    "validations",
    "decisions",
    "deployments",
    "deliveries",
    "activity",
)
REFERENCE_KEYS = {
    "iterations": "requirementVersions",
    "builds": "requirementVersions",
    "tasks": "requirement_version_ids",
    "validations": "requirementVersions",
    "deliveries": "requirementVersions",
}
ACTIVITY_FIELDS = ("sequence", "revision", "type", "summary", "detail")


def now():
    return datetime.now(timezone.utc).isoformat()


def packed(value, fields, omit=()):
    known = set(fields) | set(omit)
    return {
        **{key: value.get(key) for key in fields},
        "extra": {key: copy.deepcopy(item) for key, item in value.items() if key not in known},
        "present": list(value),
    }


def unpacked(row, fields):
    result = copy.deepcopy(row["extra"])
    for key in fields:
        if key in row["present"]:
            result[key] = row[key]
    return result


class Repository:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        # Pass the caller's original path through the symlink check.
        if Path(db_path).is_symlink():
            raise WorkbenchError("数据库不能是符号链接", 409)
        self.engine = initialize_database(self.db_path)

    def close(self):
        self.engine.dispose()

    @contextmanager
    def _write(self):
        # Serialize writers before loading previous state. This gives the revision
        # check and all normalized writes one SQLite transaction boundary.
        with self.engine.connect() as connection:
            try:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                yield connection
                connection.commit()
            except IntegrityError as exc:
                connection.rollback()
                raise WorkbenchError("记录标识重复或项目版本关联失效，整个保存已回滚", 409) from exc
            except SQLAlchemyError as exc:
                connection.rollback()
                raise WorkbenchError("数据库保存失败，整个事务已回滚，请核对后重试", 409) from exc
            except BaseException:
                connection.rollback()
                raise

    def ensure_mode(self, mode):
        require(mode in ("personal", "demo"), "未知运行模式", 409)
        with self._write() as connection:
            settings = connection.execute(select(m.settings)).mappings().first()
            if settings is None:
                connection.execute(insert(m.settings).values(id=1, mode=mode))
            else:
                require(
                    settings["mode"] in (None, mode), "该用户库已绑定其他模式，拒绝混用演示与正式数据", 409
                )
                connection.execute(update(m.settings).where(m.settings.c.id == 1).values(mode=mode))

    @staticmethod
    def _registry_project(row):
        result = {
            **copy.deepcopy(row["registry_extra"]),
            "id": row["id"],
            "name": row["name"],
            "root": row["root"],
            "demo": bool(row["demo"]),
        }
        if row["archived"]:
            result.update(archived=True, archived_at=row["archived_at"], revision=row["revision"])
        return result

    def registry(self, include_archived=False):
        with self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN")
            query = select(m.projects).order_by(m.projects.c.position)
            if not include_archived:
                query = query.where(m.projects.c.archived.is_(False))
            projects = [self._registry_project(row) for row in connection.execute(query).mappings()]
            settings = connection.execute(select(m.settings)).mappings().first()
            return {
                "kind": STATE_KIND,
                "projects": projects,
                "active_project_id": settings["active_project_id"] if settings else None,
            }

    def archived_projects(self):
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(m.projects).where(m.projects.c.archived.is_(True)).order_by(m.projects.c.position)
            ).mappings()
            return [self._registry_project(row) for row in rows]

    @staticmethod
    def _active_project(connection, project_id):
        row = connection.execute(select(m.projects).where(m.projects.c.id == project_id)).mappings().first()
        require(row is not None, "项目不存在，请重新读取", 404)
        require(not row["archived"], "项目已从工作台移除，请先恢复项目", 409)
        return row

    def has_import(self, import_id):
        with self.engine.connect() as connection:
            return (
                connection.execute(select(m.imports.c.id).where(m.imports.c.id == import_id)).first()
                is not None
            )

    def _rows(self, connection, table, project_id):
        return list(
            connection.execute(
                select(table).where(table.c.project_id == project_id).order_by(table.c.position)
            ).mappings()
        )

    def load(self, project_id):
        with self.engine.connect() as connection:
            # Multiple entity SELECTs must observe one consistent snapshot even
            # when a different local process commits between them.
            connection.exec_driver_sql("BEGIN")
            return self._load(connection, project_id)

    def _load(self, connection, project_id):
        row = connection.execute(select(m.projects).where(m.projects.c.id == project_id)).mappings().first()
        require(row is not None, "项目不存在，请重新读取", 404)
        result = copy.deepcopy(row["state_extra"])
        for key in ("kind", "project_name", "revision"):
            if key in row["state_present"]:
                result[key] = row[key]
        c = (
            connection.execute(select(m.context).where(m.context.c.project_id == project_id))
            .mappings()
            .first()
        )
        if c is not None and "context" in row["state_present"]:
            result["context"] = unpacked(c, m.CONTEXT_FIELDS)
        entity_rows = {name: self._rows(connection, table, project_id) for name, table in m.TABLES.items()}
        entities = {
            name: {r["id"]: unpacked(r, ("id", *m.SPECS[name])) for r in rows}
            for name, rows in entity_rows.items()
        }
        for r in entity_rows["requirements"]:
            entities["requirements"][r["id"]]["versions"] = [
                entities["requirement_versions"][v["id"]]
                for v in entity_rows["requirement_versions"]
                if v["requirement_id"] == r["id"]
            ]
        for r in entity_rows["iterations"]:
            entities["iterations"][r["id"]]["builds"] = [
                entities["builds"][b["id"]] for b in entity_rows["builds"] if b["iteration_id"] == r["id"]
            ]
        for name, ref_key in REFERENCE_KEYS.items():
            refs = self._rows(connection, m.REF_TABLES[name], project_id)
            for r in entity_rows[name]:
                if ref_key in r["present"]:
                    entities[name][r["id"]][ref_key] = [
                        v["version_id"] for v in refs if v["owner_id"] == r["id"]
                    ]
        for name in ("tasks", "validations", "deployments", "deliveries"):
            for r in entity_rows[name]:
                obj = entities[name][r["id"]]
                if name == "tasks" and "iteration_id" in r["present"]:
                    obj["iteration_id"] = r["iteration_id"]
                for source, column in (
                    ("build", "build_id"),
                    ("candidateBuild", "candidate_build_id"),
                    ("actualBuild", "actual_build_id"),
                ):
                    if column in r and source in r["present"]:
                        obj[source] = r[column]
        for key in COLLECTIONS:
            if key == "activity":
                result[key] = [
                    unpacked(a, ACTIVITY_FIELDS) for a in self._rows(connection, m.activity, project_id)
                ]
            else:
                result[key] = [entities[key][r["id"]] for r in entity_rows[key]]
        return result

    def _store_entities(self, connection, project_id, state):
        # Explicit insertion order ensures all referenced identities exist before
        # association rows; cleanup reverses that order in _clear_entities.
        if "context" in state:
            connection.execute(
                insert(m.context).values(project_id=project_id, **packed(state["context"], m.CONTEXT_FIELDS))
            )
        all_objects = {key: list(state[key]) for key in COLLECTIONS if key != "activity"}
        all_objects["requirement_versions"] = [
            (v, r["id"]) for r in state["requirements"] for v in r["versions"]
        ]
        all_objects["builds"] = [(b, i["id"]) for i in state["iterations"] for b in i["builds"]]
        for name in (
            "requirements",
            "requirement_versions",
            "iterations",
            "builds",
            "tasks",
            "validations",
            "decisions",
            "deployments",
            "deliveries",
        ):
            for position, item in enumerate(all_objects[name]):
                parent_id = None
                if name in ("requirement_versions", "builds"):
                    item, parent_id = item
                fields = ("id", *m.SPECS[name])
                omit = {
                    "requirements": ("versions",),
                    "iterations": ("builds", "requirementVersions"),
                    "builds": ("requirementVersions",),
                    "tasks": ("requirement_version_ids", "iteration_id"),
                    "validations": ("requirementVersions", "build"),
                    "deployments": ("build", "candidateBuild", "actualBuild"),
                    "deliveries": ("build", "candidateBuild", "actualBuild", "requirementVersions"),
                }.get(name, ())
                record = packed(item, fields, omit)
                record.update(project_id=project_id, position=position)
                if name == "requirement_versions":
                    record["requirement_id"] = parent_id
                if name == "builds":
                    record["iteration_id"] = parent_id
                if name == "tasks":
                    record["iteration_id"] = item.get("iteration_id")
                if name in ("validations", "deployments", "deliveries"):
                    record["build_id"] = item.get("build")
                if name in ("deployments", "deliveries"):
                    record["candidate_build_id"] = item.get("candidateBuild")
                    record["actual_build_id"] = item.get("actualBuild")
                connection.execute(insert(m.TABLES[name]).values(**record))
        for name, ref_key in REFERENCE_KEYS.items():
            objects = all_objects[name]
            for item in objects:
                if name == "builds":
                    item = item[0]
                refs = item.get(ref_key, [])
                require(
                    isinstance(refs, list) and len(set(refs)) == len(refs), "需求版本引用重复或格式无效", 409
                )
                for position, version_id in enumerate(refs):
                    connection.execute(
                        insert(m.REF_TABLES[name]).values(
                            project_id=project_id,
                            owner_id=item["id"],
                            version_id=version_id,
                            position=position,
                        )
                    )
        for validation in state["validations"]:
            for version_id in validation["requirementVersions"]:
                connection.execute(
                    insert(m.validation_build_refs).values(
                        project_id=project_id,
                        validation_id=validation["id"],
                        build_id=validation["build"],
                        version_id=version_id,
                    )
                )
        for position, activity in enumerate(state["activity"]):
            connection.execute(
                insert(m.activity).values(
                    project_id=project_id, position=position, **packed(activity, ACTIVITY_FIELDS)
                )
            )

    def _clear_entities(self, connection, project_id):
        tables = [
            m.validation_build_refs,
            *m.REF_TABLES.values(),
            m.activity,
            m.context,
            *(
                m.TABLES[k]
                for k in (
                    "validations",
                    "tasks",
                    "deployments",
                    "deliveries",
                    "decisions",
                    "builds",
                    "iterations",
                    "requirement_versions",
                    "requirements",
                )
            ),
        ]
        for table in tables:
            connection.execute(delete(table).where(table.c.project_id == project_id))

    def import_projects(self, projects, active_project_id=None, import_id=None, operations=None):
        with self._write() as connection:
            if import_id and connection.execute(select(m.imports).where(m.imports.c.id == import_id)).first():
                return {"imported": 0, "duplicate": True, "import_id": import_id}
            start = connection.execute(select(func.count()).select_from(m.projects)).scalar_one()
            for position, (project, state) in enumerate(projects, start=start):
                DomainRules._validate_state(state)
                require(
                    type(state["revision"]) is int and state["revision"] >= 0, "保存批次必须为非负整数", 409
                )
                connection.execute(
                    insert(m.projects).values(
                        id=project["id"],
                        name=project["name"],
                        root=project["root"],
                        demo=bool(project.get("demo", False)),
                        position=position,
                        registry_extra={
                            k: v for k, v in project.items() if k not in ("id", "name", "root", "demo")
                        },
                        kind=state["kind"],
                        project_name=state.get("project_name"),
                        revision=state["revision"],
                        state_present=list(state),
                        state_extra={
                            k: v
                            for k, v in state.items()
                            if k not in (*COLLECTIONS, "context", "kind", "project_name", "revision")
                        },
                    )
                )
                self._store_entities(connection, project["id"], state)
            settings = connection.execute(select(m.settings)).mappings().first()
            if settings is None:
                active = active_project_id or (projects[0][0]["id"] if projects else None)
                connection.execute(insert(m.settings).values(id=1, active_project_id=active))
            elif active_project_id is not None or (not settings["active_project_id"] and projects):
                active = active_project_id or projects[0][0]["id"]
                connection.execute(
                    update(m.settings).where(m.settings.c.id == 1).values(active_project_id=active)
                )
            imported_states = {project["id"]: state for project, state in projects}
            for operation in operations or []:
                require(isinstance(operation, dict) and operation.get("id"), "文件操作缺少幂等标识", 409)
                project_id = operation.get("project_id")
                require(project_id in imported_states, "文件操作必须属于本次登记的项目", 409)
                state = imported_states[project_id]
                revision = operation.get("revision", state["revision"])
                require(
                    type(revision) is int and revision == state["revision"], "文件操作批次与项目不一致", 409
                )
                connection.execute(
                    insert(m.operations).values(
                        id=operation["id"],
                        project_id=project_id,
                        revision=revision,
                        status="pending",
                        payload=copy.deepcopy(operation),
                        error=None,
                    )
                )
            if import_id:
                connection.execute(insert(m.imports).values(id=import_id, created_at=now()))
            return {"imported": len(projects), "duplicate": False, "import_id": import_id}

    def save(self, project_id, before_revision, after_state, operation=None):
        DomainRules._validate_state(after_state)
        require(
            type(before_revision) is int and after_state["revision"] == before_revision + 1,
            "保存批次必须连续递增",
            409,
        )
        with self._write() as connection:
            self._active_project(connection, project_id)
            before = self._load(connection, project_id)
            require(
                before["revision"] == before_revision, "记录已被其他页面更新，请刷新后再保存，避免覆盖", 409
            )
            # Requirement and iteration versions are historical identities. An
            # old build must keep the same meaning as well as the same IDs.
            old_versions = {(r["id"], v["id"]): v for r in before["requirements"] for v in r["versions"]}
            new_versions = {(r["id"], v["id"]): v for r in after_state["requirements"] for v in r["versions"]}
            require(
                all(new_versions.get(key) == value for key, value in old_versions.items()),
                "历史需求版本不可改写或移动，请登记新版本",
                409,
            )
            old_iterations = {
                i["id"]: {k: v for k, v in i.items() if k != "builds"} for i in before["iterations"]
            }
            new_iterations = {
                i["id"]: {k: v for k, v in i.items() if k != "builds"} for i in after_state["iterations"]
            }
            require(
                all(new_iterations.get(key) == value for key, value in old_iterations.items()),
                "历史迭代范围不可改写，请登记新范围版本",
                409,
            )
            # Builds and validations are historical snapshots. New requirements
            # cannot retroactively change their fixed scope or evidence.
            old_builds = {(i["id"], b["id"]): b for i in before["iterations"] for b in i["builds"]}
            new_builds = {(i["id"], b["id"]): b for i in after_state["iterations"] for b in i["builds"]}
            require(
                all(new_builds.get(k) == v for k, v in old_builds.items()),
                "历史构建不可改写，请登记新构建",
                409,
            )
            old_checks = {v["id"]: v for v in before["validations"]}
            new_checks = {v["id"]: v for v in after_state["validations"]}
            require(
                all(new_checks.get(k) == v for k, v in old_checks.items()),
                "历史验证不可改写，请登记新批次",
                409,
            )
            affected = connection.execute(
                update(m.projects)
                .where(m.projects.c.id == project_id, m.projects.c.revision == before_revision)
                .values(
                    revision=after_state["revision"],
                    project_name=after_state.get("project_name"),
                    kind=after_state["kind"],
                    state_present=list(after_state),
                    state_extra={
                        k: v
                        for k, v in after_state.items()
                        if k not in (*COLLECTIONS, "context", "kind", "project_name", "revision")
                    },
                )
            ).rowcount
            require(affected == 1, "记录已被其他页面更新，请刷新后重试", 409)
            self._clear_entities(connection, project_id)
            self._store_entities(connection, project_id, after_state)
            connection.execute(
                insert(m.audit).values(
                    id=uuid4().hex,
                    project_id=project_id,
                    revision=after_state["revision"],
                    actor="local-user",
                    created_at=now(),
                    evidence=after_state.get("context", {}).get("evidence", ""),
                    before=before,
                    after=after_state,
                )
            )
            if operation:
                require(operation.get("id"), "文件操作缺少幂等标识", 409)
                connection.execute(
                    insert(m.operations).values(
                        id=operation["id"],
                        project_id=project_id,
                        revision=after_state["revision"],
                        status="pending",
                        payload=copy.deepcopy(operation),
                        error=None,
                    )
                )

    def select(self, project_id):
        with self._write() as connection:
            self._active_project(connection, project_id)
            self._select(connection, project_id)

    @staticmethod
    def _select(connection, project_id):
        if connection.execute(select(m.settings.c.id)).first():
            connection.execute(
                update(m.settings).where(m.settings.c.id == 1).values(active_project_id=project_id)
            )
        else:
            connection.execute(insert(m.settings).values(id=1, active_project_id=project_id))

    def archive_project(self, project_id, revision):
        return self._change_project_lifecycle(project_id, revision, archived=True)

    def restore_project(self, project_id, revision):
        return self._change_project_lifecycle(project_id, revision, archived=False)

    def _change_project_lifecycle(self, project_id, revision, archived):
        require(type(revision) is int and revision >= 0, "保存批次必须为非负整数", 409)
        with self._write() as connection:
            project = (
                connection.execute(select(m.projects).where(m.projects.c.id == project_id)).mappings().first()
            )
            require(project is not None, "项目不存在，请重新读取", 404)
            require(project["revision"] == revision, "项目已被其他页面更新，请重新读取后再操作", 409)
            require(
                bool(project["archived"]) != archived,
                "项目已移除，请从已移除列表恢复" if archived else "项目已恢复，无需重复恢复",
                409,
            )
            if archived:
                require(
                    connection.execute(
                        select(m.operations.c.id).where(
                            m.operations.c.project_id == project_id, m.operations.c.status == "pending"
                        )
                    ).first()
                    is None,
                    "项目有文件输出待重试，请完成后再移除",
                    409,
                )
            before = self._load(connection, project_id)
            after = copy.deepcopy(before)
            after["revision"] = revision + 1
            timestamp = now()
            event = {
                "sequence": len(after["activity"]) + 1,
                "revision": after["revision"],
                "type": "archive_project" if archived else "restore_project",
                "summary": "从工作台移除项目（保留文件与历史）" if archived else "恢复项目到工作台",
                "detail": "操作仅改变工作台中的展示与可操作状态；项目目录、对象标识和固定版本关系保留。",
                "actor": "local-user",
                "created_at": timestamp,
            }
            after["activity"].append(event)
            archived_at = timestamp if archived else None
            affected = connection.execute(
                update(m.projects)
                .where(
                    m.projects.c.id == project_id,
                    m.projects.c.revision == revision,
                    m.projects.c.archived.is_(not archived),
                )
                .values(archived=archived, archived_at=archived_at, revision=after["revision"])
            ).rowcount
            require(affected == 1, "项目已被其他页面更新，请重新读取后再操作", 409)
            connection.execute(
                insert(m.activity).values(
                    project_id=project_id, position=len(before["activity"]), **packed(event, ACTIVITY_FIELDS)
                )
            )
            connection.execute(
                insert(m.audit).values(
                    id=uuid4().hex,
                    project_id=project_id,
                    revision=after["revision"],
                    actor="local-user",
                    created_at=timestamp,
                    evidence="用户确认移除并保留资料" if archived else "用户确认恢复已移除项目",
                    before={
                        "archived": bool(project["archived"]),
                        "archived_at": project["archived_at"],
                        "root": project["root"],
                        "state": before,
                    },
                    after={
                        "archived": archived,
                        "archived_at": archived_at,
                        "root": project["root"],
                        "state": after,
                    },
                )
            )
            if archived:
                settings = connection.execute(select(m.settings)).mappings().first()
                if settings is None or settings["active_project_id"] == project_id:
                    fallback = connection.execute(
                        select(m.projects.c.id)
                        .where(m.projects.c.archived.is_(False))
                        .order_by(m.projects.c.position)
                        .limit(1)
                    ).scalar_one_or_none()
                    self._select(connection, fallback)
            else:
                self._select(connection, project_id)
            return {
                "id": project_id,
                "archived": archived,
                "archived_at": archived_at,
                "revision": after["revision"],
            }

    def rebind(self, project_id, root):
        with self._write() as connection:
            self._active_project(connection, project_id)
            before = self._load(connection, project_id)
            project = (
                connection.execute(select(m.projects).where(m.projects.c.id == project_id)).mappings().one()
            )
            new_root = str(root)
            if project["root"] == new_root:
                return
            require(
                connection.execute(
                    select(m.operations.c.id).where(
                        m.operations.c.project_id == project_id, m.operations.c.status == "pending"
                    )
                ).first()
                is None,
                "请先完成原目录的待重试文件操作",
                409,
            )
            after = copy.deepcopy(before)
            after["revision"] += 1
            event = {
                "sequence": len(after["activity"]) + 1,
                "revision": after["revision"],
                "type": "rebind_project",
                "summary": "确认重新定位项目目录",
                "detail": "来源目录：" + project["root"] + "\n确认的新目录：" + new_root,
            }
            after["activity"].append(event)
            affected = connection.execute(
                update(m.projects)
                .where(m.projects.c.id == project_id, m.projects.c.revision == before["revision"])
                .values(root=new_root, revision=after["revision"])
            ).rowcount
            require(affected == 1, "项目已被其他页面更新，请重新定位", 409)
            connection.execute(
                insert(m.activity).values(
                    project_id=project_id, position=len(before["activity"]), **packed(event, ACTIVITY_FIELDS)
                )
            )
            connection.execute(
                insert(m.audit).values(
                    id=uuid4().hex,
                    project_id=project_id,
                    revision=after["revision"],
                    actor="local-user",
                    created_at=now(),
                    evidence="用户预览后确认重新定位项目目录",
                    before={"root": project["root"], "state": before},
                    after={"root": new_root, "state": after},
                )
            )

    def pending_operations(self, project_id=None):
        with self.engine.connect() as connection:
            query = select(m.operations).where(m.operations.c.status == "pending")
            if project_id is not None:
                query = query.where(m.operations.c.project_id == project_id)
            return [
                {
                    **copy.deepcopy(r["payload"]),
                    "id": r["id"],
                    "project_id": r["project_id"],
                    "revision": r["revision"],
                    "status": r["status"],
                    "error": r["error"],
                }
                for r in connection.execute(query.order_by(m.operations.c.revision)).mappings()
            ]

    def finish_operation(self, operation_id, error=None):
        with self._write() as connection:
            connection.execute(
                update(m.operations)
                .where(m.operations.c.id == operation_id)
                .values(status="pending" if error is not None else "complete", error=error)
            )
