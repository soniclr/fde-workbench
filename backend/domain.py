#!/usr/bin/env python3
"""FDE 业务规则与受限文件适配；不包含 HTTP 或管理主存。"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import secrets
import tempfile

APP_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = APP_ROOT.parent
MANAGEMENT = "工作台管理"
STATE_FILE = "管理记录.json"
STATE_KIND = "fde-local-workbench-v1"
KNOWN_FOLDERS = (
    "00合同",
    "01发票",
    "02需求",
    "03接口文档",
    "04开发情况",
    "05问题处理",
    "06部署实施",
    "07最终交付",
)
BLOCKED_PARTS = {
    "00合同",
    "01发票",
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".env",
    "备份",
}
TEXT_EXTENSIONS = {
    ".md",
    ".txt",
    ".json",
    ".csv",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".css",
    ".yaml",
    ".yml",
    ".sql",
    ".log",
}
TASK_STATUSES = {"待处理", "进行中", "等待他人", "等待实现", "受阻", "已完成", "取消"}
FDE_STAGES = {
    "调查与范围",
    "技术策略与系统设计",
    "编写与集成",
    "验证与解除阻塞",
    "生产部署",
    "推动采用",
    "沉淀复用",
    "待确认",
}
PROJECT_HEALTH = {"平稳", "需关注", "受阻", "待确认"}
CONTEXT_DEFAULTS = {
    "goal": "",
    "stage": "待确认",
    "health": "待确认",
    "next_milestone": "",
    "adoption": "",
    "reuse": "",
    "evidence": "",
}
MAX_BODY = 1024 * 1024
MAX_FILE = 768 * 1024
MAX_TREE = 3000


class WorkbenchError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def require(condition, message, status=400):
    if not condition:
        raise WorkbenchError(message, status)


def text_field(payload, key, required=True, limit=10000):
    value = payload.get(key, "")
    require(isinstance(value, str), f"{key} 必须是文字")
    value = value.strip()
    require(len(value) <= limit, f"{key} 内容过长")
    require(not required or value, f"请填写 {key}")
    require("\x00" not in value, f"{key} 包含无效字符")
    return value


def component(value):
    require(isinstance(value, str), "目录名称必须是文字")
    value = value.strip()
    require(value and value not in (".", "..") and not value.startswith("."), "名称不能为空或以点开头")
    require(len(value) <= 100 and not any(c in value for c in "/\\:\x00\n\r\t"), "名称含不可用于目录的字符")
    return value


def new_id(prefix):
    return prefix + "-" + secrets.token_hex(6)


def read_json(path):
    require(not path.is_symlink(), "拒绝读取符号链接记录")
    require(path.stat().st_size <= 16 * MAX_BODY, "管理记录过大，请先归档历史记录")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError, OSError) as exc:
        raise WorkbenchError("JSON 记录无法读取，请从备份核对，不自动覆盖", 409) from exc
    require(isinstance(value, dict), "管理记录格式不正确", 409)
    return value


def atomic_text(path, content, exclusive=False):
    """在同一目录写临时文件；主记录用原子替换，新业务文件绝不覆盖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), "目标文件不能是符号链接")
    fd, temp_name = tempfile.mkstemp(prefix=".workbench-", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if exclusive:
            try:
                os.link(temp, path)
            except FileExistsError as exc:
                raise WorkbenchError("同名文件已经存在，请使用“关联已有资料”或新版本名称", 409) from exc
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


class DomainRules:
    @staticmethod
    def safe_path(
        root, relative, allowed_folder=None, must_exist=False, allow_management=True, allow_backup=False
    ):
        require(
            isinstance(relative, str) and relative and "\\" not in relative and "\x00" not in relative,
            "资料路径不正确",
        )
        parts = PurePosixPath(relative).parts
        require(
            not PurePosixPath(relative).is_absolute() and not any(p in (".", "..") for p in parts),
            "资料路径不能越出当前项目",
            403,
        )
        require(
            parts
            and not any(
                (p in BLOCKED_PARTS and not (allow_backup and p == "备份")) or p.startswith(".env")
                for p in parts
            ),
            "该目录或文件未纳入工作台读取范围",
            403,
        )
        require(allow_management or parts[0] != MANAGEMENT, "不能将管理区作为业务原件")
        if allowed_folder:
            require(
                parts[0] == allowed_folder and len(parts) > 1, f"请关联 {allowed_folder} 中的具体文件或子目录"
            )
        path = root
        for part in parts:
            path = path / part
            require(not path.is_symlink(), "资料路径含符号链接，请使用项目内的实际文件", 403)
        require(path.resolve().is_relative_to(root), "资料路径不能越出当前项目", 403)
        if must_exist:
            require(path.exists(), "关联路径不存在，请先核对文件名和目录", 404)
        return path

    def scan(self, root):
        tree, warnings = [], []
        stack = [(root, 0)]
        while stack and len(tree) < MAX_TREE:
            directory, depth = stack.pop()
            try:
                entries = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name))
            except OSError:
                warnings.append("部分目录无法列出，请核对当前账户的访问范围")
                continue
            descend = []
            for entry in entries:
                if len(tree) >= MAX_TREE:
                    break
                relative = entry.relative_to(root).as_posix()
                if entry.is_symlink():
                    warnings.append(f"跳过符号链接：{relative}")
                    continue
                if entry.name.startswith(".") or entry.name in BLOCKED_PARTS:
                    if depth == 0 and entry.name in ("00合同", "01发票"):
                        tree.append({"path": relative, "type": "directory", "restricted": True})
                    continue
                if depth == 0 and entry.name not in (
                    *KNOWN_FOLDERS,
                    MANAGEMENT,
                    "README.md",
                    "AGENTS.md",
                    "项目状态.json",
                    "版本关联索引.json",
                ):
                    continue
                if entry.name == "备份":
                    continue
                kind = "directory" if entry.is_dir() else "file"
                tree.append({"path": relative, "type": kind})
                if kind == "directory" and depth < 10 and entry.name != MANAGEMENT:
                    descend.append((entry, depth + 1))
            stack.extend(reversed(descend))
        if stack:
            warnings.append("目录较多，本次只列出前 3000 项；可用具体路径手动关联")
        return tree, warnings

    @staticmethod
    def candidates(tree):
        paths = {e["path"] for e in tree if e["type"] == "directory"}
        result = []
        for entry in tree:
            path, kind = entry["path"], entry["type"]
            parts = PurePosixPath(path).parts
            if not parts:
                continue
            if parts[0] == "02需求":
                if kind == "directory" and len(parts) >= 2:
                    child_dirs = any(p.startswith(path + "/") for p in paths)
                    if not child_dirs:
                        result.append(
                            {
                                "kind": "requirement",
                                "path": path,
                                "name": parts[1],
                                "version": "/".join(parts[2:]) or "待确认版本",
                            }
                        )
                elif kind == "file" and len(parts) == 2:
                    result.append(
                        {
                            "kind": "requirement",
                            "path": path,
                            "name": Path(parts[1]).stem,
                            "version": "待确认版本",
                        }
                    )
            elif parts[0] == "04开发情况" and kind == "directory":
                if len(parts) == 2:
                    result.append({"kind": "iteration", "path": path, "name": parts[1]})
                elif len(parts) >= 3 and not any(p.startswith(path + "/") for p in paths):
                    result.append({"kind": "build", "path": path, "name": parts[-1]})
        return result

    @staticmethod
    def empty_state(name):
        return {
            "kind": STATE_KIND,
            "project_name": name,
            "revision": 0,
            "requirements": [],
            "iterations": [],
            "tasks": [],
            "validations": [],
            "decisions": [],
            "deployments": [],
            "deliveries": [],
            "activity": [],
            "context": dict(CONTEXT_DEFAULTS),
        }

    @staticmethod
    def context(state):
        """旧管理记录的摘要缺省为待确认；读取时不写盘或推断项目阶段。"""
        value = state.get("context", {})
        require(isinstance(value, dict), "项目摘要格式不正确，请核对管理区备份", 409)
        normalized = dict(CONTEXT_DEFAULTS)
        for key, default in CONTEXT_DEFAULTS.items():
            if key in value:
                normalized[key] = (
                    text_field(value, key, required=False, limit=5000 if key == "evidence" else 10000)
                    or default
                )
        require(normalized["stage"] in FDE_STAGES, "项目阶段不正确", 409)
        require(normalized["health"] in PROJECT_HEALTH, "项目健康判断不正确", 409)
        return normalized

    @staticmethod
    def _validate_state(state):
        require(
            state.get("kind") == STATE_KIND and type(state.get("revision")) is int,
            "管理记录格式不正确，未覆盖原件",
            409,
        )
        for key in (
            "requirements",
            "iterations",
            "tasks",
            "validations",
            "decisions",
            "deployments",
            "deliveries",
            "activity",
        ):
            require(isinstance(state.get(key), list), "管理记录缺少有效字段：" + key, 409)
        DomainRules.context(state)
        versions = {v["id"] for r in state["requirements"] for v in r["versions"]}
        builds = {b["id"]: b for i in state["iterations"] for b in i["builds"]}
        for i in state["iterations"]:
            require(set(i["requirementVersions"]) <= versions, "迭代的需求版本关联失效", 409)
            for b in i["builds"]:
                require(
                    set(b["requirementVersions"]) <= versions and b.get("iterationScopeVersion"),
                    "构建缺少固定需求或迭代范围版本",
                    409,
                )
        for c in state["validations"]:
            require(
                c["build"] in builds
                and set(c["requirementVersions"]) <= set(builds[c["build"]]["requirementVersions"]),
                "验证关联与固定构建基线不一致",
                409,
            )

    def file(self, project_id, relative):
        with self.lock:
            _, _, root = self._project(project_id)
            path = self.safe_path(root, relative, must_exist=True)
            first = PurePosixPath(relative).parts[0]
            require(
                first
                in {
                    *KNOWN_FOLDERS[2:],
                    MANAGEMENT,
                    "README.md",
                    "AGENTS.md",
                    "项目状态.json",
                    "版本关联索引.json",
                },
                "该文件不在本次项目预览的读取范围内",
                403,
            )
            if path.is_dir():
                entries = []
                for child in sorted(path.iterdir(), key=lambda p: p.name):
                    if child.is_symlink() or child.name in BLOCKED_PARTS or child.name.startswith("."):
                        continue
                    entries.append(
                        {
                            "name": child.name,
                            "path": child.relative_to(root).as_posix(),
                            "type": "directory" if child.is_dir() else "file",
                        }
                    )
                return {
                    "path": relative,
                    "type": "directory",
                    "entries": entries,
                    "content": "\n".join(
                        ("目录：" if e["type"] == "directory" else "文件：") + e["name"] for e in entries
                    ),
                }
            require(path.suffix.lower() in TEXT_EXTENSIONS, "该文件类型不在文本预览范围内，请从本地打开", 415)
            require(path.stat().st_size <= MAX_FILE, "文件较大，请从本地打开原件", 413)
            return {
                "path": relative,
                "type": "file",
                "content": path.read_text(encoding="utf-8", errors="replace"),
            }

    @staticmethod
    def _versions(state):
        return {v["id"]: v for r in state["requirements"] for v in r["versions"]}

    @staticmethod
    def _builds(state):
        return {b["id"]: b for i in state["iterations"] for b in i["builds"]}

    def _refs(self, state, payload, key, required=True):
        values = payload.get(key, [])
        require(isinstance(values, list) and all(isinstance(v, str) for v in values), "请选择具体需求版本")
        values = list(dict.fromkeys(values))
        require(not required or values, "请至少关联一个具体需求版本")
        require(set(values) <= self._versions(state).keys(), "需求版本不存在，请重新读取项目")
        return values

    @staticmethod
    def _find(items, item_id, label):
        item = next((i for i in items if i["id"] == item_id), None)
        require(item is not None, f"{label}不存在，请重新读取项目", 404)
        return item

    def _existing_path(self, root, payload, folder, within=None):
        relative = text_field(payload, "path", limit=1500)
        path = self.safe_path(root, relative, allowed_folder=folder, must_exist=True, allow_management=False)
        if within:
            base = self.safe_path(root, within, must_exist=True)
            base = base if base.is_dir() else base.parent
            require(path.is_relative_to(base), "构建资料需要位于所选迭代目录中")
        return path.relative_to(root).as_posix()

    def _apply(self, root, state, kind, p, docs, directories):
        if kind == "update_context":
            context = self.context({"context": p})
            require(
                (context["stage"] == "待确认" and context["health"] == "待确认") or context["evidence"],
                "确认项目阶段或健康判断时，请填写判断依据或来源位置",
            )
            state["context"] = context
            return "更新项目总体判断：" + context["stage"] + " · " + context["health"]

        if kind in ("create_requirement", "link_requirement"):
            name, version = (
                component(text_field(p, "name", limit=100)),
                component(text_field(p, "version", limit=100)),
            )
            summary = text_field(p, "summary", required=False)
            status = text_field(p, "status", required=False, limit=200) or "待确认"
            r = next((r for r in state["requirements"] if r["name"] == name), None)
            if r is None:
                r = {"id": new_id("requirement"), "name": name, "versions": []}
                state["requirements"].append(r)
            require(
                not any(v["name"] == version for v in r["versions"]),
                "这个需求版本已存在，不覆盖历史版本",
                409,
            )
            if kind == "link_requirement":
                path = self._existing_path(root, p, "02需求")
            else:
                folder = f"02需求/{name}/{version}"
                path = folder + "/需求说明.md"
                directories.append(folder)
                docs.append(
                    (
                        path,
                        f"# {name}｜{version}\n\n状态：{status}\n\n## 业务问题与本版范围\n\n{summary or '待补充。'}\n\n## 验收条件与确认来源\n\n待核对；新建文档不代表客户已确认。\n",
                    )
                )
            r["versions"].append(
                {
                    "id": new_id("version"),
                    "name": version,
                    "status": status,
                    "path": path,
                    "summary": summary,
                    "linked_existing": kind.startswith("link_"),
                }
            )
            return (
                ("关联已有需求版本：" if kind.startswith("link_") else "新建需求版本：")
                + name
                + " · "
                + version
            )

        if kind in ("create_iteration", "link_iteration"):
            name = component(text_field(p, "name", limit=100))
            scope_version = component(text_field(p, "scope_version", limit=100))
            refs = self._refs(state, p, "requirement_versions")
            scope = text_field(p, "scope")
            require(
                not any(
                    i["name"] == name and i["scopeVersion"] == scope_version for i in state["iterations"]
                ),
                "同名迭代范围版本已存在，请另建范围版本",
                409,
            )
            if kind == "link_iteration":
                path = self._existing_path(root, p, "04开发情况")
            else:
                folder = f"04开发情况/{name}/{scope_version}"
                path = folder + "/迭代说明.md"
                directories.append(folder)
                docs.append(
                    (
                        path,
                        f"# {name}｜{scope_version}\n\n## 本轮实现范围\n\n{scope}\n\n## 关联需求\n\n"
                        + self._reference_lines(state, refs)
                        + "\n\n当前为计划；构建、验证、批准与部署分别记录。\n",
                    )
                )
            state["iterations"].append(
                {
                    "id": new_id("iteration"),
                    "name": name,
                    "scopeVersion": scope_version,
                    "requirementVersions": refs,
                    "scope": scope,
                    "remaining": "",
                    "status": "计划中",
                    "builds": [],
                    "path": path,
                    "linked_existing": kind.startswith("link_"),
                }
            )
            return "登记迭代范围：" + name + " · " + scope_version

        if kind in ("create_build", "link_build"):
            iteration = self._find(state["iterations"], p.get("iteration_id"), "开发迭代")
            name = component(text_field(p, "name", limit=100))
            refs = self._refs(state, p, "requirement_versions")
            require(
                set(refs) <= set(iteration["requirementVersions"]), "构建需求范围应属于所选迭代的固定范围"
            )
            require(
                not any(b["name"] == name for b in iteration["builds"]),
                "此迭代已有同名构建，不覆盖原版本",
                409,
            )
            summary = text_field(p, "summary", required=False)
            if kind == "link_build":
                path = self._existing_path(root, p, "04开发情况", within=iteration["path"])
            else:
                base = self.safe_path(root, iteration["path"], must_exist=True)
                base = base if base.is_dir() else base.parent
                folder = base.relative_to(root).as_posix() + "/" + name
                path = folder + "/实现记录.md"
                directories.append(folder)
                docs.append(
                    (
                        path,
                        f"# {iteration['name']}｜{name}\n\n## 本次实现与修改\n\n{summary or '待补充。'}\n\n## 固定需求基线\n\n"
                        + self._reference_lines(state, refs)
                        + f"\n\n迭代范围版本：{iteration['scopeVersion']}\n\n代码或制品位置、启动方法与实际验证证据：待补充。登记版本不等于程序已运行。\n",
                    )
                )
            iteration["builds"].append(
                {
                    "id": new_id("build"),
                    "name": name,
                    "status": "已登记，验证待记录",
                    "path": path,
                    "summary": summary,
                    "requirementVersions": refs,
                    "iterationScopeVersion": iteration["scopeVersion"],
                    "linked_existing": kind.startswith("link_"),
                }
            )
            return "登记固定构建版本：" + iteration["name"] + " · " + name

        if kind == "create_task":
            title, owner = text_field(p, "title", limit=300), text_field(p, "owner", limit=100)
            refs = self._refs(state, p, "requirement_version_ids", required=False)
            iteration_id = p.get("iteration_id") or None
            if iteration_id:
                iteration = self._find(state["iterations"], iteration_id, "开发迭代")
                require(
                    not refs or set(refs) <= set(iteration["requirementVersions"]),
                    "行动的需求版本与迭代范围不一致",
                )
            status = text_field(p, "status", required=False, limit=50) or "待处理"
            require(
                status in TASK_STATUSES - {"已完成"},
                "新行动先记录为待处理、进行中、等待或受阻；完成请另记结果和证据",
            )
            state["tasks"].append(
                {
                    "id": new_id("task"),
                    "title": title,
                    "owner": owner,
                    "status": status,
                    "requirement_version_ids": refs,
                    "iteration_id": iteration_id,
                    "due": text_field(p, "due", required=False, limit=300),
                    "note": text_field(p, "note", required=False),
                    "evidence": "",
                    "progress": [],
                }
            )
            return "创建行动：" + title

        if kind == "update_task":
            task = self._find(state["tasks"], p.get("task_id"), "行动")
            status = text_field(p, "status", limit=50)
            require(status in TASK_STATUSES, "行动状态不正确")
            note = text_field(p, "note", limit=20000)
            evidence = text_field(p, "evidence", required=False, limit=5000)
            require(status != "已完成" or evidence, "完成行动需要填写结果证据或文件位置")
            task.setdefault("progress", []).append(
                {
                    "sequence": len(task.get("progress", [])) + 1,
                    "from_status": task["status"],
                    "status": status,
                    "note": note,
                    "evidence": evidence,
                }
            )
            task.update({"status": status, "note": note, "evidence": evidence})
            return "记录行动进展：" + task["title"] + " → " + status

        if kind == "record_validation":
            name = component(text_field(p, "name", limit=100))
            build = self._find(list(self._builds(state).values()), p.get("build_id"), "构建版本")
            refs = self._refs(state, p, "requirement_version_ids")
            require(set(refs) <= set(build["requirementVersions"]), "验证范围不能跳到该构建未绑定的需求版本")
            environment = text_field(p, "environment", limit=500)
            data_version = text_field(p, "data_version", limit=500)
            config_version = text_field(p, "config_version", limit=500)
            result = text_field(p, "result", limit=50)
            result = {"passed": "通过", "failed": "未通过", "not_run": "未运行", "sample": "样例"}.get(
                result, result
            )
            require(result in {"通过", "未通过", "部分通过", "未运行", "样例"}, "验证结论不正确")
            evidence = text_field(p, "evidence", required=False, limit=5000)
            note = text_field(p, "note", required=False, limit=20000)
            actual_run = p.get("actual_run") is True
            require(
                result != "通过" or (actual_run and evidence),
                "记录通过前，请确认已实际运行，并填写原始结果证据",
            )
            require(result not in {"未通过", "部分通过"} or evidence, "请填写本次验证结果证据")
            require(
                not any(c["name"] == name for c in state["validations"]),
                "该验证批次已存在，请使用新的复测批次名称",
                409,
            )
            folder = "05问题处理/验证记录/" + name
            path = folder + "/验证记录.md"
            directories.append(folder)
            docs.append(
                (
                    path,
                    f"# {name}\n\n结论：{result}\n\n已实际运行并核对：{'是' if actual_run else '未确认'}\n\n构建：{build['name']}\n\n环境：{environment}\n\n资料版本：{data_version}\n\n配置版本：{config_version}\n\n## 固定需求范围\n\n"
                    + self._reference_lines(state, refs)
                    + f"\n\n## 证据\n\n{evidence or '待取得。'}\n\n## 判断与下一步\n\n{note or '待补充。'}\n",
                )
            )
            state["validations"].append(
                {
                    "id": new_id("validation"),
                    "name": name,
                    "build": build["id"],
                    "requirementVersions": refs,
                    "environment": environment,
                    "dataVersion": data_version,
                    "configVersion": config_version,
                    "result": result,
                    "status": result,
                    "actual_run": actual_run,
                    "evidence": evidence,
                    "note": note,
                    "path": path,
                }
            )
            return "记录独立验证批次：" + name + " · " + result

        if kind == "record_decision":
            name = component(text_field(p, "name", limit=100))
            status = text_field(p, "status", limit=100)
            require(
                status in {"待确认", "已确认", "不通过", "附条件确认", "已批准", "拒绝", "撤回", "草稿"},
                "决定状态不正确",
            )
            scope = text_field(p, "scope")
            decider = text_field(p, "decider", required=False, limit=300)
            evidence = text_field(p, "evidence", required=False, limit=5000)
            if status in {"已确认", "附条件确认", "已批准", "通过"}:
                require(decider and evidence, "已确认的决定需要确认人、明确范围与来源证据")
            folder = "02需求/决定记录/" + name
            path = folder + "/决定记录.md"
            directories.append(folder)
            docs.append(
                (
                    path,
                    f"# {name}\n\n状态：{status}\n\n范围：{scope}\n\n确认人：{decider or '待确认'}\n\n依据：{evidence or '待取得'}\n\n本记录不执行批准或外部操作，只保存已知决定。\n",
                )
            )
            state["decisions"].append(
                {
                    "id": new_id("decision"),
                    "name": name,
                    "status": status,
                    "scope": scope,
                    "decider": decider,
                    "evidence": evidence,
                    "path": path,
                }
            )
            return "记录客户决定：" + name

        if kind in ("record_deployment", "record_delivery"):
            name = component(text_field(p, "name", limit=100))
            build = self._find(list(self._builds(state).values()), p.get("build_id"), "构建版本")
            status = text_field(p, "status", limit=100)
            allowed = (
                {"计划", "未部署", "已部署", "已回滚", "停止", "失败"}
                if kind == "record_deployment"
                else {"待组包", "已提交", "客户已确认", "已交付", "已完成", "拒绝", "撤回"}
            )
            require(status in allowed, "部署或交付状态不正确")
            evidence = text_field(p, "evidence", required=False, limit=5000)
            is_actual = status in {"已部署", "已回滚", "已交付", "已完成", "已提交", "客户已确认"}
            require(not is_actual or evidence, "实际部署或交付需要相应运行、交接证据")
            if kind == "record_deployment":
                environment = text_field(p, "environment", limit=500)
                folder = "06部署实施/部署记录/" + name
                path = folder + "/部署记录.md"
                item = {
                    "id": new_id("deployment"),
                    "name": name,
                    "build": build["id"],
                    "candidateBuild": build["id"],
                    "actualBuild": build["id"] if is_actual else None,
                    "environment": environment,
                    "status": status,
                    "evidence": evidence,
                    "path": path,
                }
                state["deployments"].append(item)
                description = (
                    f"环境：{environment}\n\n实际部署版本：{build['name'] if is_actual else '未指定'}"
                )
            else:
                refs = self._refs(state, p, "requirement_version_ids")
                require(set(refs) <= set(build["requirementVersions"]), "交付范围应属于固定构建的需求基线")
                folder = "07最终交付/交付记录/" + name
                path = folder + "/交付清单.md"
                item = {
                    "id": new_id("delivery"),
                    "name": name,
                    "build": build["id"],
                    "actualBuild": build["id"] if is_actual else None,
                    "status": status,
                    "requirementVersions": refs,
                    "evidence": evidence,
                    "path": path,
                }
                state["deliveries"].append(item)
                description = "## 固定交付范围\n\n" + self._reference_lines(state, refs)
            directories.append(folder)
            docs.append(
                (
                    path,
                    f"# {name}\n\n状态：{status}\n\n登记构建：{build['name']}\n\n{description}\n\n证据：{evidence or '待取得'}\n\n这是记录操作，不会执行部署命令、发送交付或修改客户系统。\n",
                )
            )
            return ("记录部署：" if kind == "record_deployment" else "记录交付批次：") + name

        raise WorkbenchError("不支持的管理动作")

    @staticmethod
    def _reference_lines(state, refs):
        versions = {v["id"]: (r["name"], v) for r in state["requirements"] for v in r["versions"]}
        return "\n".join(
            f"- {versions[x][0]} · {versions[x][1]['name']}；来源：{versions[x][1]['path']}" for x in refs
        )
