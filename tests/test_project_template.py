"""Template-driven initialization invariants, especially frozen retries and old intents."""

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.domain import KNOWN_FOLDERS, WorkbenchError
from backend.project_template import (
    DOCUMENTS, LEGACY_DOCUMENTS, TEMPLATE_PATH, check_project, load_template, render_documents,
)
from backend.service import WorkbenchService


class ProjectTemplateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fde-template-")
        self.root = Path(self.temporary.name).resolve()
        self.parent = self.root / "projects"
        self.parent.mkdir()
        self.service = WorkbenchService(self.root / "data")
        self.template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))

    def tearDown(self):
        self.service.close()
        self.temporary.cleanup()

    def replacement(self, value):
        path = self.root / "template.json"
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return patch("backend.project_template.TEMPLATE_PATH", path)

    def test_snapshot_contains_paired_documents_and_leaves_business_records_empty(self):
        preview = self.service.preview_create_project(str(self.parent), "<模拟项目>")
        self.assertEqual(preview["documents"], list(DOCUMENTS))
        self.assertEqual(preview["folders"], list(KNOWN_FOLDERS))
        self.assertFalse(Path(preview["root"]).exists())
        state = self.service.create_project(preview["preview_token"])
        root = Path(preview["root"])
        owner = json.loads((root / ".fde-project-created.json").read_text())
        self.assertEqual(owner["template"], preview["template"])
        self.assertEqual(set(owner["scaffold"]["files"]), set(DOCUMENTS))
        for name, expected in owner["scaffold"]["files"].items():
            self.assertEqual(hashlib.sha256((root / name).read_bytes()).hexdigest(), expected)
        self.assertNotIn("<模拟项目>", (root / "README.html").read_text())
        self.assertIn("&lt;模拟项目&gt;", (root / "README.html").read_text())
        for key in ("tasks", "requirements", "iterations", "builds", "validations", "decisions", "deployments", "deliveries"):
            self.assertFalse(state.get(key), key)
        self.assertTrue(check_project(str(root))["ok"])

    def test_changed_template_between_preview_and_confirm_leaves_no_project(self):
        preview = self.service.preview_create_project(str(self.parent), "stale")
        changed = copy.deepcopy(self.template)
        changed["version"] = "1.0.1"
        with self.replacement(changed):
            with self.assertRaisesRegex(WorkbenchError, "模板已变化"):
                self.service.create_project(preview["preview_token"])
        self.assertFalse(Path(preview["root"]).exists())
        self.assertFalse(self.service.portfolio()["projects"])

    def test_durable_retry_uses_original_documents_after_template_removed(self):
        preview = self.service.preview_create_project(str(self.parent), "frozen")
        with patch.object(self.service, "_prepare_created_root", side_effect=OSError("interrupted")):
            pending = self.service.create_project(preview["preview_token"])
        project_id = pending["active_project"]["id"]
        operation = self.service.repository.pending_operations(project_id)[0]
        self.service.close()
        self.service = WorkbenchService(self.root / "data")
        with patch("backend.project_template.TEMPLATE_PATH", self.root / "absent.json"):
            repaired = self.service.retry_exports(project_id)
            self.assertEqual(repaired["save_status"], "saved")
            self.assertEqual(self.service.state(project_id)["active_project"]["id"], project_id)
            self.assertTrue(check_project(preview["root"])["ok"])
            with self.assertRaises(WorkbenchError):
                self.service.preview_create_project(str(self.parent), "cannot-initialize")
        for relative, content in operation["docs"]:
            self.assertEqual((Path(preview["root"]) / relative).read_text(), content)

    def test_legacy_pending_creation_still_retries_without_template_asset(self):
        parent = self.parent
        root = parent / "legacy-pending"
        project = {"id": "project-old-pending", "name": root.name, "root": str(root), "demo": False}
        state = self.service.empty_state(root.name)
        operation = {"id": "operation-old-pending", "project_id": project["id"], "kind": "create_project",
                     "revision": 0, "root": str(root), "parent": str(parent),
                     "parent_identity": self.service._parent_identity(parent),
                     "directories": list(KNOWN_FOLDERS), "docs": [["README.md", "old snapshot\n"]]}
        self.service.repository.import_projects([(project, state)], project["id"], operations=[operation])
        with patch("backend.project_template.TEMPLATE_PATH", self.root / "missing.json"):
            repaired = self.service.retry_exports(project["id"])
        self.assertEqual(repaired["save_status"], "saved")
        self.assertEqual((root / "README.md").read_text(), "old snapshot\n")
        self.assertFalse((root / "AGENTS.md").exists())
        marker = json.loads((root / ".fde-project-created.json").read_text())
        self.assertNotIn("template", marker)

    def test_invalid_manifest_paths_types_and_symlinks_are_rejected_before_write(self):
        cases = []
        for path in ("/outside.md", "../outside.md", "README.py", "readme.md"):
            value = copy.deepcopy(self.template)
            value["documents"][0]["path"] = path
            cases.append(value)
        for path in ("../outside", "/outside"):
            value = copy.deepcopy(self.template)
            value["directories"][0]["path"] = path
            cases.append(value)
        value = copy.deepcopy(self.template)
        value["stages"][0]["name"] = {}
        cases.append(value)
        for value in cases:
            with self.subTest(value=value), self.replacement(value):
                with self.assertRaises(WorkbenchError):
                    self.service.preview_create_project(str(self.parent), "invalid")
        regular = self.root / "regular.json"
        regular.write_text(json.dumps(self.template))
        symlink = self.root / "link.json"
        symlink.symlink_to(regular)
        with patch("backend.project_template.TEMPLATE_PATH", symlink):
            with self.assertRaisesRegex(WorkbenchError, "符号链接"):
                load_template()
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_template_can_be_rendered_without_optional_markdown_package(self):
        import sys

        with patch.dict(sys.modules, {"markdown": None}):
            template, metadata = load_template()
            docs = render_documents(template, metadata, "independent")
        self.assertEqual([name for name, _ in docs], list(DOCUMENTS))
        self.assertTrue(all(body for _, body in docs))

    def test_old_six_document_snapshot_remains_valid_without_automatic_fill(self):
        preview = self.service.preview_create_project(str(self.parent), "legacy-snapshot")
        self.service.create_project(preview["preview_token"])
        root = Path(preview["root"])
        marker = root / ".fde-project-created.json"
        owner = json.loads(marker.read_text())
        owner["template"]["version"] = "1.0.0"
        owner["scaffold"]["files"] = {key: value for key, value in owner["scaffold"]["files"].items()
                                      if key in LEGACY_DOCUMENTS}
        for relative in set(DOCUMENTS) - set(LEGACY_DOCUMENTS):
            (root / relative).unlink()
        marker.write_text(json.dumps(owner))
        report = check_project(str(root))
        self.assertTrue(report["ok"])
        self.assertEqual(report["status"], "initialized")
        self.assertFalse((root / "02需求/业务问题与范围.md").exists())

    def test_project_name_tokens_are_literal_and_not_interpreted_again(self):
        name = "模拟{{template_id}}与{{template_version}}"
        preview = self.service.preview_create_project(str(self.parent), name)
        saved = self.service.create_project(preview["preview_token"])
        self.assertEqual(saved["active_project"]["name"], name)
        root = Path(preview["root"])
        for relative in DOCUMENTS:
            self.assertIn(name, (root / relative).read_text(encoding="utf-8"))
        self.assertTrue(check_project(str(root))["ok"])


if __name__ == "__main__":
    unittest.main()
