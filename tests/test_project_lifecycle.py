"""Isolated API acceptance for directory creation and reversible project removal."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.backup import create_backup, restore_backup
from backend.domain import KNOWN_FOLDERS
from backend.service import WorkbenchService


BUSINESS_KEYS = (
    "kind",
    "project_name",
    "context",
    "requirements",
    "iterations",
    "tasks",
    "validations",
    "decisions",
    "deployments",
    "deliveries",
)


def file_hashes(root):
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


class ProjectLifecycleAcceptance(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fde-project-lifecycle-")
        self.root = Path(self.temporary.name).resolve()
        self.parent = self.root / "explicit-project-parent"
        self.parent.mkdir()
        self.data = self.root / "independent-user-data"
        self.app = None
        self.client = None
        self.reopen()

    def tearDown(self):
        self.close()
        self.temporary.cleanup()

    @property
    def service(self):
        return self.app.state.store

    def close(self):
        if self.client:
            self.client.close()
            self.client = None
        if self.app:
            self.app.state.store.close()
            self.app = None

    def reopen(self, data=None):
        self.close()
        if data is not None:
            self.data = Path(data)
        self.app = create_app(self.data, mode="personal", port=8123)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8123")
        self.headers = {"X-Workbench-Token": self.service.token}

    def get(self, path="/api/portfolio", **kwargs):
        response = self.client.get(path, headers=self.headers, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def post(self, path, payload, expected=200):
        response = self.client.post(path, json=payload, headers=self.headers)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def preview(self, name="中文新项目"):
        return self.post("/api/projects/create-preview", {"parent_path": str(self.parent), "name": name})

    def create(self, name="中文新项目"):
        preview = self.preview(name)
        return self.post("/api/projects/create", {"preview_token": preview["preview_token"]})

    def action(self, state, kind, payload):
        return self.post(
            "/api/action",
            {
                "project_id": state["active_project"]["id"],
                "revision": state["revision"],
                "type": kind,
                "payload": payload,
            },
        )

    def full_history(self, name="有固定版本的项目"):
        state = self.create(name)
        state = self.action(
            state,
            "create_requirement",
            {
                "name": "保留来源",
                "version": "v1",
                "summary": "保留中文原件与历史固定范围",
            },
        )
        version_id = state["requirements"][0]["versions"][0]["id"]
        state = self.action(
            state,
            "create_iteration",
            {
                "name": "来源迭代",
                "scope_version": "v1",
                "requirement_versions": [version_id],
                "scope": "只实现来源引用，不自动改变后续需求",
            },
        )
        iteration_id = state["iterations"][0]["id"]
        state = self.action(
            state,
            "create_build",
            {
                "name": "固定构建001",
                "iteration_id": iteration_id,
                "requirement_versions": [version_id],
                "summary": "只登记，不声明客户程序实际运行",
            },
        )
        state = self.action(
            state,
            "record_validation",
            {
                "name": "独立检查001",
                "build_id": state["iterations"][0]["builds"][0]["id"],
                "requirement_version_ids": [version_id],
                "environment": "模拟环境",
                "data_version": "资料v1",
                "config_version": "配置v1",
                "result": "未运行",
                "actual_run": False,
                "note": "未调用真实客户应用",
            },
        )
        return self.action(
            state,
            "create_task",
            {
                "title": "独立项目的中文行动",
                "owner": "本机用户",
                "status": "进行中",
                "requirement_version_ids": [version_id],
                "iteration_id": iteration_id,
                "note": "移除和恢复后仍保留同一任务和固定范围",
            },
        )

    def test_create_preview_is_read_only_and_confirmation_is_idempotent(self):
        before = file_hashes(self.parent)
        preview = self.preview()
        target = Path(preview["root"])
        self.assertFalse(target.exists())
        self.assertEqual(self.get()["projects"], [])
        self.assertEqual(file_hashes(self.parent), before)
        self.assertEqual(preview["folders"], list(KNOWN_FOLDERS))
        state = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
        project_id = state["active_project"]["id"]
        self.assertEqual(state["active_project"]["root"], str(target))
        self.assertTrue(all((target / name).is_dir() for name in KNOWN_FOLDERS))
        self.assertIn("中文新项目", (target / "README.md").read_text(encoding="utf-8"))
        self.assertFalse((target / "工作台管理" / "管理记录.json").exists())
        self.assertEqual(state["save_status"], "saved")
        self.assertEqual(self.service.repository.pending_operations(project_id), [])
        files = file_hashes(target)
        repeated = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
        self.assertEqual(repeated["active_project"]["id"], project_id)
        self.assertEqual(repeated["revision"], state["revision"])
        self.assertEqual(len(self.get()["projects"]), 1)
        self.assertEqual(file_hashes(target), files)
        self.reopen()
        self.assertEqual(self.get("/api/state")["active_project"]["id"], project_id)

    def test_creation_rejects_path_escape_existing_targets_and_wrong_preview_kind(self):
        for name in ("../逃逸", ".", "..", ".git", "/绝对目录", "a/b", "a\\b"):
            with self.subTest(name=name):
                response = self.client.post(
                    "/api/projects/create-preview",
                    json={
                        "parent_path": str(self.parent),
                        "name": name,
                    },
                    headers=self.headers,
                )
                self.assertIn(response.status_code, (400, 403, 422), response.text)
        self.post("/api/projects/create-preview", {"parent_path": "relative-parent", "name": "项目"}, 400)
        self.post("/api/projects/create-preview", {"parent_path": str(self.data), "name": "项目"}, 403)
        missing = self.parent / "missing"
        self.post("/api/projects/create-preview", {"parent_path": str(missing), "name": "项目"}, 404)
        existing = self.parent / "已有项目"
        (existing / "02需求").mkdir(parents=True)
        (existing / "02需求" / "原件.md").write_text("保留的原件", encoding="utf-8")
        originals = file_hashes(existing)
        self.post(
            "/api/projects/create-preview", {"parent_path": str(self.parent), "name": existing.name}, 409
        )
        preview = self.post("/api/preview", {"path": str(existing)})
        self.post("/api/projects/create", {"preview_token": preview["preview_token"]}, 409)
        self.assertEqual(file_hashes(existing), originals)
        self.assertFalse(missing.exists())
        self.assertEqual(self.get()["projects"], [])

    def test_direct_parent_symlink_and_changed_parent_identity_are_refused(self):
        alias = self.root / "alias-parent"
        alias.symlink_to(self.parent, target_is_directory=True)
        self.post("/api/projects/create-preview", {"parent_path": str(alias), "name": "拒绝链接"}, 403)
        preview = self.preview("父目录发生变化")
        original = self.parent.with_name("preserved-original-parent")
        self.parent.rename(original)
        self.parent.mkdir()
        self.post("/api/projects/create", {"preview_token": preview["preview_token"]}, 409)
        self.assertFalse((self.parent / "父目录发生变化").exists())
        self.assertEqual(list(original.iterdir()), [])
        self.assertEqual(self.get()["projects"], [])

    def test_target_created_between_preview_and_confirm_is_never_overwritten(self):
        preview = self.preview("预览后的冲突")
        target = Path(preview["root"])
        target.mkdir()
        (target / "人工原件.md").write_text("不能覆盖", encoding="utf-8")
        originals = file_hashes(target)
        self.post("/api/projects/create", {"preview_token": preview["preview_token"]}, 409)
        self.assertEqual(file_hashes(target), originals)
        self.assertEqual(self.get()["projects"], [])

    def test_database_insert_failure_leaves_no_folder_or_partial_registration(self):
        preview = self.preview("数据库失败不建目录")
        with sqlite3.connect(self.data / "workbench.sqlite3") as connection:
            connection.execute(
                "CREATE TRIGGER fail_project_insert BEFORE INSERT ON projects "
                "BEGIN SELECT RAISE(ABORT, 'injected insert failure'); END"
            )
        self.post("/api/projects/create", {"preview_token": preview["preview_token"]}, 409)
        self.assertFalse(Path(preview["root"]).exists())
        self.assertEqual(self.get()["projects"], [])
        self.assertEqual(self.service.repository.pending_operations(), [])
        with sqlite3.connect(self.data / "workbench.sqlite3") as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 0)

    def test_directory_output_failure_is_visible_reopenable_and_retryable(self):
        preview = self.preview("可恢复的新建")
        with patch.object(
            self.service, "_prepare_created_root", side_effect=OSError("injected disk failure")
        ):
            state = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
        project_id = state["active_project"]["id"]
        self.assertEqual(state["save_status"], "pending_files")
        self.assertFalse(Path(preview["root"]).exists())
        self.assertTrue(state["warnings"])
        self.post("/api/projects/remove", {"project_id": project_id, "revision": state["revision"]}, 409)
        self.reopen()
        self.assertEqual(self.get("/api/state")["save_status"], "pending_files")
        repaired = self.post("/api/retry-exports", {"project_id": project_id})
        self.assertEqual(repaired["save_status"], "saved")
        self.assertEqual(repaired["revision"], state["revision"])
        self.assertTrue((Path(preview["root"]) / "README.md").is_file())
        self.assertEqual(self.service.repository.pending_operations(project_id), [])

    def test_retry_never_adopts_unowned_directory_created_after_database_commit(self):
        preview = self.preview("中断时人工创建")
        with patch.object(self.service, "_prepare_created_root", side_effect=OSError("interrupted")):
            state = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
        target = Path(preview["root"])
        target.mkdir()
        (target / "私人资料.md").write_text("中断后由人放入的资料", encoding="utf-8")
        originals = file_hashes(target)
        retried = self.post("/api/retry-exports", {"project_id": state["active_project"]["id"]})
        self.assertEqual(retried["save_status"], "pending_files")
        self.assertEqual(file_hashes(target), originals)
        self.assertFalse((target / "README.md").exists())
        self.assertFalse((target / "02需求").exists())

    def test_partial_creation_resumes_owned_root_but_preserves_changed_readme(self):
        preview = self.preview("输出后中断")
        with patch.object(self.service, "_export", side_effect=OSError("interrupted after README")):
            state = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
        target = Path(preview["root"])
        self.assertEqual(state["save_status"], "pending_files")
        self.assertTrue((target / "README.md").is_file())
        files = file_hashes(target)
        self.reopen()
        repaired = self.post("/api/retry-exports", {"project_id": state["active_project"]["id"]})
        self.assertEqual(repaired["save_status"], "saved")
        self.assertEqual(file_hashes(target), files)

        second = self.preview("中断后修改说明")
        with patch.object(self.service, "_export", side_effect=OSError("interrupted after README")):
            pending = self.post("/api/projects/create", {"preview_token": second["preview_token"]})
        readme = Path(second["root"]) / "README.md"
        readme.write_text("人工修改后的项目说明", encoding="utf-8")
        retried = self.post("/api/retry-exports", {"project_id": pending["active_project"]["id"]})
        self.assertEqual(retried["save_status"], "pending_files")
        self.assertEqual(readme.read_text(), "人工修改后的项目说明")

    def test_remove_and_restore_preserve_history_files_ids_and_project_isolation(self):
        original = self.full_history()
        project_id = original["active_project"]["id"]
        project_root = Path(original["active_project"]["root"])
        files = file_hashes(project_root)
        other = self.create("另一个独立项目")
        other_id = other["active_project"]["id"]
        other_state = self.service.repository.load(other_id)
        removed = self.post(
            "/api/projects/remove", {"project_id": project_id, "revision": original["revision"]}
        )
        self.assertEqual(removed["active_project"]["id"], other_id)
        portfolio = self.get()
        self.assertEqual([p["id"] for p in portfolio["projects"]], [other_id])
        self.assertEqual([p["id"] for p in portfolio["archived_projects"]], [project_id])
        self.assertEqual(file_hashes(project_root), files)
        kept = self.service.repository.load(project_id)
        self.assertEqual(
            {key: kept[key] for key in BUSINESS_KEYS}, {key: original[key] for key in BUSINESS_KEYS}
        )
        self.assertEqual(self.service.repository.load(other_id), other_state)
        self.assertEqual(kept["revision"], original["revision"] + 1)
        self.post("/api/projects/remove", {"project_id": project_id, "revision": original["revision"]}, 409)
        selected = self.client.post("/api/select", json={"project_id": project_id}, headers=self.headers)
        self.assertIn(selected.status_code, (404, 409), selected.text)
        preview = self.post("/api/preview", {"path": str(project_root)})
        denied = self.post("/api/connect", {"preview_token": preview["preview_token"]}, 409)
        self.assertIn("恢复", denied["error"])
        self.reopen()
        archived = self.get()["archived_projects"][0]
        self.post(
            "/api/projects/restore", {"project_id": project_id, "revision": archived["revision"] - 1}, 409
        )
        restored = self.post(
            "/api/projects/restore", {"project_id": project_id, "revision": archived["revision"]}
        )
        self.assertEqual(restored["active_project"]["id"], project_id)
        self.assertEqual(restored["revision"], original["revision"] + 2)
        self.assertEqual(len(self.get()["projects"]), 2)
        self.assertEqual(self.get()["archived_projects"], [])
        self.assertEqual(
            {key: restored[key] for key in BUSINESS_KEYS}, {key: original[key] for key in BUSINESS_KEYS}
        )
        self.assertEqual(file_hashes(project_root), files)
        with sqlite3.connect(self.data / "workbench.sqlite3") as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_remove_current_and_last_project_preserves_recovery_selection(self):
        first, second = self.create("第一个"), self.create("第二个")
        first_id, second_id = first["active_project"]["id"], second["active_project"]["id"]
        fallback = self.post(
            "/api/projects/remove", {"project_id": second_id, "revision": second["revision"]}
        )
        self.assertEqual(fallback["active_project"]["id"], first_id)
        empty = self.post("/api/projects/remove", {"project_id": first_id, "revision": first["revision"]})
        self.assertIsNone(empty["active_project"])
        self.assertEqual(empty["projects"], [])
        self.assertEqual(len(self.get()["archived_projects"]), 2)
        self.reopen()
        self.assertIsNone(self.get("/api/state")["active_project"])
        item = next(p for p in self.get()["archived_projects"] if p["id"] == second_id)
        restored = self.post("/api/projects/restore", {"project_id": second_id, "revision": item["revision"]})
        self.assertEqual(restored["active_project"]["id"], second_id)
        self.assertEqual([p["id"] for p in restored["projects"]], [second_id])
        self.assertEqual(len(self.get()["archived_projects"]), 1)

    def test_backup_restore_preserves_removed_project_and_history(self):
        original = self.full_history("备份中的已移除项目")
        project_id = original["active_project"]["id"]
        self.post("/api/projects/remove", {"project_id": project_id, "revision": original["revision"]})
        archived_before = self.get()["archived_projects"][0]
        kept = self.service.repository.load(project_id)
        self.close()
        backup = create_backup(self.data)
        restored_data = self.root / "restored-user-data"
        restore_backup(backup["backup"], restored_data)
        self.reopen(restored_data)
        portfolio = self.get()
        self.assertEqual(portfolio["projects"], [])
        self.assertEqual(portfolio["archived_projects"][0]["id"], project_id)
        self.assertEqual(portfolio["archived_projects"][0]["revision"], archived_before["revision"])
        self.assertEqual(self.service.repository.load(project_id), kept)
        restored = self.post(
            "/api/projects/restore",
            {
                "project_id": project_id,
                "revision": portfolio["archived_projects"][0]["revision"],
            },
        )
        self.assertEqual(
            {key: restored[key] for key in BUSINESS_KEYS}, {key: original[key] for key in BUSINESS_KEYS}
        )
        self.assertEqual(restored["active_project"]["root"], original["active_project"]["root"])

    def test_pending_creation_symlink_never_writes_outside_the_selected_parent(self):
        preview = self.preview("不能跟随中断后的链接")
        with patch.object(self.service, "_prepare_created_root", side_effect=OSError("interrupted")):
            state = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
        outside = self.root / "outside-unapproved-target"
        outside.mkdir()
        (outside / "原件.md").write_text("保留外部原件", encoding="utf-8")
        originals = file_hashes(outside)
        Path(preview["root"]).symlink_to(outside, target_is_directory=True)
        retried = self.post("/api/retry-exports", {"project_id": state["active_project"]["id"]})
        self.assertEqual(retried["save_status"], "pending_files")
        self.assertEqual(file_hashes(outside), originals)
        self.assertFalse((outside / "README.md").exists())
        self.assertFalse((outside / "02需求").exists())

    def test_restore_pending_demo_creation_rebases_parent_and_can_resume(self):
        demo_data = self.root / "demo-with-pending-creation"
        demo = WorkbenchService(demo_data, mode="demo")
        try:
            preview = demo.preview_create_project(str(demo.projects_root), "恢复后继续创建")
            with patch.object(demo, "_prepare_created_root", side_effect=OSError("interrupted before mkdir")):
                saved = demo.create_project(preview["preview_token"])
            project_id = saved["active_project"]["id"]
            self.assertEqual(saved["save_status"], "pending_files")
            self.assertFalse(Path(preview["root"]).exists())
        finally:
            demo.close()
        backup = create_backup(demo_data)
        restored_data = self.root / "restored-demo-with-pending-creation"
        restore_backup(backup["backup"], restored_data)
        restored = WorkbenchService(restored_data, mode="demo")
        try:
            repaired = restored.retry_exports(project_id)
            self.assertEqual(repaired["save_status"], "saved")
            target = Path(repaired["active_project"]["root"])
            self.assertEqual(target, restored_data / "演示项目" / "恢复后继续创建")
            self.assertTrue(all((target / name).is_dir() for name in KNOWN_FOLDERS))
            self.assertTrue((target / "README.md").is_file())
            self.assertFalse(Path(preview["root"]).exists())
            self.assertEqual(restored.repository.pending_operations(project_id), [])
        finally:
            restored.close()

    def test_binary_conflicting_creation_marker_or_readme_stays_pending_without_overwrite(self):
        for filename in (".fde-project-created.json", "README.md"):
            with self.subTest(filename=filename):
                preview = self.preview("二进制冲突" + ("归属" if filename.startswith(".") else "说明"))
                with patch.object(self.service, "_export", side_effect=OSError("interrupted after files")):
                    saved = self.post("/api/projects/create", {"preview_token": preview["preview_token"]})
                target = Path(preview["root"]) / filename
                conflicting = b"\xff\xfe\x00invalid-utf8"
                target.write_bytes(conflicting)
                retried = self.post("/api/retry-exports", {"project_id": saved["active_project"]["id"]})
                self.assertEqual(retried["save_status"], "pending_files")
                self.assertEqual(target.read_bytes(), conflicting)
                self.assertEqual(retried["revision"], saved["revision"])

    def test_lifecycle_requests_require_strict_revision_and_demo_removal_is_not_reseeded(self):
        state = self.create("参数校验项目")
        for path in ("/api/projects/remove", "/api/projects/restore"):
            self.post(path, {"project_id": state["active_project"]["id"], "revision": True}, 422)
        self.assertEqual(len(self.get()["projects"]), 1)
        demo_data = self.root / "isolated-demo-data"
        demo = WorkbenchService(demo_data, mode="demo")
        try:
            projects = demo.portfolio()["projects"]
            self.assertEqual(len(projects), 3)
            original_files = file_hashes(demo.projects_root)
            for project in projects:
                demo.remove_project(project["id"], project["revision"])
            self.assertEqual(demo.portfolio()["projects"], [])
            self.assertEqual(len(demo.portfolio()["archived_projects"]), 3)
            self.assertEqual(file_hashes(demo.projects_root), original_files)
        finally:
            demo.close()
        resumed = WorkbenchService(demo_data, mode="demo")
        try:
            self.assertEqual(resumed.portfolio()["projects"], [])
            self.assertEqual(len(resumed.portfolio()["archived_projects"]), 3)
            self.assertIsNone(resumed.state()["active_project"])
        finally:
            resumed.close()


if __name__ == "__main__":
    unittest.main()
