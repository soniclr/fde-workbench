"""Legacy JSON migration: preview -> preserved copy -> candidate DB -> exact check -> activation."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from .backup import create_backup, file_hash, snapshot_database
from .domain import DomainRules, require, read_json, STATE_KIND, MANAGEMENT, json_text, atomic_text
from .repository import Repository

KEYS = (
    "requirements",
    "iterations",
    "tasks",
    "validations",
    "decisions",
    "deployments",
    "deliveries",
    "activity",
)


def _tree_hashes(root):
    result = {}
    for path in sorted(root.rglob("*")):
        require(not path.is_symlink(), "旧项目含符号链接，请先核对，不自动跟随", 403)
        if path.is_file():
            result[path.relative_to(root).as_posix()] = file_hash(path)
    return result


def _read_source(source, projects_root=None):
    source = Path(source).expanduser()
    require(not source.is_symlink(), "迁移来源不能是符号链接", 403)
    source = source.resolve()
    registry = read_json(source / "已接入项目.json")
    require(
        registry.get("kind") == STATE_KIND and isinstance(registry.get("projects"), list),
        "旧项目注册表格式不支持",
        409,
    )
    base = Path(projects_root).expanduser().resolve() if projects_root else source / "演示项目"
    require(base.is_dir() and not base.is_symlink(), "迁移项目根目录不存在", 404)
    projects, ids, roots = [], set(), set()
    for project in registry["projects"]:
        require(
            isinstance(project, dict) and isinstance(project.get("id"), str) and project["id"],
            "旧项目标识无效",
            409,
        )
        require(project["id"] not in ids, "旧项目标识重复", 409)
        ids.add(project["id"])
        # Rebind an extracted runtime by folder name, never scan stale absolute locations.
        folder = Path(project["root"]).name
        root = base / folder
        require(folder not in ("", ".", "..") and not root.is_symlink(), "旧项目目录无效", 403)
        root = root.resolve()
        require(
            root.is_relative_to(base.resolve()) and root != base.resolve() and root.is_dir(),
            "未找到迁移项目：" + folder,
            404,
        )
        require(str(root) not in roots, "项目目录重复", 409)
        roots.add(str(root))
        state_path = DomainRules.safe_path(root, f"{MANAGEMENT}/管理记录.json", must_exist=True)
        state = read_json(state_path)
        DomainRules._validate_state(state)
        require(state["revision"] >= 0, "旧保存批次无效", 409)
        for relative in _source_paths(state):
            DomainRules.safe_path(root, relative)  # Missing evidence is reported, never fabricated.
        hashes = _tree_hashes(root)
        projects.append(
            {"project": copy.deepcopy(project), "state": state, "source_root": str(root), "files": hashes}
        )
    require(
        registry.get("active_project_id") is None or registry["active_project_id"] in ids,
        "活动项目引用失效",
        409,
    )
    digest = hashlib.sha256(
        json.dumps({"registry": registry, "projects": projects}, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    return source, registry, projects, digest


def _source_paths(state):
    return (
        [v["path"] for r in state["requirements"] for v in r["versions"]]
        + [i["path"] for i in state["iterations"]]
        + [b["path"] for i in state["iterations"] for b in i["builds"]]
        + [
            v["path"]
            for k in ("validations", "decisions", "deployments", "deliveries")
            for v in state[k]
            if v.get("path")
        ]
    )


def preview_legacy(source, projects_root=None):
    source, registry, projects, digest = _read_source(source, projects_root)
    entries = []
    for item in projects:
        state, project, root = item["state"], item["project"], Path(item["source_root"])
        counts = {k: len(state[k]) for k in KEYS}
        counts["requirement_versions"] = sum(len(r["versions"]) for r in state["requirements"])
        counts["builds"] = sum(len(i["builds"]) for i in state["iterations"])
        entries.append(
            {
                "id": project["id"],
                "name": project["name"],
                "old_root": project["root"],
                "source_root": str(root),
                "revision": state["revision"],
                "counts": counts,
                "missing_sources": [p for p in _source_paths(state) if not (root / p).exists()],
            }
        )
    return {
        "format": "fde-legacy-preview-v1",
        "source": str(source),
        "digest": digest,
        "projects": entries,
        "project_count": len(entries),
        "note": "只读预览；应用时复制原件到独立托管目录，核对候选库后切换，旧 JSON 不再写入。",
    }


def import_legacy(
    data_dir, source, projects_root=None, expected_digest=None, managed_folder="legacy-projects"
):
    """Caller holds exclusive data-directory lock; no legacy input is ever modified."""
    require(managed_folder in {"legacy-projects", "演示项目"}, "迁移托管目录无效")
    source, registry, projects, digest = _read_source(source, projects_root)
    require(expected_digest is None or expected_digest == digest, "迁移来源已变化，请重新预览后应用", 409)
    data_dir = Path(data_dir).expanduser().resolve()
    require(
        not data_dir.is_relative_to(source) and not source.is_relative_to(data_dir),
        "迁移来源与目标必须分离",
        409,
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    database = data_dir / "workbench.sqlite3"
    existing = Repository(database)
    try:
        imported = getattr(existing, "has_import", lambda _: False)(digest)
        if imported:
            return {"status": "already_imported", "digest": digest, "projects": len(projects)}
    finally:
        existing.close()
    backup = create_backup(data_dir)
    staging = Path(tempfile.mkdtemp(prefix=".migration-", dir=data_dir))
    managed = data_dir / managed_folder
    require(not managed.is_symlink(), "迁移托管目录不能是符号链接", 403)
    managed.mkdir(exist_ok=True)
    batch = (
        managed / ("import-" + digest[:20])
        if managed_folder != "演示项目"
        else managed / ("import-" + digest[:20])
    )
    moved = False
    try:
        copy_root = staging / "projects"
        copy_root.mkdir()
        for item in projects:
            pid = item["project"]["id"]
            require(
                "/" not in pid and "\\" not in pid and pid not in (".", "..") and not pid.startswith("."),
                "项目标识不能用于目录",
                409,
            )
            shutil.copytree(item["source_root"], copy_root / pid)
            require(_tree_hashes(copy_root / pid) == item["files"], "复制期间原项目变化，请重新预览", 409)
        atomic_text(copy_root / "迁移来源注册表.json", json_text(registry), exclusive=True)
        _, _, _, after_digest = _read_source(source, projects_root)
        require(digest == after_digest, "复制期间来源记录变化，未切换主存", 409)
        candidate = staging / "candidate.sqlite3"
        snapshot_database(database, candidate)
        candidate_repo = Repository(candidate)
        try:
            entries = []
            for item in projects:
                project = copy.deepcopy(item["project"])
                project["root"] = str(batch / project["id"])
                entries.append((project, item["state"]))
            candidate_repo.import_projects(entries, registry.get("active_project_id"), import_id=digest)
            for project, state in entries:
                require(
                    candidate_repo.load(project["id"]) == state, "候选库逐字段对照不一致，未切换主存", 409
                )
        finally:
            candidate_repo.close()
        if batch.exists():
            # Recover a crash after publishing copies but before switching the database.
            require(
                _tree_hashes(batch) == _tree_hashes(copy_root), "迁移暂存目录已存在且内容不同，未覆盖", 409
            )
        else:
            copy_root.rename(batch)
            moved = True
        os.replace(candidate, database)
        atomic_text(
            data_dir / ("migration-" + digest[:20] + ".json"),
            json_text(
                {
                    "format": "fde-migration-result-v1",
                    "status": "imported",
                    "digest": digest,
                    "backup": backup["backup"],
                    "project_count": len(projects),
                    "source": str(source),
                    "checks": ["全部记录逐字段一致", "对象标识保留", "SQLite 外键完整性", "迁移来源保留"],
                }
            ),
        )
        return {"status": "imported", "digest": digest, "projects": len(projects), "backup": backup["backup"]}
    except Exception:
        # Once the candidate is activated, never remove referenced files even if the report fails.
        if moved and (staging / "candidate.sqlite3").exists():
            shutil.rmtree(batch)
        raise
    finally:
        shutil.rmtree(staging)
