"""Application service: SQLite owns state; durable operations reconcile file outputs."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import secrets
import tempfile
import threading
import time

from .domain import (
    DomainRules,
    WorkbenchError,
    require,
    component,
    new_id,
    text_field,
    atomic_text,
    json_text,
    MANAGEMENT,
)
from .repository import Repository
from .project_creation import ProjectCreationMixin
from .project_scaffold import write_scaffold


class WorkbenchService(ProjectCreationMixin, DomainRules):
    def __init__(self, data_dir, mode="personal"):
        require(mode in {"personal", "demo"}, "工作模式不正确")
        raw = Path(data_dir).expanduser()
        require(not raw.is_symlink(), "数据目录不能是符号链接", 403)
        self.data_dir = raw.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.mode = mode
        self.projects_root = self.data_dir / "演示项目"
        self.lock = threading.RLock()
        self.previews = {}
        self.token = secrets.token_urlsafe(32)
        self.repository = Repository(self.data_dir / "workbench.sqlite3")
        self.repository.ensure_mode(mode)
        for name in ("attachments", "backups", "logs", "exports"):
            require(not (self.data_dir / name).is_symlink(), "用户数据子目录不能是符号链接", 403)
            (self.data_dir / name).mkdir(exist_ok=True)
        if mode == "demo":
            self.demo()

    def close(self):
        close = getattr(self.repository, "close", None)
        if close:
            close()

    def _registry(self):
        return self.repository.registry()

    def _project_root(self, raw):
        require(isinstance(raw, str) and raw.strip(), "请输入具体项目文件夹路径")
        path = Path(raw.strip()).expanduser()
        require(not path.is_symlink(), "项目根目录不能是符号链接", 403)
        root = path.resolve()
        require(root.is_dir(), "项目目录不存在，请重新定位；管理记录仍在数据库中", 404)
        require(root != Path(root.anchor) and root != Path.home(), "请选择具体项目目录")
        if self.mode == "demo":
            require(
                root.is_relative_to(self.projects_root.resolve()) and root != self.projects_root.resolve(),
                "演示模式只允许演示数据目录内的模拟项目",
                403,
            )
        require(
            (root / "02需求").is_dir() or (root / "04开发情况").is_dir(),
            "项目需要包含“02需求”或“04开发情况”目录",
        )
        return root

    def _project(self, project_id=None):
        registry = self._registry()
        project_id = project_id or registry.get("active_project_id")
        project = next((p for p in registry["projects"] if p["id"] == project_id), None)
        require(project is not None, "请先预览并接入项目目录", 404)
        registered = Path(project["root"])
        require(registered.resolve() == registered, "项目目录位置发生变化，请重新定位", 409)
        return registry, project, self._project_root(project["root"])

    def _load(self, root):
        project = next((p for p in self._registry()["projects"] if p["root"] == str(root)), None)
        require(project, "目录尚未注册", 404)
        return self.repository.load(project["id"])

    def _runtime_info(self):
        from .database import schema_status

        return {
            "app_version": (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip(),
            "schema_version": schema_status(self.data_dir / "workbench.sqlite3").get("revision"),
            "data_root": str(self.data_dir),
            "mode": self.mode,
            "storage": "SQLite",
        }

    def state(self, project_id=None):
        with self.lock:
            registry = self._registry()
            common = {
                "projects": registry["projects"],
                "runtime": self._runtime_info(),
                "archived_projects": self.repository.archived_projects(),
            }
            if not registry["projects"]:
                return {
                    **self.empty_state(""),
                    **common,
                    "active_project": None,
                    "tree": [],
                    "unmapped_candidates": [],
                    "warnings": [],
                    "save_status": "ready",
                }
            pid = project_id or registry.get("active_project_id")
            project = self._find(registry["projects"], pid, "项目")
            stored = self.repository.load(pid)
            warnings, tree = [], []
            try:
                _, _, root = self._project(pid)
                tree, warnings = self.scan(root)
            except WorkbenchError as exc:
                warnings.append(str(exc))
            linked = {v["path"] for r in stored["requirements"] for v in r["versions"]}
            linked.update(i["path"] for i in stored["iterations"])
            linked.update(b["path"] for i in stored["iterations"] for b in i["builds"])
            candidates = [
                c
                for c in self.candidates(tree)
                if c["path"] not in linked
                and not any(p.startswith(c["path"].rstrip("/") + "/") for p in linked)
            ]
            pending = self.repository.pending_operations(pid)
            if pending:
                warnings.append("管理状态已保存，文件输出待重试。请使用“重试文件输出”或 retry-exports 命令。")
            return {
                **stored,
                **common,
                "context": self.context(stored),
                "active_project": project,
                "tree": tree,
                "unmapped_candidates": candidates,
                "warnings": warnings,
                "saved_to": str(self.data_dir / "workbench.sqlite3"),
                "save_status": "pending_files" if pending else "saved",
                "pending_operations": pending,
            }

    def portfolio(self):
        with self.lock:
            registry = self._registry()
            projects = []
            for project in registry["projects"]:
                state = self.repository.load(project["id"])
                try:
                    self._project(project["id"])
                    available, error = True, ""
                except WorkbenchError as exc:
                    available, error = False, str(exc)
                projects.append(
                    {
                        **project,
                        **{
                            k: state[k]
                            for k in (
                                "requirements",
                                "iterations",
                                "tasks",
                                "validations",
                                "decisions",
                                "deployments",
                                "deliveries",
                                "revision",
                            )
                        },
                        "context": self.context(state),
                        "activity": state["activity"][-10:],
                        "available": available,
                        "error": error,
                    }
                )
            return {
                "projects": projects,
                "active_project_id": registry.get("active_project_id"),
                "runtime": self._runtime_info(),
                "archived_projects": self.repository.archived_projects(),
            }

    def remove_project(self, project_id, revision):
        with self.lock:
            self.repository.archive_project(project_id, revision)
            return self.state()

    def restore_project(self, project_id, revision):
        with self.lock:
            self.repository.restore_project(project_id, revision)
            return self.state(project_id)

    def select(self, project_id):
        with self.lock:
            self.repository.select(project_id)
            return self.state(project_id)

    def preview(self, raw_path):
        with self.lock:
            root = self._project_root(raw_path)
            require(not root.is_relative_to(self.data_dir / "backups"), "不能接入备份目录", 403)
            tree, warnings = self.scan(root)
            token = secrets.token_urlsafe(24)
            self.previews[token] = {"root": str(root), "created": time.monotonic()}
            return {
                "preview_token": token,
                "root": str(root),
                "name": root.name,
                "tree": tree,
                "candidates": self.candidates(tree),
                "warnings": warnings,
                "will_create": ["SQLite 项目登记", "用户数据目录/exports 下的派生阅读稿"],
                "will_not_overwrite": ["项目原件", "已有管理记录.json"],
                "note": "接入不导入旧 JSON。已有状态请使用 migrate 预览导入；新建业务版本时才写入明确的项目目录。",
            }

    def connect(self, preview_token, name=None, demo=False):
        with self.lock:
            preview = self.previews.get(preview_token)
            require(
                preview
                and preview.get("kind", "connect") == "connect"
                and time.monotonic() - preview["created"] < 1800,
                "预览已失效，请重新预览",
                409,
            )
            root = self._project_root(preview["root"])
            registry = self._registry()
            archived = next((p for p in self.repository.archived_projects() if p["root"] == str(root)), None)
            require(not archived, "该项目已从工作台移除，请在项目管理的已移除列表恢复，历史记录仍保留", 409)
            existing = next((p for p in registry["projects"] if p["root"] == str(root)), None)
            if existing:
                return self.select(existing["id"])
            require(
                not (root / MANAGEMENT / "管理记录.json").exists(),
                "该目录有旧 JSON 主记录，请先通过 migrate 预览导入，避免两套主存",
                409,
            )
            project = {
                "id": new_id("project"),
                "name": component(name or root.name),
                "root": str(root),
                "demo": self.mode == "demo",
            }
            state = self.empty_state(project["name"])
            state["activity"].append(
                {
                    "sequence": 1,
                    "type": "connect",
                    "summary": "确认接入指定目录",
                    "detail": "原交付目录保留，管理主存为 SQLite",
                }
            )
            self.repository.import_projects([(project, state)], project["id"])
            self.previews.pop(preview_token, None)
            return self.state(project["id"])

    def rebind(self, project_id, preview_token):
        with self.lock:
            preview = self.previews.get(preview_token)
            require(
                preview
                and preview.get("kind", "connect") == "connect"
                and time.monotonic() - preview["created"] < 1800,
                "重新定位预览已失效",
                409,
            )
            root = self._project_root(preview["root"])
            require(not self.repository.pending_operations(project_id), "请先完成原目录的待重试文件操作", 409)
            stored = self.repository.load(project_id)
            missing = []
            for relative in self._source_paths(stored):
                if not self.safe_path(root, relative).exists():
                    missing.append(relative)
            require(not missing, "新目录缺少历史来源：" + "；".join(missing[:5]), 409)
            self.repository.rebind(project_id, str(root))
            self.previews.pop(preview_token, None)
            return self.state(project_id)

    @staticmethod
    def _source_paths(state):
        paths = [v["path"] for r in state["requirements"] for v in r["versions"]]
        paths += [i["path"] for i in state["iterations"]]
        paths += [b["path"] for i in state["iterations"] for b in i["builds"]]
        paths += [
            v["path"]
            for k in ("validations", "decisions", "deployments", "deliveries")
            for v in state[k]
            if v.get("path")
        ]
        return paths

    def action(self, project_id, revision, action_type, payload):
        require(isinstance(payload, dict), "payload 必须是对象")
        with self.lock:
            _, _, root = self._project(project_id)
            require(
                not self.repository.pending_operations(project_id),
                "有文件输出待重试，请先处理再继续保存",
                409,
            )
            current = self.repository.load(project_id)
            require(
                type(revision) is int and revision == current["revision"],
                "记录已被其他页面更新，请刷新后再保存",
                409,
            )
            updated = copy.deepcopy(current)
            docs, directories = [], []
            summary = self._apply(root, updated, action_type, payload, docs, directories)
            for relative in directories:
                require(not self.safe_path(root, relative).exists(), "同名业务目录已存在，未覆盖", 409)
            for relative, _ in docs:
                require(not self.safe_path(root, relative).exists(), "同名业务文件已存在，未覆盖", 409)
            updated["revision"] += 1
            updated["activity"].append(
                {
                    "sequence": len(updated["activity"]) + 1,
                    "revision": updated["revision"],
                    "type": action_type,
                    "summary": summary,
                    "detail": text_field(payload, "note", required=False, limit=20000),
                }
            )
            self._validate_state(updated)
            operation = {
                "id": new_id("operation"),
                "project_id": project_id,
                "root": str(root),
                "docs": docs,
                "directories": directories,
                "revision": updated["revision"],
            }
            self.repository.save(project_id, revision, updated, operation)
            self.retry_exports(project_id)
            return self.state(project_id)

    def _write_operation(self, operation):
        if operation.get("kind") == "create_project":
            root = self._prepare_created_root(operation)
            result = write_scaffold(root, operation["directories"], operation["docs"])
            require(not result["errors"], result["errors"][0]["error"] if result["errors"] else "文件输出失败", 409)
            self._export(operation["project_id"])
            return
        _, _, root = self._project(operation["project_id"])
        require(str(root) == operation["root"], "操作原目录变化，请恢复原位置后重试", 409)
        for relative, content in operation["docs"]:
            path = self.safe_path(root, relative)
            if path.exists():
                require(
                    path.is_file() and path.read_bytes() == content.encode("utf-8"),
                    "输出位置有不同内容，未覆盖；请核对后重试：" + relative,
                    409,
                )
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                self.safe_path(root, relative)
                atomic_text(path, content, exclusive=True)
        self._export(operation["project_id"])

    def retry_exports(self, project_id=None):
        with self.lock:
            for operation in self.repository.pending_operations(project_id):
                try:
                    self._write_operation(operation)
                except (OSError, WorkbenchError) as exc:
                    self.repository.finish_operation(operation["id"], error=str(exc))
                else:
                    self.repository.finish_operation(operation["id"])
            return self.state(project_id) if project_id else self.portfolio()

    def _export(self, project_id):
        state = self.repository.load(project_id)
        require(not (self.data_dir / "exports").is_symlink(), "导出根目录不能是符号链接", 403)
        directory = self.data_dir / "exports" / project_id
        require(not directory.is_symlink(), "导出目录不能是符号链接", 403)
        directory.mkdir(exist_ok=True)
        exported = {
            "export_format": "fde-sqlite-export-v1",
            "schema_version": self._runtime_info()["schema_version"],
            "project_id": project_id,
            "revision": state["revision"],
            "state": state,
        }
        atomic_text(directory / "管理记录.导出.json", json_text(exported))
        lines = [
            "# FDE 项目阅读稿",
            "",
            "SQLite 为唯一主存。导出格式 fde-sqlite-export-v1；保存批次 " + str(state["revision"]),
            "",
            "## 项目判断",
            "",
            json.dumps(self.context(state), ensure_ascii=False, indent=2),
            "",
            "## 行动",
            "",
        ]
        for task in state["tasks"]:
            lines += ["- " + task["title"] + "｜" + task["owner"] + "｜" + task["status"], ""]
        lines += ["## 版本与证据", "", "完整固定引用见同目录 JSON 导出；本稿不接受回写。", ""]
        atomic_text(directory / "阅读稿.md", "\n".join(lines))

    def demo(self):
        require(self.mode == "demo", "正式模式不自动加载演示项目，请使用独立 --mode demo 数据目录", 403)
        with self.lock:
            registry = self.repository.registry(include_archived=True)
            if registry["projects"]:
                return self.state()
            from .transfer import import_legacy
            from legacy.demo.app.server import WorkbenchStore
            from legacy.demo.app.seed_demo import ensure_demo

            with tempfile.TemporaryDirectory(prefix="fde-demo-seed-") as temp:
                legacy = WorkbenchStore(Path(temp) / "runtime")
                # Frozen demo fixtures are used only to build an isolated migration source.
                ensure_demo(legacy)
                import_legacy(self.data_dir, legacy.data_dir, expected_digest=None, managed_folder="演示项目")
            self.close()
            self.repository = Repository(self.data_dir / "workbench.sqlite3")
            return self.state()
