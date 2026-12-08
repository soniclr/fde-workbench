"""Shared, non-overwriting scaffold output for creation and explicit initialization."""

from pathlib import PurePosixPath

from .domain import WorkbenchError, atomic_text, require


def scaffold_path(root, relative):
    parts = PurePosixPath(relative).parts
    require(parts and not PurePosixPath(relative).is_absolute()
            and not any(part in {".", ".."} for part in relative.split("/"))
            and "\\" not in relative and "\x00" not in relative,
            "初始化路径不正确", 403)
    path = root
    for part in parts:
        path = path / part
        require(not path.is_symlink(), "初始化路径含符号链接：" + relative, 409)
    require(path.resolve().is_relative_to(root), "初始化路径越出项目：" + relative, 403)
    return path


def scaffold_entries(root, directories, docs):
    entries = []
    for relative, kind in [(p, "directory") for p in directories] + [(p, "file") for p, _ in docs]:
        item = {"path": relative, "kind": kind, "status": "create"}
        try:
            path = scaffold_path(root, relative)
            if path.exists():
                valid = path.is_dir() if kind == "directory" else path.is_file()
                item["status"] = "keep" if valid else "conflict"
                if not valid:
                    item["reason"] = "同名位置类型不符，需要" + ("目录" if kind == "directory" else "普通文件")
        except (OSError, WorkbenchError) as exc:
            item.update(status="conflict", reason=str(exc))
        entries.append(item)
    return entries


def write_scaffold(root, directories, docs, *, preserve_existing=False):
    """Skip existing files only for explicit fill; creation retries require matching snapshots."""
    result = {"created": [], "kept": [], "errors": []}
    entries = scaffold_entries(root, directories, docs)
    conflicts = [item for item in entries if item["status"] == "conflict"]
    if conflicts:
        result["errors"] = [{"path": item["path"], "error": item["reason"]} for item in conflicts]
        return result
    bodies = dict(docs)
    for item in entries:
        relative = item["path"]
        try:
            require(root.is_dir() and not root.is_symlink(), "项目目录位置无效", 409)
            path = scaffold_path(root, relative)
            if item["kind"] == "directory":
                if path.exists():
                    require(path.is_dir(), "同名位置不是目录：" + relative, 409)
                    result["kept"].append(relative)
                else:
                    path.mkdir()
                    result["created"].append(relative)
            elif path.exists():
                require(path.is_file(), "同名位置不是普通文件：" + relative, 409)
                require(preserve_existing or path.read_bytes() == bodies[relative].encode("utf-8"),
                        "输出位置有不同内容，未覆盖；请核对后重试：" + relative, 409)
                result["kept"].append(relative)
            else:
                atomic_text(path, bodies[relative], exclusive=True)
                result["created"].append(relative)
        except (OSError, WorkbenchError) as exc:
            result["errors"].append({"path": relative, "error": str(exc)})
            break
    return result
