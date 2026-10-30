"""Runtime paths and a process lifetime lock for one local data directory."""

from __future__ import annotations

from contextlib import AbstractContextManager
import json
import os
from pathlib import Path
import sys

from backend.domain import WorkbenchError

SOURCE_ROOT = Path(__file__).resolve().parents[1]
APP_ID = "fde-workbench"


def app_version() -> str:
    return (SOURCE_ROOT / "VERSION").read_text(encoding="utf-8").strip()


def data_directory(value: str | Path | None = None, mode: str = "personal") -> Path:
    if mode not in {"personal", "demo"}:
        raise WorkbenchError("运行模式必须为 personal 或 demo")
    explicit = value or os.environ.get("FDE_WORKBENCH_DATA_DIR")
    if explicit:
        raw = Path(explicit).expanduser()
    else:
        if sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        elif os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        raw = base / "FDEWorkbench" / mode
    if raw.is_symlink():
        raise WorkbenchError("用户数据目录不能是符号链接", 403)
    resolved = raw.resolve()
    if resolved == SOURCE_ROOT or resolved.is_relative_to(SOURCE_ROOT):
        raise WorkbenchError("正式数据目录必须位于源码目录之外，请显式指定独立目录", 403)
    return resolved


class DataDirectoryLock(AbstractContextManager):
    """Lock persists on disk; only the OS lock conveys ownership, never a stale PID."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.handle = None

    def __enter__(self):
        if self.data_dir.is_symlink():
            raise WorkbenchError("用户数据目录不能是符号链接", 403)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / ".workbench.lock"
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags, 0o600)
            self.handle = os.fdopen(descriptor, "r+b")
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                if not self.handle.read(1):
                    self.handle.write(b"0")
                    self.handle.flush()
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if self.handle:
                self.handle.close()
                self.handle = None
            raise WorkbenchError("该数据目录正被另一个服务或维护命令使用；请先停止对应实例", 409) from exc
        return self

    def __exit__(self, *args):
        if self.handle:
            self.handle.close()
            self.handle = None


def read_process(data_dir: Path) -> dict:
    path = data_dir / "process.json"
    if not path.exists() or path.is_symlink():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (ValueError, OSError):
        return {}
