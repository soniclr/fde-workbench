"""Versioned delivery scaffolds; pure previews and paired reading documents."""

from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path
import re

from .config import SOURCE_ROOT
from .domain import FDE_STAGES, KNOWN_FOLDERS, WorkbenchError, component, require

SKILL_PATH = ".agents/skills/fde-project-init/SKILL.md"
TEMPLATE_PATH = SOURCE_ROOT / ".agents/skills/fde-project-init/assets/project-template.json"
OWNER_FILE = ".fde-project-created.json"
LEGACY_DOCUMENTS = ("README.md", "README.html", "AGENTS.md", "AGENTS.html", "FDE项目规范.md", "FDE项目规范.html")
DOCUMENTS = (*LEGACY_DOCUMENTS, "02需求/业务问题与范围.md", "02需求/业务问题与范围.html",
             "04开发情况/技术策略与系统设计.md", "04开发情况/技术策略与系统设计.html")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _plain(value, label, limit=10000):
    require(isinstance(value, str) and value.strip() and len(value) <= limit and "\x00" not in value,
            "项目模板的" + label + "不正确", 409)
    return value


def _strings(value, label):
    require(isinstance(value, list) and len(value) <= 100, "项目模板的" + label + "不正确", 409)
    return [_plain(item, label) for item in value]


def load_template():
    """Load on demand, so missing assets never block reading old data or retrying old intents."""
    path = TEMPLATE_PATH
    require(not any(part.is_symlink() for part in (path, *path.parents) if part != SOURCE_ROOT.parent),
            "项目模板不能使用符号链接", 409)
    try:
        raw = path.read_bytes()
        require(len(raw) <= 256 * 1024, "项目模板过大", 409)
        template = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise WorkbenchError("项目初始化模板缺失或无法读取，请核对仓库 Skill", 409) from exc
    require(isinstance(template, dict) and template.get("format") == "fde-project-template-v1",
            "项目模板格式不支持", 409)
    require(set(template) == {"format", "id", "name", "version", "summary", "directories",
                              "stages", "workflow_rules", "documents"}, "项目模板包含不支持的配置", 409)
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", _plain(template.get("id"), "标识")),
            "项目模板标识不正确", 409)
    require(re.fullmatch(r"\d+\.\d+\.\d+", _plain(template.get("version"), "版本")),
            "项目模板版本不正确", 409)
    _plain(template.get("name"), "名称")
    _plain(template.get("summary"), "说明")
    folders = template.get("directories")
    require(isinstance(folders, list) and all(isinstance(item, dict) for item in folders),
            "项目模板目录不正确", 409)
    require([item.get("path") for item in folders] == list(KNOWN_FOLDERS),
            "项目模板需保留00合同至07最终交付的标准目录", 409)
    for item in folders:
        require(set(item) == {"path", "purpose"}, "项目模板目录配置不支持", 409)
        _plain(item.get("purpose"), "目录用途")
    stages = template.get("stages")
    require(isinstance(stages, list) and all(isinstance(item, dict) for item in stages),
            "项目模板阶段不正确", 409)
    for item in stages:
        require(set(item) == {"name", "outcome"}, "项目模板阶段配置不支持", 409)
        _plain(item.get("name"), "阶段名称")
    require(len(stages) == 7 and {item.get("name") for item in stages} == FDE_STAGES - {"待确认"},
            "项目模板需保留七阶段FDE主线", 409)
    for item in stages:
        _plain(item.get("outcome"), "阶段产物")
    _strings(template.get("workflow_rules"), "工作规则")
    docs = template.get("documents")
    require(isinstance(docs, list) and all(isinstance(item, dict) for item in docs),
            "项目模板文档不正确", 409)
    require([item.get("path") for item in docs] == list(DOCUMENTS[::2]),
            "项目模板需保留项目协作文档、业务问题与范围、技术策略与系统设计的Markdown与HTML文档", 409)
    for doc in docs:
        require(set(doc) == {"path", "title", "sections"}, "项目模板文档配置不支持", 409)
        _plain(doc.get("title"), "文档标题")
        sections = doc.get("sections")
        require(isinstance(sections, list) and len(sections) <= 30, "项目模板章节不正确", 409)
        for section in sections:
            require(isinstance(section, dict) and set(section) <= {
                "heading", "paragraphs", "bullets", "include"
            }, "项目模板章节格式不支持", 409)
            _plain(section.get("heading"), "章节标题")
            for key in ("paragraphs", "bullets"):
                if key in section:
                    _strings(section[key], key)
            require(section.get("include") in (None, "directories", "stages", "workflow_rules"),
                    "项目模板引用不支持", 409)
    return template, {
        "id": template["id"], "name": template["name"], "version": template["version"],
        "digest": hashlib.sha256(raw).hexdigest(), "skill_path": SKILL_PATH,
        "summary": template["summary"],
    }


