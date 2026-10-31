"""Personal persistence acceptance checks; all sources and data live in temporary directories."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from legacy.demo.app.server import WorkbenchStore
from legacy.demo.app.seed_demo import ensure_demo
from backend.backup import create_backup, restore_backup, verify_backup
from backend.domain import WorkbenchError
from backend.service import WorkbenchService
from backend.transfer import import_legacy, preview_legacy


STATE_KEYS = (
    "kind",
    "project_name",
    "revision",
    "context",
    "requirements",
    "iterations",
    "tasks",
    "validations",
    "decisions",
    "deployments",
    "deliveries",
    "activity",
)


def hashes(root):
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def state_fields(value):
    return {key: value[key] for key in STATE_KEYS}


class PersistenceAcceptance(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fde-persistence-")
        self.root = Path(self.temporary.name).resolve()
        self.legacy = WorkbenchStore(self.root / "legacy-runtime")
        ensure_demo(self.legacy)
        self.data = self.root / "personal-data"
        self.services = []

    def tearDown(self):
        for service in self.services:
            service.close()
        self.temporary.cleanup()

    def service(self, data=None, mode="personal"):
        result = WorkbenchService(data or self.data, mode=mode)
        self.services.append(result)
        return result

    def migrate(self):
        preview = preview_legacy(self.legacy.data_dir)
        result = import_legacy(self.data, self.legacy.data_dir, expected_digest=preview["digest"])
        self.assertEqual(result["status"], "imported")
        return result

    def test_personal_start_is_empty_and_cannot_seed(self):
        service = self.service()
        self.assertEqual(service.portfolio()["projects"], [])
        self.assertIsNone(service.state()["active_project"])
        with self.assertRaises(WorkbenchError):
            service.demo()
        self.assertEqual(service.portfolio()["projects"], [])
        self.assertFalse((self.data / "演示项目").exists())

    def test_data_directory_mode_is_fixed_and_demo_resume_preserves_actions(self):
        personal = self.service()
        personal.close()
        with self.assertRaises(WorkbenchError):
            self.service(mode="demo")
        demo_data = self.root / "separate-demo-data"
        demo = self.service(demo_data, mode="demo")
        state = demo.state()
        self.assertEqual(len(state["projects"]), 3)
        self.assertTrue(all(p["demo"] for p in state["projects"]))
        pid = state["active_project"]["id"]
        saved = demo.action(
            pid,
            state["revision"],
            "update_task",
            {
                "task_id": state["tasks"][0]["id"],
                "status": "进行中",
                "note": "独立 SQLite 演示模式实际保存",
            },
        )
        demo.close()
        reopened = self.service(demo_data, mode="demo")
        self.assertEqual(state_fields(reopened.state(pid)), state_fields(saved))
        reopened.close()
        with self.assertRaises(WorkbenchError):
            self.service(demo_data, mode="personal")

    def test_migration_preview_import_idempotence_and_originals(self):
        # Nullable extension data must survive a relational import together with known fields.
        first = self.legacy._registry()["projects"][0]
        source_file = Path(first["root"]) / "工作台管理" / "管理记录.json"
        raw = json.loads(source_file.read_text())
        raw["tasks"][0]["external_optional"] = None
        raw["tasks"][0]["extension"] = {"中文": ["原话", None, ""]}
        source_file.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        originals = hashes(self.legacy.data_dir)
        preview = preview_legacy(self.legacy.data_dir)
        self.assertEqual(preview["project_count"], 3)
        self.assertEqual(hashes(self.legacy.data_dir), originals)
        self.assertFalse(self.data.exists())
        self.migrate()
        service = self.service()
        actual_projects = service.portfolio()["projects"]
        self.assertEqual(
            [p["id"] for p in actual_projects], [p["id"] for p in self.legacy._registry()["projects"]]
        )
        for old in self.legacy._registry()["projects"]:
            original = json.loads((Path(old["root"]) / "工作台管理" / "管理记录.json").read_text())
            self.assertEqual(state_fields(service.state(old["id"])), state_fields(original))
        service.close()
        repeated = import_legacy(self.data, self.legacy.data_dir, expected_digest=preview["digest"])
        self.assertEqual(repeated["status"], "already_imported")
        self.assertEqual(len(self.service().portfolio()["projects"]), 3)
        self.assertEqual(hashes(self.legacy.data_dir), originals)

    def test_rebound_extracted_legacy_runtime_ignores_stale_absolute_paths(self):
        extracted = self.root / "extracted-runtime"
        shutil.copytree(self.legacy.data_dir, extracted)
        # Registry intentionally still contains paths belonging to the old copy.
        shutil.rmtree(self.legacy.data_dir)
        preview = preview_legacy(extracted)
        self.assertEqual(preview["project_count"], 3)
        self.assertTrue(all(Path(p["source_root"]).is_relative_to(extracted) for p in preview["projects"]))
        import_legacy(self.data, extracted, expected_digest=preview["digest"])
        service = self.service()
        self.assertTrue(all(p["available"] for p in service.portfolio()["projects"]))
        self.assertTrue(
            all(Path(p["root"]).is_relative_to(self.data) for p in service._registry()["projects"])
        )

    def test_stale_migration_preview_rejects_before_switch(self):
        preview = preview_legacy(self.legacy.data_dir)
        state = self.legacy.state()
        self.legacy.action(
            state["active_project"]["id"],
            state["revision"],
            "update_task",
            {
                "task_id": state["tasks"][0]["id"],
                "status": "进行中",
                "note": "预览后新保存的中文进展",
            },
        )
        originals = hashes(self.legacy.data_dir)
        with self.assertRaises(WorkbenchError):
            import_legacy(self.data, self.legacy.data_dir, expected_digest=preview["digest"])
        self.assertFalse((self.data / "workbench.sqlite3").exists())
        self.assertEqual(hashes(self.legacy.data_dir), originals)

    def test_invalid_relationship_fails_candidate_without_losing_either_side(self):
        personal = self.service()
        personal.close()
        project = self.legacy._registry()["projects"][0]
        source = Path(project["root"]) / "工作台管理" / "管理记录.json"
        value = json.loads(source.read_text())
        value["tasks"][0]["requirement_version_ids"] = ["missing-version"]
        source.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        originals = hashes(self.legacy.data_dir)
        with self.assertRaises(Exception):
            # Either preview validation or FK checks in the candidate must reject this batch.
            preview = preview_legacy(self.legacy.data_dir)
            import_legacy(self.data, self.legacy.data_dir, expected_digest=preview["digest"])
        self.assertEqual(self.service().portfolio()["projects"], [])
        self.assertEqual(hashes(self.legacy.data_dir), originals)
        self.assertEqual(list((self.data / "legacy-projects").glob("import-*")), [])

    def test_reopen_conflict_and_fixed_build_validation_history(self):
        self.migrate()
        service = self.service()
        state = service.state()
        pid = state["active_project"]["id"]
        historical_builds = copy.deepcopy([i["builds"] for i in state["iterations"]])
        historical_validations = copy.deepcopy(state["validations"])
        saved = service.action(
            pid,
            state["revision"],
            "create_requirement",
            {
                "name": "迁移后新需求",
                "version": "v2",
                "summary": "新增范围不改变旧构建和验证",
            },
        )
        with self.assertRaises(WorkbenchError) as stale:
            service.action(pid, state["revision"], "create_task", {"title": "过期页面", "owner": "本机用户"})
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual([i["builds"] for i in saved["iterations"]], historical_builds)
        self.assertEqual(saved["validations"], historical_validations)
        service.close()
        reopened = self.service().state(pid)
        self.assertEqual(state_fields(reopened), state_fields(saved))
        self.assertEqual(reopened["runtime"]["storage"], "SQLite")
        self.assertEqual(Path(reopened["saved_to"]), self.data / "workbench.sqlite3")

    def test_database_write_failure_rolls_back_revision_history_and_outputs(self):
        self.migrate()
        service = self.service()
        before = service.state()
        pid = before["active_project"]["id"]
        root = Path(before["active_project"]["root"])
        original_files = hashes(root)
        with sqlite3.connect(self.data / "workbench.sqlite3") as conn:
            conn.execute(
                "CREATE TRIGGER fail_save BEFORE UPDATE OF revision ON projects "
                "BEGIN SELECT RAISE(ABORT, 'injected write failure'); END"
            )
        with self.assertRaises(Exception):
            service.action(
                pid,
                before["revision"],
                "create_requirement",
                {
                    "name": "写入失败版本",
                    "version": "v1",
                    "summary": "事务中断，不能部分保存",
                },
            )
        self.assertEqual(state_fields(service.state(pid)), state_fields(before))
        self.assertEqual(hashes(root), original_files)
        self.assertEqual(service.repository.pending_operations(pid), [])

    def test_file_failure_is_durable_visible_and_retryable_after_reopen(self):
        self.migrate()
        service = self.service()
        before = service.state()
        pid = before["active_project"]["id"]
        root = Path(before["active_project"]["root"])
        with patch.object(
            service, "_write_operation", side_effect=OSError("injected filesystem interruption")
        ):
            saved = service.action(
                pid,
                before["revision"],
                "create_requirement",
                {
                    "name": "中断后恢复",
                    "version": "v1",
                    "summary": "数据库保存后文件尚未输出",
                },
            )
        self.assertEqual(saved["revision"], before["revision"] + 1)
        self.assertEqual(saved["save_status"], "pending_files")
        new_version = saved["requirements"][-1]["versions"][0]
        self.assertFalse((root / new_version["path"]).exists())
        service.close()
        resumed = self.service()
        self.assertEqual(resumed.state(pid)["save_status"], "pending_files")
        repaired = resumed.retry_exports(pid)
        self.assertEqual(repaired["save_status"], "saved")
        self.assertEqual(repaired["revision"], saved["revision"])
        self.assertIn("数据库保存后文件尚未输出", (root / new_version["path"]).read_text())
        self.assertEqual(resumed.repository.pending_operations(pid), [])

    def test_pending_operation_never_overwrites_conflicting_file(self):
        self.migrate()
        service = self.service()
        before = service.state()
        pid = before["active_project"]["id"]
        with patch.object(service, "_write_operation", side_effect=OSError("interrupted")):
            saved = service.action(
                pid,
                before["revision"],
                "create_requirement",
                {
                    "name": "原件冲突",
                    "version": "v1",
                    "summary": "不能覆盖人工文件",
                },
            )
        path = Path(saved["active_project"]["root"]) / saved["requirements"][-1]["versions"][0]["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("人工在中断期间放入的原件", encoding="utf-8")
        retried = service.retry_exports(pid)
        self.assertEqual(retried["save_status"], "pending_files")
        self.assertEqual(path.read_text(), "人工在中断期间放入的原件")

    def test_replaced_export_parent_symlink_cannot_write_outside_data_directory(self):
        self.migrate()
        service = self.service()
        before = service.state()
        outside = self.root / "outside-export-target"
        outside.mkdir()
        (self.data / "exports").rename(self.data / "original-exports")
        (self.data / "exports").symlink_to(outside, target_is_directory=True)
        saved = service.action(
            before["active_project"]["id"],
            before["revision"],
            "update_task",
            {
                "task_id": before["tasks"][0]["id"],
                "status": "进行中",
                "note": "导出目录变化后保留待重试",
            },
        )
        self.assertEqual(saved["save_status"], "pending_files")
        self.assertEqual(list(outside.iterdir()), [])

    def test_backup_restore_records_attachment_and_managed_sources(self):
        self.migrate()
        service = self.service()
        original = {p["id"]: state_fields(service.state(p["id"])) for p in service._registry()["projects"]}
        (self.data / "attachments" / "manifest.json").write_text('{"中文附件":"保留"}', encoding="utf-8")
        (self.data / "attachments" / "binary.bin").write_bytes(bytes(range(256)))
        service.close()
        result = create_backup(self.data)
        manifest = verify_backup(result["backup"])
        self.assertIn("attachments/manifest.json", manifest["files"])
        self.assertIn("attachments/binary.bin", manifest["files"])
        restored_data = self.root / "restored-data"
        restore_backup(result["backup"], restored_data)
        restored = self.service(restored_data)
        for project in restored._registry()["projects"]:
            self.assertEqual(state_fields(restored.state(project["id"])), original[project["id"]])
            self.assertTrue(Path(project["root"]).is_relative_to(restored_data))
            for relative in restored._source_paths(restored.state(project["id"])):
                self.assertTrue((Path(project["root"]) / relative).exists())
        self.assertEqual((restored_data / "attachments" / "binary.bin").read_bytes(), bytes(range(256)))
        self.assertEqual((restored_data / "attachments" / "manifest.json").read_text(), '{"中文附件":"保留"}')
        with self.assertRaises(WorkbenchError):
            restore_backup(result["backup"], self.data)

    def test_backup_excludes_external_project_originals(self):
        service = self.service()
        external = self.root / "external-delivery"
        (external / "02需求").mkdir(parents=True)
        (external / "02需求" / "业务原件.md").write_text("没有授权备份的外部正文", encoding="utf-8")
        preview = service.preview(str(external))
        self.assertFalse((external / "工作台管理").exists())
        state = service.connect(preview["preview_token"])
        external_hashes = hashes(external)
        service.close()
        backup = create_backup(self.data)
        self.assertFalse(any("业务原件" in p for p in backup["manifest"]["files"]))
        self.assertEqual(hashes(external), external_hashes)
        self.assertTrue(backup["manifest"]["excludes"])
        restored_data = self.root / "restored-external"
        restore_backup(backup["backup"], restored_data)
        self.assertEqual(self.service(restored_data).state()["active_project"]["root"], str(external))
        self.assertEqual(
            state["active_project"]["id"], self.service(restored_data).state()["active_project"]["id"]
        )

    def test_tampered_backup_is_rejected_without_creating_destination(self):
        self.migrate()
        result = create_backup(self.data)
        backup = Path(result["backup"])
        (backup / "workbench.sqlite3").write_bytes(b"corrupt content")
        destination = self.root / "not-created"
        with self.assertRaises(WorkbenchError):
            restore_backup(backup, destination)
        self.assertFalse(destination.exists())

    def test_restored_pending_file_operation_uses_restored_managed_root(self):
        self.migrate()
        service = self.service()
        before = service.state()
        pid = before["active_project"]["id"]
        with patch.object(service, "_write_operation", side_effect=OSError("interrupted before files")):
            saved = service.action(
                pid,
                before["revision"],
                "create_requirement",
                {
                    "name": "备份中的待输出",
                    "version": "v1",
                    "summary": "恢复到新目录后仍可完成",
                },
            )
        service.close()
        result = create_backup(self.data)
        destination = self.root / "pending-restored"
        restore_backup(result["backup"], destination)
        restored = self.service(destination)
        repaired = restored.retry_exports(pid)
        self.assertEqual(repaired["save_status"], "saved")
        path = repaired["requirements"][-1]["versions"][0]["path"]
        self.assertTrue((Path(repaired["active_project"]["root"]) / path).is_file())
        self.assertEqual(repaired["revision"], saved["revision"])

    def test_restore_refuses_destination_inside_its_source_backup(self):
        self.migrate()
        result = create_backup(self.data)
        backup = Path(result["backup"])
        original = hashes(backup)
        with self.assertRaises(WorkbenchError):
            restore_backup(backup, backup / "nested-restore")
        self.assertEqual(hashes(backup), original)
        verify_backup(backup)

    def test_restoration_through_parent_alias_registers_canonical_managed_roots(self):
        self.migrate()
        result = create_backup(self.data)
        actual = self.root / "canonical-parent"
        actual.mkdir()
        alias = self.root / "parent-alias"
        alias.symlink_to(actual, target_is_directory=True)
        destination = alias / "restored"
        restore_backup(result["backup"], destination)
        restored = self.service(destination)
        self.assertTrue(all(p["available"] for p in restored.portfolio()["projects"]))
        self.assertTrue(
            all(Path(p["root"]) == Path(p["root"]).resolve() for p in restored._registry()["projects"])
        )

    def test_sqlite_foreign_keys_reject_cross_project_references(self):
        self.migrate()
        database = self.data / "workbench.sqlite3"
        with sqlite3.connect(database) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            pid, task = conn.execute("SELECT project_id, id FROM tasks LIMIT 1").fetchone()
            foreign_version = conn.execute(
                "SELECT id FROM requirement_versions WHERE project_id<>? "
                "AND id NOT IN (SELECT id FROM requirement_versions WHERE project_id=?) LIMIT 1",
                (pid, pid),
            ).fetchone()
            self.assertIsNotNone(foreign_version)
            before = conn.execute("SELECT COUNT(*) FROM tasks_requirements").fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO tasks_requirements(project_id,owner_id,version_id,position) VALUES(?,?,?,?)",
                    (pid, task, foreign_version[0], 999),
                )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks_requirements").fetchone()[0], before)

    def test_future_schema_is_refused_without_reinitialization(self):
        service = self.service()
        service.close()
        database = self.data / "workbench.sqlite3"
        with sqlite3.connect(database) as conn:
            conn.execute("UPDATE alembic_version SET version_num='future-structure-999'")
        before = database.read_bytes()
        with self.assertRaises(Exception):
            self.service()
        self.assertEqual(database.read_bytes(), before)
        with sqlite3.connect(database) as conn:
            self.assertEqual(
                conn.execute("SELECT version_num FROM alembic_version").fetchone()[0], "future-structure-999"
            )

    def test_preview_and_relocation_preserve_original_materials(self):
        service = self.service()
        external = self.root / "delivery-directory"
        (external / "02需求" / "版本").mkdir(parents=True)
        (external / "02需求" / "版本" / "需求.md").write_text("确定的原件", encoding="utf-8")
        originals = hashes(external)
        preview = service.preview(str(external))
        self.assertEqual(hashes(external), originals)
        self.assertEqual(service.portfolio()["projects"], [])
        state = service.connect(preview["preview_token"])
        pid = state["active_project"]["id"]
        self.assertEqual(hashes(external), originals)
        with self.assertRaises(WorkbenchError):
            service.file(pid, "../outside.md")
        moved = external.with_name("moved-delivery-directory")
        external.rename(moved)
        self.assertFalse(service.portfolio()["projects"][0]["available"])
        new_preview = service.preview(str(moved))
        rebound = service.rebind(pid, new_preview["preview_token"])
        self.assertEqual(rebound["active_project"]["id"], pid)
        self.assertEqual(rebound["active_project"]["root"], str(moved))
        self.assertEqual(hashes(moved), originals)


if __name__ == "__main__":
    unittest.main()
