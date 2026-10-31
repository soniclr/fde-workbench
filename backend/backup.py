"""Consistent SQLite snapshots with verified manifests; external delivery files stay external."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path, PurePosixPath
import secrets
import shutil
import sqlite3
import tempfile

from .domain import require, atomic_text, json_text

MANAGED_FOLDERS = ("attachments", "演示项目", "legacy-projects")


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_database(source, destination):
    source, destination = Path(source), Path(destination)
    require(source.is_file() and not source.is_symlink(), "数据库不存在或不是实际文件", 409)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)
            require(
                dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "数据库快照完整性检查失败", 409
            )
            require(not dst.execute("PRAGMA foreign_key_check").fetchall(), "数据库引用完整性检查失败", 409)


def _copy_managed(source, target):
    require(not source.is_symlink(), "备份范围含符号链接，停止而不猜测目标", 409)
    for item in source.rglob("*"):
        require(not item.is_symlink(), "备份范围含符号链接，停止而不猜测目标", 409)
    shutil.copytree(source, target)


def create_backup(data_dir):
    """Caller holds the data-directory process lock to keep managed files stable."""
    data_dir = Path(data_dir).resolve()
    from .database import schema_status

    status = schema_status(data_dir / "workbench.sqlite3")
    backup_dir = data_dir / "backups"
    require(not backup_dir.is_symlink(), "备份目录不能是符号链接", 403)
    backup_dir.mkdir(exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".backup-", dir=backup_dir))
    destination = backup_dir / ("snapshot-" + secrets.token_hex(8))
    try:
        snapshot_database(data_dir / "workbench.sqlite3", temporary / "workbench.sqlite3")
        for name in MANAGED_FOLDERS:
            if (data_dir / name).exists():
                _copy_managed(data_dir / name, temporary / name)
        manifest = {
            "format": "fde-backup-v1",
            "schema": status,
            "original_data_dir": str(data_dir),
            "includes": ["SQLite 数据库", "托管附件", "存在的托管演示或迁移项目副本"],
            "excludes": ["外部项目交付原件", "日志", "旧备份", "派生阅读稿"],
            "files": {
                p.relative_to(temporary).as_posix(): file_hash(p) for p in temporary.rglob("*") if p.is_file()
            },
        }
        atomic_text(temporary / "manifest.json", json_text(manifest), exclusive=True)
        verify_backup(temporary)
        temporary.rename(destination)
        return {"backup": str(destination), "manifest": manifest}
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def verify_backup(backup):
    backup = Path(backup).resolve()
    require(
        (backup / "manifest.json").is_file() and not (backup / "manifest.json").is_symlink(),
        "备份清单缺失",
        409,
    )
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    require(
        manifest.get("format") == "fde-backup-v1" and isinstance(manifest.get("files"), dict),
        "备份格式不支持",
        409,
    )
    for relative, expected in manifest["files"].items():
        path = PurePosixPath(relative)
        require(
            not path.is_absolute() and path.parts and ".." not in path.parts and "\\" not in relative,
            "备份路径不正确",
            403,
        )
        target = backup
        for part in path.parts:
            target /= part
            require(not target.is_symlink(), "备份不能含符号链接", 403)
        require(target.is_file() and file_hash(target) == expected, "备份内容校验失败：" + relative, 409)
    require(not any(p.is_symlink() for p in backup.rglob("*")), "备份不能含符号链接", 403)
    actual = {
        p.relative_to(backup).as_posix()
        for p in backup.rglob("*")
        if p.is_file() and p.relative_to(backup).as_posix() != "manifest.json"
    }
    require(actual == set(manifest["files"]), "备份文件与清单不一致", 409)
    require("workbench.sqlite3" in actual, "备份没有数据库", 409)
    with closing(sqlite3.connect((backup / "workbench.sqlite3").as_uri() + "?mode=ro", uri=True)) as conn:
        require(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "备份数据库损坏", 409)
        require(not conn.execute("PRAGMA foreign_key_check").fetchall(), "备份数据库关联损坏", 409)
    return manifest


def restore_backup(backup, destination):
    """Always restore to a new directory; never replace a live or existing user directory."""
    backup, destination = Path(backup).resolve(), Path(destination).expanduser().resolve()
    require(not destination.is_relative_to(backup), "恢复目标不能位于来源备份内部", 409)
    require(
        not destination.exists() and not destination.is_symlink(),
        "恢复目标必须是不存在的新目录，已有数据未覆盖",
        409,
    )
    manifest = verify_backup(backup)
    from .database import schema_status

    status = schema_status(backup / "workbench.sqlite3")
    require(status.get("revision") == status.get("head"), "请先用匹配版本核对备份结构，不自动升级或重建", 409)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".restore-", dir=destination.parent))
    try:
        for relative in manifest["files"]:
            src, dst = backup / relative, temporary / relative
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        # Rebase only our managed copies. External projects continue to require explicit relocation.
        with closing(sqlite3.connect(temporary / "workbench.sqlite3")) as conn:
            original = Path(manifest["original_data_dir"])
            for pid, root in conn.execute("SELECT id, root FROM projects").fetchall():
                old = Path(root)
                if old.is_relative_to(original) and old.relative_to(original).parts[0] in MANAGED_FOLDERS:
                    new = destination / old.relative_to(original)
                    conn.execute("UPDATE projects SET root=? WHERE id=?", (str(new), pid))
                    for op_id, raw in conn.execute(
                        "SELECT id, payload FROM operations WHERE project_id=?", (pid,)
                    ).fetchall():
                        payload = json.loads(raw)
                        if payload.get("root") == root:
                            payload["root"] = str(new)
                            if payload.get("kind") == "create_project":
                                old_parent = Path(payload["parent"])
                                if old_parent.is_relative_to(original):
                                    relative_parent = old_parent.relative_to(original)
                                    staged_parent = temporary / relative_parent
                                    if staged_parent.is_dir():
                                        stat = staged_parent.stat()
                                        payload["parent"] = str(destination / relative_parent)
                                        payload["parent_identity"] = {
                                            "device": stat.st_dev,
                                            "inode": stat.st_ino,
                                        }
                            conn.execute(
                                "UPDATE operations SET payload=? WHERE id=?",
                                (json.dumps(payload, ensure_ascii=False), op_id),
                            )
            # Pending operations refer to the original project root and are intentionally handled
            # by service retry logic after restoring managed projects.
            conn.commit()
        temporary.rename(destination)
        return {
            "destination": str(destination),
            "schema": status,
            "note": "数据库与清单内托管文件已恢复；外部项目原件不在此备份中。",
        }
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
