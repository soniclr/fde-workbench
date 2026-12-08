"""Isolated acceptance for adding missing scaffold files without adopting a project."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.config import SOURCE_ROOT
from backend.domain import KNOWN_FOLDERS, WorkbenchError
from backend.project_initialization import (
    apply_initialization_plan,
    build_initialization_plan,
    public_initialization_plan,
)
from backend.project_template import OWNER_FILE, TEMPLATE_PATH, check_project


DOCUMENTS = (
    "README.md", "README.html", "AGENTS.md", "AGENTS.html", "FDE项目规范.md", "FDE项目规范.html",
    "02需求/业务问题与范围.md", "02需求/业务问题与范围.html",
    "04开发情况/技术策略与系统设计.md", "04开发情况/技术策略与系统设计.html",
)


def contents(root):
    """Include empty directories and modification times, never follow links."""
    result = {}
    for entry in root.rglob("*"):
        relative = entry.relative_to(root).as_posix()
        stat = entry.lstat()
        if entry.is_symlink():
            result[relative] = ("link", os.readlink(entry), stat.st_mtime_ns)
        elif entry.is_file():
            result[relative] = ("file", entry.read_bytes(), stat.st_mtime_ns)
        elif entry.is_dir():
            result[relative] = ("directory", stat.st_mtime_ns)
    return result


class ProjectInitializationAcceptance(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fde-initialize-")
        self.base = Path(self.temporary.name).resolve()
        self.parent = self.base / "explicit delivery parent"
        self.parent.mkdir()
        self.data = self.base / "independent user data"
        self.app = create_app(self.data, mode="personal", port=8123)
        self.service = self.app.state.store
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8123")
        self.headers = {"X-Workbench-Token": self.service.token}

    def tearDown(self):
        self.client.close()
        self.service.close()
        self.temporary.cleanup()

    def database_contents(self):
        with sqlite3.connect(self.data / "workbench.sqlite3") as connection:
            return tuple(connection.iterdump())

    def preview(self, root):
        return self.service.preview_initialize_project(str(root))

    def initialize(self, root):
        preview = self.preview(root)
        self.assertTrue(preview["can_apply"], preview)
        return self.service.initialize_project(preview["preview_token"])

    def test_preview_is_read_only_and_apply_only_builds_structure_without_registration(self):
        root = self.parent / "中文初始化项目"
        before_files, before_database = contents(self.parent), self.database_contents()
        preview = self.preview(root)
        self.assertFalse(root.exists())
        self.assertEqual(contents(self.parent), before_files)
        self.assertEqual(self.database_contents(), before_database)
        self.assertEqual(preview["folders"], list(KNOWN_FOLDERS))
        self.assertEqual(set(preview["documents"]), set(DOCUMENTS))
        self.assertTrue(preview["can_apply"])
        self.assertTrue(all(entry["status"] == "create" for entry in preview["entries"]))

        result = self.service.initialize_project(preview["preview_token"])
        self.assertEqual(result["status"], "initialized")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["root"], str(root))
        self.assertTrue(all((root / folder).is_dir() for folder in KNOWN_FOLDERS))
        self.assertTrue(all((root / document).is_file() for document in DOCUMENTS))
        self.assertFalse((root / OWNER_FILE).exists())
        self.assertFalse((root / "项目状态.json").exists())
        self.assertEqual(self.database_contents(), before_database)
        self.assertEqual(self.service.portfolio()["projects"], [])
        self.assertEqual(check_project(str(root))["status"], "not_initialized")

    def test_partial_existing_project_preserves_originals_and_repeat_is_a_noop(self):
        root = self.parent / "已有人工材料"
        (root / "02需求").mkdir(parents=True)
        originals = {
            root / "README.md": "# 人工说明\n\n保留当前范围与来源，不采用初始化文字。\n",
            root / "02需求" / "业务问题与范围.md": "# 已核对范围\n\n来自人工记录。\n",
            root / "02需求" / "原始附件.bin": b"\xff\x00\xfe\x80",
        }
        for path, body in originals.items():
            path.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in originals}
        database_before = self.database_contents()
        preview = self.preview(root)
        entries = {entry["path"]: entry["status"] for entry in preview["entries"]}
        self.assertEqual(entries["02需求"], "keep")
        self.assertEqual(entries["README.md"], "keep")
        self.assertEqual(entries["04开发情况"], "create")
        result = self.service.initialize_project(preview["preview_token"])
        self.assertEqual(result["status"], "initialized")
        self.assertIn("README.md", result["kept"])
        for path, original in before.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), original)
        self.assertIn("人工说明", (root / "README.html").read_text(encoding="utf-8"))
        self.assertIn("已核对范围", (root / "02需求/业务问题与范围.html").read_text(encoding="utf-8"))
        after = contents(root)
        repeated = self.initialize(root)
        self.assertEqual(repeated["status"], "unchanged")
        self.assertEqual(repeated["created"], [])
        self.assertEqual(repeated["errors"], [])
        self.assertEqual(contents(root), after)
        self.assertEqual(self.database_contents(), database_before)

    def test_existing_html_is_kept_when_its_missing_markdown_is_added(self):
        root = self.parent / "只有现行阅读稿"
        root.mkdir()
        html = root / "README.html"
        html.write_text("<!doctype html><p>用户提供的现行阅读稿</p>", encoding="utf-8")
        original = (html.read_bytes(), html.stat().st_mtime_ns)
        preview = self.preview(root)
        self.assertTrue(preview.get("warnings"), preview)
        self.service.initialize_project(preview["preview_token"])
        self.assertEqual((html.read_bytes(), html.stat().st_mtime_ns), original)
        self.assertTrue((root / "README.md").is_file())

    def test_html_derived_from_existing_markdown_escapes_active_content(self):
        root = self.parent / "含特殊字符的正文"
        root.mkdir()
        markdown = "# 人工 & 原件\n\n<script>alert('do not execute')</script>\n"
        (root / "AGENTS.md").write_text(markdown, encoding="utf-8")
        self.initialize(root)
        html = (root / "AGENTS.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual((root / "AGENTS.md").read_text(encoding="utf-8"), markdown)

    def test_file_directory_and_symlink_conflicts_prevent_all_writes(self):
        outside = self.base / "unselected external files"
        outside.mkdir()
        (outside / "原件.md").write_text("不能写入此目录", encoding="utf-8")
        for name, relative, kind in (
            ("目录被文件占用", "00合同", "file"),
            ("文档被目录占用", "README.md", "directory"),
            ("交付目录链接", "04开发情况", "link"),
            ("文档链接", "AGENTS.md", "broken_link"),
        ):
            with self.subTest(name=name):
                root = self.parent / name
                root.mkdir()
                target = root / relative
                if kind == "file":
                    target.write_text("人工保留的同名文件", encoding="utf-8")
                elif kind == "directory":
                    target.mkdir()
                else:
                    target.symlink_to(outside if kind == "link" else outside / "missing.md",
                                      target_is_directory=kind == "link")
                before, external = contents(root), contents(outside)
                preview = self.preview(root)
                self.assertFalse(preview["can_apply"])
                self.assertTrue(any(entry["status"] == "conflict" for entry in preview["entries"]))
                with self.assertRaises(WorkbenchError):
                    self.service.initialize_project(preview["preview_token"])
                self.assertEqual(contents(root), before)
                self.assertEqual(contents(outside), external)
        self.assertEqual(self.service.portfolio()["projects"], [])

    def test_unsafe_roots_ancestors_and_missing_parent_are_refused_without_writes(self):
        target = self.parent / "actual directory"
        target.mkdir()
        alias = self.parent / "alias directory"
        alias.symlink_to(target, target_is_directory=True)
        before = contents(self.parent)
        for root in (
            Path("relative-path"), Path("/"), Path.home(), SOURCE_ROOT,
            self.data, self.data / "nested project", self.base,
            alias, alias / "new child", self.parent / "missing parent" / "new leaf",
        ):
            with self.subTest(root=root), self.assertRaises(WorkbenchError):
                self.preview(root)
        self.assertEqual(contents(self.parent), before)

    def test_stale_root_parent_template_and_markdown_are_rejected(self):
        # Swapping an existing root does not transfer the original authorization.
        root = self.parent / "root identity"
        root.mkdir()
        preview = self.preview(root)
        root.rename(self.parent / "preserved original root")
        root.mkdir()
        before = contents(root)
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertEqual(contents(root), before)

        missing = self.parent / "new leaf"
        preview = self.preview(missing)
        self.parent.rename(self.base / "preserved original parent")
        self.parent.mkdir()
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertFalse(missing.exists())

        template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
        template["version"] = "99.0.0"
        replacement = self.base / "replacement-template.json"
        replacement.write_text(json.dumps(template, ensure_ascii=False), encoding="utf-8")
        preview = self.preview(missing)
        with patch("backend.project_template.TEMPLATE_PATH", replacement), self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertFalse(missing.exists())

        root = self.parent / "source markdown changed"
        root.mkdir()
        markdown = root / "README.md"
        markdown.write_text("# 预览时的正文\n", encoding="utf-8")
        preview = self.preview(root)
        markdown.write_text("# 预览后更新的现行正文\n", encoding="utf-8")
        before = contents(root)
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertEqual(contents(root), before)

    def test_mid_write_failure_is_visible_and_a_fresh_preview_can_resume(self):
        import backend.project_scaffold as scaffold

        root = self.parent / "recoverable interrupted output"
        root.mkdir()
        original = root / "已有原件.md"
        original.write_text("不会因为写入中断而改动", encoding="utf-8")
        database_before = self.database_contents()
        write = scaffold.atomic_text

        def interrupted(path, body, *args, **kwargs):
            if Path(path).name == "AGENTS.md":
                raise OSError("injected output failure")
            return write(path, body, *args, **kwargs)

        preview = self.preview(root)
        with patch("backend.project_scaffold.atomic_text", side_effect=interrupted):
            result = self.service.initialize_project(preview["preview_token"])
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["errors"])
        self.assertTrue(all("path" in error and "error" in error for error in result["errors"]))
        self.assertTrue(result["created"])
        self.assertTrue((root / "README.md").is_file())
        self.assertEqual(original.read_text(encoding="utf-8"), "不会因为写入中断而改动")
        self.assertEqual(self.database_contents(), database_before)
        resumed = self.initialize(root)
        self.assertEqual(resumed["status"], "initialized")
        self.assertEqual(resumed["errors"], [])
        self.assertTrue(all((root / name).is_file() for name in DOCUMENTS))
        self.assertEqual(self.database_contents(), database_before)

    def test_standalone_plan_and_writer_do_not_create_a_data_directory(self):
        data = self.base / "unused standalone data"
        root = self.parent / "standalone initialized project"
        before = contents(self.parent)
        plan = build_initialization_plan(str(root), data)
        public = public_initialization_plan(plan)
        self.assertEqual(set(public["documents"]), set(DOCUMENTS))
        self.assertEqual(contents(self.parent), before)
        self.assertFalse(data.exists())
        result = apply_initialization_plan(plan, data)
        self.assertEqual(result["status"], "initialized")
        self.assertFalse(data.exists())
        self.assertTrue(all((root / name).is_file() for name in DOCUMENTS))
        self.assertFalse((root / OWNER_FILE).exists())

    def test_registered_project_keeps_its_owner_selection_and_database_history(self):
        create = self.service.preview_create_project(str(self.parent), "已登记项目")
        state = self.service.create_project(create["preview_token"])
        root = Path(create["root"])
        owner = (root / OWNER_FILE).read_bytes()
        (root / "04开发情况/技术策略与系统设计.html").unlink()
        database_before = self.database_contents()
        result = self.initialize(root)
        self.assertEqual(result["status"], "initialized")
        self.assertEqual(self.database_contents(), database_before)
        self.assertEqual((root / OWNER_FILE).read_bytes(), owner)
        self.assertEqual(self.service.state()["active_project"], state["active_project"])

    def test_new_markdown_after_preview_requires_a_fresh_reading_copy_plan(self):
        root = self.parent / "预览后新加正文"
        root.mkdir()
        preview = self.preview(root)
        markdown = root / "README.md"
        markdown.write_text("# 刚加入的人工现行稿\n", encoding="utf-8")
        before = contents(root)
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertEqual(contents(root), before)
        self.initialize(root)
        self.assertIn("刚加入的人工现行稿", (root / "README.html").read_text(encoding="utf-8"))

    def test_changed_creation_or_preservation_actions_require_another_preview(self):
        root = self.parent / "预览后新加阅读稿"
        root.mkdir()
        preview = self.preview(root)
        (root / "README.html").write_text("<p>人工现行阅读稿</p>", encoding="utf-8")
        before = contents(root)
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertEqual(contents(root), before)

        self.initialize(root)
        preview = self.preview(root)
        (root / "AGENTS.md").unlink()
        before = contents(root)
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(preview["preview_token"])
        self.assertEqual(contents(root), before)

    def test_demo_initialization_stays_inside_its_explicit_project_directory(self):
        data = self.base / "isolated demo data"
        demo_root = data / "演示项目"
        demo_root.mkdir(parents=True)
        for root in (self.parent / "outside demo", data, demo_root):
            with self.subTest(root=root), self.assertRaises(WorkbenchError):
                build_initialization_plan(str(root), data, mode="demo")
        root = demo_root / "显式模拟项目"
        plan = build_initialization_plan(str(root), data, mode="demo")
        result = apply_initialization_plan(plan, data, mode="demo")
        self.assertEqual(result["status"], "initialized")
        self.assertFalse((data / "workbench.sqlite3").exists())
        self.assertTrue(all((root / name).is_file() for name in DOCUMENTS))

    def test_tokens_cannot_cross_operations_or_sessions(self):
        root = self.parent / "token checked project"
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project("missing-preview-token")
        create = self.service.preview_create_project(str(self.parent), "separate new project")
        with self.assertRaises(WorkbenchError):
            self.service.initialize_project(create["preview_token"])
        initialize = self.preview(root)
        with self.assertRaises(WorkbenchError):
            self.service.create_project(initialize["preview_token"])
        with patch("backend.project_creation.time.monotonic", return_value=float("inf")):
            with self.assertRaises(WorkbenchError):
                self.service.initialize_project(initialize["preview_token"])
        self.assertFalse(root.exists())
        self.assertEqual(self.service.portfolio()["projects"], [])

    def test_api_authentication_typed_requests_and_initialization_round_trip(self):
        preview_path, apply_path = "/api/projects/initialize-preview", "/api/projects/initialize"
        root = self.parent / "API指定项目"
        for path, payload in ((preview_path, {"path": str(root)}), (apply_path, {"preview_token": "x"})):
            self.assertEqual(self.client.post(path, json=payload).status_code, 403)
            denied = self.client.post(path, json=payload,
                                      headers={**self.headers, "Origin": "https://outside.example"})
            self.assertEqual(denied.status_code, 403)
        for payload in ({}, {"path": 4}, {"path": str(root), "overwrite": True}):
            response = self.client.post(preview_path, json=payload, headers=self.headers)
            self.assertEqual(response.status_code, 422, response.text)
        response = self.client.post(apply_path, json={"preview_token": ""}, headers=self.headers)
        self.assertEqual(response.status_code, 422, response.text)
        response = self.client.post(apply_path, json={"preview_token": "unknown"}, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        response = self.client.post(preview_path, json={"path": str(root)}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(root.exists())
        token = response.json()["preview_token"]
        response = self.client.post(apply_path, json={"preview_token": token}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "initialized")
        before = contents(root)
        repeated = self.client.post(apply_path, json={"preview_token": token}, headers=self.headers)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(contents(root), before)
        self.assertEqual(self.service.portfolio()["projects"], [])


if __name__ == "__main__":
    unittest.main()