def render_documents(template, metadata, name):
    replacements = {"project_name": name, "template_id": metadata["id"],
                    "template_version": metadata["version"], "template_digest": metadata["digest"]}

    def text(value):
        # Interpret tokens in the template once. User names are literal values,
        # even when they contain text that resembles another template token.
        return re.sub(r"\{\{(project_name|template_id|template_version|template_digest)\}\}",
                      lambda match: replacements[match.group(1)], value)

    def md(value):
        return text(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    output = []
    for document in template["documents"]:
        markdown = ["# " + md(document["title"]), ""]
        reading = ["<h1>" + html.escape(text(document["title"])) + "</h1>"]
        for section in document["sections"]:
            markdown += ["## " + md(section["heading"]), ""]
            reading.append("<h2>" + html.escape(text(section["heading"])) + "</h2>")
            for paragraph in section.get("paragraphs", []):
                markdown += [md(paragraph), ""]
                reading.append("<p>" + html.escape(text(paragraph)) + "</p>")
            bullets = list(section.get("bullets", []))
            include = section.get("include")
            if include == "directories":
                bullets += [item["path"] + "：" + item["purpose"] for item in template["directories"]]
            elif include == "stages":
                bullets += [item["name"] + "：" + item["outcome"] for item in template["stages"]]
            elif include == "workflow_rules":
                bullets += template["workflow_rules"]
            if bullets:
                markdown += ["- " + md(bullet) for bullet in bullets] + [""]
                reading.append("<ul>" + "".join("<li>" + html.escape(text(item)) + "</li>" for item in bullets) + "</ul>")
        output.append([document["path"], "\n".join(markdown)])
        title = html.escape(text(document["title"]))
        rendered = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        rendered += f"<title>{title}</title><style>body{{font:16px/1.8 system-ui,sans-serif;max-width:960px;margin:40px auto;padding:0 24px;color:#20312f}}h1,h2{{line-height:1.4;margin-top:2em}}</style><body>"
        output.append([document["path"][:-3] + ".html", rendered + "".join(reading) + "</body></html>\n"])
    return output


def creation_parent(raw, data_dir, mode="personal"):
    require(isinstance(raw, str) and raw.strip(), "请指定已有父目录的完整路径")
    path = Path(raw.strip()).expanduser()
    require(path.is_absolute(), "请填写父目录的完整绝对路径")
    require(not path.is_symlink(), "父目录不能是符号链接", 403)
    parent = path.resolve()
    require(parent.is_dir(), "父目录不存在，请选择已有目录", 404)
    require(parent != Path(parent.anchor), "请选择具体的项目父目录")
    require(not parent.is_relative_to(SOURCE_ROOT), "项目数据目录需位于产品源码之外", 403)
    if mode == "demo":
        require(parent.is_relative_to((data_dir / "演示项目").resolve()),
                "演示模式只能在演示项目目录内创建", 403)
    else:
        require(not parent.is_relative_to(data_dir), "项目目录需与工作台数据库、备份等数据分开", 403)
    return parent


def build_creation_plan(parent_path, name, data_dir, mode="personal"):
    name = component(name)
    parent = creation_parent(parent_path, data_dir, mode)
    root = parent / name
    require(not root.exists() and not root.is_symlink(),
            "同名目录已存在，请使用“接入已有项目”或更换名称", 409)
    template, metadata = load_template()
    docs = render_documents(template, metadata, name)
    stat = parent.stat()
    plan = {
        "name": name, "root": str(root), "parent_path": str(parent),
        "parent_identity": {"device": stat.st_dev, "inode": stat.st_ino},
        "folders": [item["path"] for item in template["directories"]],
        "folder_purposes": template["directories"], "workflow_rules": template["workflow_rules"],
        "template": metadata, "documents": [path for path, _ in docs], "docs": docs,
    }
    plan["digest"] = digest({"plan": plan, "data_dir": str(data_dir), "mode": mode})
    return plan


def public_plan(plan):
    return {**{key: value for key, value in plan.items() if key not in {"docs", "parent_identity"}},
            "will_create": [*plan["folders"], *plan["documents"], "工作台项目登记"],
            "note": "预览不创建文件。确认后按仓库Skill初始化并登记，不覆盖已有目录或原件。"}


def scaffold_snapshot(plan):
    return {"directories": plan["folders"],
            "files": {path: hashlib.sha256(body.encode("utf-8")).hexdigest() for path, body in plan["docs"]}}


def check_project(raw):
    path = Path(raw).expanduser()
    require(path.is_absolute() and not path.is_symlink(), "请指定非符号链接的完整项目路径", 403)
    root = path.resolve()
    require(root.is_dir(), "项目目录不存在", 404)
    result = {"root": str(root), "ok": False, "status": "not_initialized", "issues": [], "modified_documents": []}
    marker = root / OWNER_FILE
    if not marker.is_file() or marker.is_symlink():
        result["issues"].append("没有可核对的Skill初始化归属记录；未补写或改动原项目。")
        return result
    try:
        require(marker.stat().st_size <= 100000, "项目归属记录过大", 409)
        owner = json.loads(marker.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise WorkbenchError("项目归属记录无法读取，未改动原件", 409) from exc
    require(isinstance(owner, dict) and owner.get("format") == "fde-project-creation-v1",
            "项目归属记录格式不正确", 409)
    metadata, scaffold = owner.get("template"), owner.get("scaffold")
    if not isinstance(metadata, dict) or not isinstance(scaffold, dict):
        result["issues"].append("旧项目没有Skill模板快照；请保留现状，不自动重新初始化。")
        return result
    require(isinstance(metadata.get("id"), str) and isinstance(metadata.get("version"), str)
            and isinstance(metadata.get("digest"), str)
            and re.fullmatch(r"[a-f0-9]{64}", metadata["digest"]), "项目模板归属记录不正确", 409)
    require(scaffold.get("directories") == list(KNOWN_FOLDERS)
            and isinstance(scaffold.get("files"), dict)
            and set(scaffold["files"]) in (set(LEGACY_DOCUMENTS), set(DOCUMENTS)),
            "项目初始化快照不正确", 409)
    for relative in scaffold["directories"] + list(scaffold["files"]):
        target = root / relative
        if any(part.is_symlink() for part in (target, *target.parents) if part.is_relative_to(root)) \
                or not target.resolve().is_relative_to(root):
            result["issues"].append("位置无效：" + relative)
        elif relative in scaffold["directories"]:
            if not target.is_dir():
                result["issues"].append("缺少目录：" + relative)
        elif not target.is_file():
            result["issues"].append("缺少文档：" + relative)
        elif hashlib.sha256(target.read_bytes()).hexdigest() != scaffold["files"][relative]:
            result["modified_documents"].append(relative)
    status = "incomplete" if result["issues"] else (
        "initialized_with_changes" if result["modified_documents"] else "initialized"
    )
    result.update(template=metadata, ok=not result["issues"], status=status)
    result["note"] = "只读检查初始化结构；ok只表示所需目录和文件存在且位置有效，不证明业务验收或数据库登记有效。"
    if result["modified_documents"]:
        result["note"] += "部分文档已偏离初始化快照，需人工核对现行内容；检查不会覆盖。"
    return result
