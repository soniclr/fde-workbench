"""Explicit project-directory creation with a durable, recoverable file operation."""

from __future__ import annotations

from pathlib import Path
import secrets
import time

from .config import SOURCE_ROOT
from .domain import KNOWN_FOLDERS, atomic_text, component, json_text, new_id, require

OWNER_FILE = ".fde-project-created.json"


class ProjectCreationMixin:
    def _creation_parent(self, raw):
        require(isinstance(raw, str) and raw.strip(), "请指定已有父目录的完整路径")
        path = Path(raw.strip()).expanduser()
        require(path.is_absolute(), "请填写父目录的完整绝对路径")
        require(not path.is_symlink(), "父目录不能是符号链接", 403)
        parent = path.resolve()
        require(parent.is_dir(), "父目录不存在，请选择已有目录", 404)
        require(parent != Path(parent.anchor), "请选择具体的项目父目录")
        require(not parent.is_relative_to(SOURCE_ROOT), "项目数据目录需位于产品源码之外", 403)
        if self.mode == "demo":
            require(
                parent.is_relative_to(self.projects_root.resolve()), "演示模式只能在演示项目目录内创建", 403
            )
        else:
            require(not parent.is_relative_to(self.data_dir), "项目目录需与工作台数据库、备份等数据分开", 403)
        return parent

    @staticmethod
    def _parent_identity(parent):
        stat = parent.stat()
        return {"device": stat.st_dev, "inode": stat.st_ino}

    def preview_create_project(self, parent_path, name):
        with self.lock:
            name = component(name)
            parent = self._creation_parent(parent_path)
            root = parent / name
            require(
                not root.exists() and not root.is_symlink(),
                "同名目录已存在，请使用“接入已有项目”或更换名称",
                409,
            )
            require(
                not any(
                    p["root"] == str(root)
                    for p in self.repository.registry(include_archived=True)["projects"]
                ),
                "此目录已有项目登记，请使用原项目或在已移除列表恢复",
                409,
            )
            token = secrets.token_urlsafe(24)
            self.previews[token] = {
                "kind": "create_project",
                "root": str(root),
                "parent": str(parent),
                "parent_identity": self._parent_identity(parent),
                "name": name,
                "project_id": new_id("project"),
                "operation_id": new_id("operation"),
                "created": time.monotonic(),
            }
            return {
                "preview_token": token,
                "name": name,
                "root": str(root),
                "parent_path": str(parent),
                "folders": list(KNOWN_FOLDERS),
                "will_create": [*KNOWN_FOLDERS, "README.md", "工作台项目登记"],
                "note": "预览不创建文件。确认后建立新目录并登记，不覆盖已有目录或原件。",
            }

    def create_project(self, preview_token):
        with self.lock:
            preview = self.previews.get(preview_token)
            require(
                preview
                and preview.get("kind") == "create_project"
                and time.monotonic() - preview["created"] < 1800,
                "新建预览已失效，请重新预览",
                409,
            )
            # A repeated confirmation after a lost response returns the same identity.
            existing = next(
                (
                    p
                    for p in self.repository.registry(include_archived=True)["projects"]
                    if p["id"] == preview["project_id"]
                ),
                None,
            )
            if existing:
                require(not existing.get("archived"), "此项目已移除，请从已移除项目列表恢复", 409)
                return self.state(existing["id"])
            parent = self._creation_parent(preview["parent"])
            require(
                self._parent_identity(parent) == preview["parent_identity"],
                "父目录已发生变化，请重新预览",
                409,
            )
            root = parent / preview["name"]
            require(
                str(root) == preview["root"] and not root.exists() and not root.is_symlink(),
                "同名目录已存在，未覆盖；请更名或接入已有项目",
                409,
            )
            project = {
                "id": preview["project_id"],
                "name": preview["name"],
                "root": str(root),
                "demo": self.mode == "demo",
            }
            state = self.empty_state(project["name"])
            state["activity"].append(
                {
                    "sequence": 1,
                    "revision": 0,
                    "type": "create_project",
                    "summary": "新建项目目录并接入工作台",
                    "detail": "由本机用户确认父目录和名称；建立00合同至07最终交付，项目范围与批准仍待核对。",
                }
            )
            content = f"# {project['name']}\n\n此目录由 FDE 工作台创建。\n\n"
            content += "## 交付目录\n\n" + "\n".join("- " + folder for folder in KNOWN_FOLDERS)
            content += "\n\n## 管理记录\n\n管理主存为工作台独立用户目录中的 SQLite；本目录不维护第二套可写 JSON 状态。\n\n项目目标、阶段、范围和确认依据请在工作台补充；创建目录不代表客户已批准或项目已交付。\n"
            operation = {
                "id": preview["operation_id"],
                "project_id": project["id"],
                "revision": 0,
                "kind": "create_project",
                "root": str(root),
                "parent": str(parent),
                "parent_identity": preview["parent_identity"],
                "directories": list(KNOWN_FOLDERS),
                "docs": [["README.md", content]],
            }
            # This transaction commits the project and the complete file intent together.
            # If disk output fails, state() visibly reports pending_files and retry can resume.
            self.repository.import_projects([(project, state)], project["id"], operations=[operation])
            self.retry_exports(project["id"])
            return self.state(project["id"])

    def _prepare_created_root(self, operation):
        parent = self._creation_parent(operation["parent"])
        require(
            self._parent_identity(parent) == operation["parent_identity"],
            "创建时的父目录已变化，请核对后重试",
            409,
        )
        root = Path(operation["root"])
        require(root.parent == parent and component(root.name) == root.name, "新建项目路径不正确", 403)
        require(not root.is_symlink(), "新建项目目录不能是符号链接", 403)
        owner = {
            "format": "fde-project-creation-v1",
            "project_id": operation["project_id"],
            "operation_id": operation["id"],
        }
        if not root.exists():
            # mkdir is exclusive: a concurrent unrelated directory is never adopted.
            root.mkdir(mode=0o700)
            atomic_text(root / OWNER_FILE, json_text(owner), exclusive=True)
        else:
            marker = root / OWNER_FILE
            require(
                root.is_dir() and marker.is_file() and not marker.is_symlink(),
                "同名目录已存在且无法核对创建归属，未覆盖；请保留该目录并核对位置后重试",
                409,
            )
            require(
                marker.read_bytes() == json_text(owner).encode("utf-8"), "目录属于其他创建操作，未覆盖", 409
            )
        for relative in operation["directories"]:
            require(relative in KNOWN_FOLDERS, "新建交付目录不在标准结构中", 403)
            folder = root / relative
            require(
                not folder.is_symlink() and folder.resolve().is_relative_to(root), "交付目录位置不正确", 403
            )
            folder.mkdir(exist_ok=True)
        return root
