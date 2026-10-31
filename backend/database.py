"""Schema compatibility checks and explicit, backed-up upgrades."""

from pathlib import Path
from contextlib import closing
import sqlite3
import os
import tempfile
from datetime import datetime, timezone
from uuid import uuid4
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool
from backend.domain import WorkbenchError

SCHEMA_HEAD = "0003"
KNOWN_REVISIONS = {"0001", "0002", "0003"}
ROOT = Path(__file__).resolve().parents[1]


def schema_status(db_path):
    path = Path(db_path)
    result = {
        "exists": path.exists(),
        "revision": None,
        "current": None,
        "head": SCHEMA_HEAD,
        "compatible": False,
        "upgrade_available": False,
    }
    if not path.exists():
        return result
    if path.is_symlink() or not path.is_file():
        raise WorkbenchError("数据库路径不是常规文件，拒绝访问", 409)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            revisions = connection.execute("SELECT version_num FROM alembic_version").fetchall()
            if len(revisions) == 1:
                result["revision"] = revisions[0][0]
    except sqlite3.DatabaseError:
        return result
    result["current"] = result["revision"]
    result["compatible"] = result["revision"] == SCHEMA_HEAD
    result["upgrade_available"] = result["revision"] in KNOWN_REVISIONS and not result["compatible"]
    return result


def make_engine(db_path):
    engine = create_engine(
        "sqlite:///" + str(Path(db_path).resolve()),
        poolclass=NullPool,
        connect_args={"timeout": 10, "check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def pragmas(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA synchronous=FULL")

    return engine


def migrate(engine, target=SCHEMA_HEAD):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, target)


def initialize_database(db_path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        status = schema_status(path)
        if not status["compatible"]:
            raise WorkbenchError(
                "数据库结构不兼容或需要显式升级；保留原库，运行 upgrade-check / upgrade", 409
            )
    else:
        # Reserve the new DB exclusively, avoiding accidental initialization over
        # an unversioned user file after another process wins the create race.
        path.touch(exist_ok=False, mode=0o600)
        engine = make_engine(path)
        try:
            migrate(engine)
        except BaseException:
            engine.dispose()
            # This exact file was exclusively created above; no existing user
            # database is removed when initialization fails.
            path.unlink(missing_ok=True)
            Path(str(path) + "-journal").unlink(missing_ok=True)
            raise
        finally:
            engine.dispose()
    return make_engine(path)


def _snapshot(source_path, destination):
    with closing(sqlite3.connect(Path(source_path).resolve().as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(destination)) as target:
            source.backup(target)
    os.chmod(destination, 0o600)


def _verify(path):
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise WorkbenchError("升级候选库完整性检查失败，原库保持不变", 409)
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise WorkbenchError("升级候选库引用检查失败，原库保持不变", 409)
    finally:
        connection.close()


def upgrade_database(db_path):
    path = Path(db_path)
    status = schema_status(path)
    if status["compatible"]:
        return {**status, "upgraded": False, "backup": None}
    if not status["upgrade_available"]:
        raise WorkbenchError("未知、过新或未标版本的数据库，拒绝升级和写入", 409)
    backup_dir = path.parent / "backups"
    if backup_dir.is_symlink():
        raise WorkbenchError("备份目录不能是符号链接", 409)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / (
        "upgrade-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8] + ".sqlite3"
    )
    _snapshot(path, backup)
    # Upgrade an isolated consistent snapshot, then activate once verified.
    # The caller holds its data-directory lock throughout this operation.
    fd, candidate_name = tempfile.mkstemp(prefix=".upgrade-", suffix=".sqlite3", dir=path.parent)
    os.close(fd)
    candidate = Path(candidate_name)
    try:
        _snapshot(backup, candidate)
        engine = make_engine(candidate)
        try:
            migrate(engine)
        finally:
            engine.dispose()
        _verify(candidate)
        require_compatible = schema_status(candidate)["compatible"]
        if not require_compatible:
            raise WorkbenchError("升级候选库结构校验失败，原库保持不变", 409)
        # No SQLite readers/writers are open here; DELETE journaling is used.
        with candidate.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(candidate, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return {**schema_status(path), "upgraded": True, "backup": str(backup)}
    finally:
        candidate.unlink(missing_ok=True)
        Path(str(candidate) + "-journal").unlink(missing_ok=True)
