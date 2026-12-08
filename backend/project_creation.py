"""Explicit project-directory creation with a durable, recoverable file operation."""

from __future__ import annotations

from pathlib import Path
import secrets
import time

from .domain import atomic_text, component, json_text, new_id, require
from .project_initialization import (
    apply_initialization_plan, build_initialization_plan, public_initialization_plan,
)
from .project_template import (
    OWNER_FILE, build_creation_plan, creation_parent, load_template, public_plan, scaffold_snapshot,
)


class ProjectCreationMixin:
    def preview_initialize_project(self, raw_path):
        with self.lock:
            plan = build_initialization_plan(raw_path, self.data_dir, self.mode)
            token = secrets.token_urlsafe(24)
            self.previews[token] = {"kind": "initialize_project", "plan": plan, "created": time.monotonic()}
            return {**public_initialization_plan(plan), "preview_token": token}

    def initialize_project(self, preview_token):
        with self.lock:
            preview = self.previews.get(preview_token)
            require(preview and preview.get("kind") == "initialize_project"
                    and time.monotonic() - preview["created"] < 1800,
                    "初始化预览已失效，请重新预览", 409)
            if "result" not in preview:
                preview["result"] = apply_initialization_plan(preview["plan"], self.data_dir, self.mode)
            return preview["result"]

    def _creation_parent(self, raw):
        return creation_parent(raw, self.data_dir, self.mode)

    @staticmethod
    def _parent_identity(parent):
        stat = parent.stat()
        return {"device": stat.st_dev, "inode": stat.st_ino}

    def preview_create_project(self, parent_path, name):
        with self.lock:
            plan = build_creation_plan(parent_path, name, self.data_dir, self.mode)
            root, parent = Path(plan["root"]), Path(plan["parent_path"])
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
                **plan,
                "parent": str(parent),
                "project_id": new_id("project"),
                "operation_id": new_id("operation"),
                "created": time.monotonic(),
            }
            return {
                **public_plan(plan),
                "preview_token": token,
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
            _, current_template = load_template()
            require(current_template == preview["template"], "项目模板已变化，请重新预览后确认", 409)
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
                    "detail": "按仓库Skill " + preview["template"]["id"] + " / "
                    + preview["template"]["version"] + " 初始化交付目录与工作约定；范围与批准仍待核对。",
                }
            )
            operation = {
                "id": preview["operation_id"],
                "project_id": project["id"],
                "revision": 0,
                "kind": "create_project",
                "root": str(root),
                "parent": str(parent),
                "parent_identity": preview["parent_identity"],
                "directories": preview["folders"],
                "docs": preview["docs"],
                "template": preview["template"],
                "scaffold": scaffold_snapshot(preview),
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
        # The complete output snapshot lives in the durable operation. Old intents
        # keep their old marker and never load current template assets on retry.
        if "template" in operation:
            owner.update(template=operation["template"], scaffold=operation["scaffold"])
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
        return root
