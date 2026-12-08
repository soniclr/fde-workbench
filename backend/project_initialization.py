"""Explicit fill of one selected directory; does not register or modify business state."""

import hashlib
import html
from pathlib import Path

from .config import SOURCE_ROOT
from .domain import WorkbenchError, component, require
from .project_scaffold import scaffold_entries, scaffold_path, write_scaffold
from .project_template import digest, load_template, render_documents


def identity(path):
    stat = path.stat()
    return {"device": stat.st_dev, "inode": stat.st_ino}


def initialization_root(raw, data_dir, mode="personal"):
    require(isinstance(raw, str) and raw.strip(), "请指定项目目录的完整路径")
    path = Path(raw.strip()).expanduser()
    require(path.is_absolute(), "请填写项目目录的完整绝对路径")
    require(not any(p.is_symlink() for p in (path, *path.parents)), "项目路径不能含符号链接", 403)
    root = path.resolve()
    require(root != Path(root.anchor) and root != Path.home(), "请选择具体项目目录", 403)
    require(not root.is_relative_to(SOURCE_ROOT) and not SOURCE_ROOT.is_relative_to(root),
            "项目目录需与产品源码分开", 403)
    data_dir = Path(data_dir).resolve()
    if mode == "demo":
        demo_root = data_dir / "演示项目"
        require(root.is_relative_to(demo_root) and root != demo_root,
                "演示模式只能初始化演示项目目录内的模拟项目", 403)
    else:
        require(not root.is_relative_to(data_dir) and not data_dir.is_relative_to(root),
                "项目目录需与工作台数据库、备份等数据分开", 403)
    component(root.name)
    require(root.parent.is_dir(), "项目父目录不存在，请选择已有父目录下的项目路径", 404)
    require(not root.exists() or root.is_dir(), "项目路径已存在且不是目录", 409)
    return root


def _existing_reading_copy(path):
    require(path.stat().st_size <= 1024 * 1024, "已有正文超过1MB，请先自行生成阅读稿", 409)
    try:
        raw = path.read_bytes()
        source = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise WorkbenchError("无法读取已有UTF-8正文，请先核对阅读稿：" + path.name, 409) from exc
    title = html.escape(path.stem)
    # A literal reading copy needs no optional Markdown runtime dependency and
    # never interprets raw HTML/scripts in customer-authored Markdown.
    body = '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
    body += '<meta name="viewport" content="width=device-width,initial-scale=1">'
    body += f'<title>{title}</title><style>body{{max-width:960px;margin:40px auto;padding:0 24px;'
    body += 'font:16px/1.8 system-ui,sans-serif;color:#20312f}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>'
    body += '<body><pre>' + html.escape(source) + '</pre></body></html>\n'
    return body, hashlib.sha256(raw).hexdigest()


def build_initialization_plan(raw, data_dir, mode="personal"):
    root = initialization_root(raw, data_dir, mode)
    template, metadata = load_template()
    docs = render_documents(template, metadata, root.name)
    folders = [item["path"] for item in template["directories"]]
    entries = scaffold_entries(root, folders, docs)
    by_path = {item["path"]: item for item in entries}
    derived_sources, warnings = {}, []
    for index, (relative, _) in enumerate(docs):
        if not relative.endswith(".html"):
            continue
        md = relative[:-5] + ".md"
        if by_path[relative]["status"] == "create" and by_path[md]["status"] == "keep":
            try:
                body, fingerprint = _existing_reading_copy(scaffold_path(root, md))
                docs[index] = [relative, body]
                derived_sources[md] = fingerprint
                by_path[relative]["reason"] = "从已有Markdown正文生成原文阅读稿"
            except (OSError, WorkbenchError) as exc:
                by_path[relative].update(status="conflict", reason=str(exc))
        elif by_path[relative]["status"] == "keep" and by_path[md]["status"] == "create":
            warnings.append(relative + " 已存在并保留；新增正文使用初始化模板，请核对两者一致性。")
    plan = {
        "root": str(root), "name": root.name, "parent_identity": identity(root.parent),
        "root_identity": identity(root) if root.exists() else None,
        "folders": folders, "documents": [p for p, _ in docs], "docs": docs,
        "template": metadata, "entries": entries, "derived_sources": derived_sources, "warnings": warnings,
        "can_apply": not any(item["status"] == "conflict" for item in entries),
    }
    plan["digest"] = digest({"plan": plan, "data_dir": str(Path(data_dir).resolve()), "mode": mode})
    return plan


def public_initialization_plan(plan):
    private = {"docs", "root_identity", "parent_identity", "derived_sources"}
    return {**{key: value for key, value in plan.items() if key not in private},
            "note": "仅补齐缺少的目录和文件，已有内容保留；初始化不登记项目或改变工作台业务记录。"}


def apply_initialization_plan(plan, data_dir, mode="personal"):
    root = initialization_root(plan["root"], data_dir, mode)
    require(identity(root.parent) == plan["parent_identity"], "项目父目录已变化，请重新预览", 409)
    require((identity(root) if root.exists() else None) == plan["root_identity"],
            "项目目录已变化，请重新预览", 409)
    _, metadata = load_template()
    require(metadata == plan["template"], "项目模板已变化，请重新预览", 409)
    require(plan["can_apply"], "初始化存在路径冲突，请核对后重新预览", 409)
    # Recheck every destination before the first write. Newly added regular
    # files are retained; types and symlinks must still match the preview.
    entries = scaffold_entries(root, plan["folders"], plan["docs"])
    require(not any(item["status"] == "conflict" for item in entries), "初始化路径发生冲突，请重新预览", 409)
    original = {item["path"]: item["status"] for item in plan["entries"]}
    current = {item["path"]: item["status"] for item in entries}
    require(not any(original[item["path"]] == "keep" and item["status"] == "create" for item in entries),
            "预览时已有的目录或文件已移除，请重新预览", 409)
    for relative in plan["documents"]:
        if not relative.endswith(".md"):
            continue
        reading = relative[:-3] + ".html"
        changed = any(original[p] != current[p] for p in (relative, reading))
        require(not (changed and {current[relative], current[reading]} == {"create", "keep"}),
                "正文或阅读稿已变化，请重新预览：" + relative, 409)
    for relative, expected in plan["derived_sources"].items():
        source = scaffold_path(root, relative)
        require(source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == expected,
                "已有正文已变化，请重新预览：" + relative, 409)
    created_root = []
    try:
        if not root.exists():
            root.mkdir(mode=0o700)
            created_root.append(".")
        result = write_scaffold(root, plan["folders"], plan["docs"], preserve_existing=True)
    except (OSError, WorkbenchError) as exc:
        result = {"created": [], "kept": [], "errors": [{"path": ".", "error": str(exc)}]}
    result["created"] = created_root + result["created"]
    result.update(root=str(root), name=plan["name"], warnings=plan["warnings"],
                  status="partial" if result["errors"] else ("initialized" if result["created"] else "unchanged"),
                  note="已有内容均保留。若有未完成项，核对错误后重新预览并补齐；工作台项目与业务记录未改变。")
    return result
