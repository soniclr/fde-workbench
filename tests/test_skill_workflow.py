"""Forward acceptance of the repository Skill from a relocated source checkout."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.api import create_app


SOURCE = Path(__file__).resolve().parents[1]
SKILL = Path(".agents/skills/fde-project-init")
FOLDERS = ("00合同", "01发票", "02需求", "03接口文档", "04开发情况", "05问题处理", "06部署实施", "07最终交付")
DOCUMENTS = ("README.md", "README.html", "AGENTS.md", "AGENTS.html", "FDE项目规范.md", "FDE项目规范.html",
             "02需求/业务问题与范围.md", "02需求/业务问题与范围.html",
             "04开发情况/技术策略与系统设计.md", "04开发情况/技术策略与系统设计.html")


def contents(root):
    """Notice empty directories as well as writes, without following symlinks."""
    result = {}
    for entry in root.rglob("*"):
        relative = entry.relative_to(root).as_posix()
        if entry.is_symlink():
            result[relative] = ("link", os.readlink(entry))
        elif entry.is_dir():
            result[relative] = ("directory",)
        elif entry.is_file():
            result[relative] = ("file", hashlib.sha256(entry.read_bytes()).hexdigest())
    return result


class SkillWorkflowAcceptance(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fde-skill-fork-")
        self.root = Path(self.temporary.name).resolve()
        self.fork = self.root / "relocated source 中文"
        self.fork.mkdir()
        # Copy the executable source boundary, with no dependency environment,
        # Git history, running data, or user configuration from this checkout.
        for folder in ("backend", "migrations", ".agents"):
            shutil.copytree(SOURCE / folder, self.fork / folder, ignore=shutil.ignore_patterns("__pycache__"))
        for filename in ("VERSION", "alembic.ini"):
            shutil.copy2(SOURCE / filename, self.fork / filename)
        self.parent = self.root / "explicit delivery parent"
        self.parent.mkdir()
        self.data = self.root / "independent user data"
        self.script = self.fork / SKILL / "scripts/init_project.py"
        self.manifest = self.fork / SKILL / "assets/project-template.json"

    def tearDown(self):
        self.temporary.cleanup()

    def run_skill(self, *args, success=True):
        environment = os.environ.copy()
        environment["FDE_WORKBENCH_DATA_DIR"] = str(self.root / "unselected default data")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        # Deliberately run outside the repository; the Skill must resolve its
        # own checkout rather than importing a hardcoded developer path.
        completed = subprocess.run(
            [sys.executable, "-B", str(self.script), *map(str, args)],
            cwd=self.root,
            env=environment,
            text=True,
            capture_output=True,
            timeout=20,
        )
        if success:
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        else:
            self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        try:
            report = json.loads(completed.stdout)
        except json.JSONDecodeError:
            self.fail("Skill did not return a JSON report: " + completed.stdout + completed.stderr)
        return report

    def preview(self, name="可交接项目"):
        return self.run_skill(
            "preview", "--parent-path", self.parent, "--name", name, "--data-dir", self.data
        )

    def apply(self, plan, name="可交接项目", success=True):
        return self.run_skill(
            "apply", "--parent-path", self.parent, "--name", name,
            "--data-dir", self.data, "--digest", plan["digest"], success=success,
        )

    def test_relocated_skill_preview_is_read_only_even_with_a_missing_data_directory(self):
        before = contents(self.root)
        plan = self.preview()
        self.assertEqual(contents(self.root), before)
        self.assertFalse(self.data.exists())
        self.assertEqual(Path(plan["root"]), self.parent / "可交接项目")
        self.assertEqual(plan["folders"], list(FOLDERS))
        self.assertEqual(set(plan["documents"]), set(DOCUMENTS))
        self.assertEqual(plan["template"]["id"], "fde-delivery-project")
        self.assertEqual(len(plan["digest"]), 64)
        self.assertEqual(len(plan["template"]["digest"]), 64)

    def test_cli_and_api_create_the_same_readable_rules_without_business_seed_records(self):
        plan = self.preview()
        self.apply(plan)
        cli_project = self.parent / "可交接项目"
        self.assertTrue(all((cli_project / folder).is_dir() for folder in FOLDERS))
        self.assertTrue(all((cli_project / document).is_file() for document in DOCUMENTS))
        self.assertFalse((cli_project / "工作台管理" / "管理记录.json").exists())

        api_parent = self.root / "page-selected delivery parent"
        api_parent.mkdir()
        app = create_app(self.root / "page user data", mode="personal", port=8123)
        try:
            with TestClient(app, base_url="http://127.0.0.1:8123") as client:
                headers = {"X-Workbench-Token": app.state.store.token}
                response = client.post(
                    "/api/projects/create-preview",
                    json={"parent_path": str(api_parent), "name": "可交接项目"}, headers=headers,
                )
                self.assertEqual(response.status_code, 200, response.text)
                page_plan = response.json()
                self.assertEqual(page_plan["template"], plan["template"])
                self.assertEqual(page_plan["folders"], plan["folders"])
                self.assertEqual(page_plan["documents"], plan["documents"])
                response = client.post(
                    "/api/projects/create", json={"preview_token": page_plan["preview_token"]}, headers=headers,
                )
                self.assertEqual(response.status_code, 200, response.text)
                state = response.json()
                self.assertEqual(state["save_status"], "saved")
                for key in ("tasks", "requirements", "iterations", "validations", "decisions", "deployments", "deliveries"):
                    self.assertEqual(state[key], [], key)
        finally:
            app.state.store.close()
        for document in DOCUMENTS:
            self.assertEqual(
                (cli_project / document).read_bytes(),
                (api_parent / "可交接项目" / document).read_bytes(), document,
            )
        with sqlite3.connect(self.data / "workbench.sqlite3") as database:
            self.assertEqual(database.execute("SELECT count(*) FROM projects").fetchone()[0], 1)
            self.assertEqual(database.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(database.execute("PRAGMA foreign_key_check").fetchall(), [])
        before = contents(self.root)
        self.run_skill("check", "--project-path", cli_project)
        self.assertEqual(contents(self.root), before)

    def test_stale_template_or_changed_project_name_cannot_apply_the_old_plan(self):
        plan = self.preview()
        before = contents(self.root)
        self.apply(plan, name="换过名称的项目", success=False)
        self.assertEqual(contents(self.root), before)
        self.assertFalse(self.data.exists())
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        manifest["version"] = "1.0.1"
        fork_rule = "这个fork新增的交接依据必须保留来源版本。"
        manifest["workflow_rules"].append(fork_rule)
        self.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        before = contents(self.root)
        self.apply(plan, success=False)
        self.assertEqual(contents(self.root), before)
        self.assertFalse(self.data.exists())
        fresh = self.preview()
        self.assertNotEqual(fresh["digest"], plan["digest"])
        self.apply(fresh)
        self.assertTrue((self.parent / "可交接项目" / "AGENTS.md").is_file())
        for document in ("AGENTS.md", "FDE项目规范.md"):
            self.assertIn(fork_rule, (self.parent / "可交接项目" / document).read_text(encoding="utf-8"))

    def test_existing_directory_is_never_adopted_or_modified_by_apply(self):
        plan = self.preview()
        target = self.parent / "可交接项目"
        target.mkdir()
        (target / "README.md").write_text("已有项目原件，不允许覆盖", encoding="utf-8")
        before = contents(self.root)
        self.apply(plan, success=False)
        self.assertEqual(contents(self.root), before)
        self.assertFalse(self.data.exists())

    def test_explicit_fill_is_read_only_until_apply_and_does_not_open_database(self):
        target = self.parent / "原有目录"
        target.mkdir()
        source = target / "README.md"
        source.write_text("# 人工项目说明\n\n现行正文，不替换。", encoding="utf-8")
        before = contents(self.root)
        preview = self.run_skill("fill-preview", "--project-path", target, "--data-dir", self.data)
        self.assertEqual(contents(self.root), before)
        self.assertTrue(preview["can_apply"])
        result = self.run_skill("fill-apply", "--project-path", target, "--data-dir", self.data,
                                "--digest", preview["digest"])
        self.assertEqual(result["status"], "initialized")
        self.assertIn("README.md", result["kept"])
        self.assertEqual(source.read_text(), "# 人工项目说明\n\n现行正文，不替换。")
        self.assertIn("现行正文，不替换。", (target / "README.html").read_text())
        self.assertFalse(self.data.exists())
        self.assertFalse((target / ".fde-project-created.json").exists())
        self.assertTrue(all((target / document).is_file() for document in DOCUMENTS))
        self.assertTrue(all((target / folder).is_dir() for folder in FOLDERS))
        complete = contents(self.root)
        second = self.run_skill("fill-preview", "--project-path", target, "--data-dir", self.data)
        result = self.run_skill("fill-apply", "--project-path", target, "--data-dir", self.data,
                                "--digest", second["digest"])
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(contents(self.root), complete)

    def test_fill_rejects_stale_digest_without_writing(self):
        target = self.parent / "尚未存在"
        preview = self.run_skill("fill-preview", "--project-path", target, "--data-dir", self.data)
        target.mkdir()
        before = contents(self.root)
        result = self.run_skill("fill-apply", "--project-path", target, "--data-dir", self.data,
                                "--digest", preview["digest"], success=False)
        self.assertIn("error", result)
        self.assertEqual(contents(self.root), before)
        self.assertFalse(self.data.exists())

    def test_project_name_with_template_syntax_remains_literal_in_its_documents(self):
        name = "模拟{{template_id}}"
        self.apply(self.preview(name), name=name)
        target = self.parent / name
        self.assertTrue(target.is_dir())
        self.assertEqual((target / "README.md").read_text(encoding="utf-8").splitlines()[0], "# " + name)
        for document in DOCUMENTS:
            self.assertIn(name, (target / document).read_text(encoding="utf-8"), document)

    def test_check_reports_missing_modified_and_legacy_projects_without_repair(self):
        plan = self.preview()
        self.apply(plan)
        target = self.parent / "可交接项目"
        (target / "README.md").write_text("用户已经修改的说明", encoding="utf-8")
        (target / "FDE项目规范.html").unlink()
        before = contents(self.root)
        report = self.run_skill("check", "--project-path", target, success=False)
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "incomplete")
        self.assertIn("README.md", report["modified_documents"])
        self.assertIn("FDE项目规范.html", " ".join(report["issues"]))
        self.assertEqual(contents(self.root), before)
        legacy = self.parent / "只有已有材料的项目"
        legacy.mkdir()
        (legacy / "02需求").mkdir()
        (legacy / "02需求" / "原件.md").write_text("真实材料保持原样", encoding="utf-8")
        before = contents(self.root)
        report = self.run_skill("check", "--project-path", legacy, success=False)
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "not_initialized")
        self.assertEqual(contents(self.root), before)
        self.assertFalse((legacy / ".fde-project-created.json").exists())

    def test_check_distinguishes_editable_documents_from_invalid_structure(self):
        self.apply(self.preview())
        target = self.parent / "可交接项目"
        (target / "AGENTS.md").write_text("项目新增的人工约定，需要保留", encoding="utf-8")
        before = contents(self.root)
        report = self.run_skill("check", "--project-path", target)
        self.assertTrue(report["ok"])
        self.assertEqual(report["modified_documents"], ["AGENTS.md"])
        self.assertEqual(contents(self.root), before)
        outside = self.root / "unselected external file.md"
        outside.write_text("链接外原件，不允许初始化或修复它", encoding="utf-8")
        (target / "AGENTS.md").unlink()
        (target / "AGENTS.md").symlink_to(outside)
        before = contents(self.root)
        report = self.run_skill("check", "--project-path", target, success=False)
        self.assertFalse(report["ok"])
        self.assertIn("AGENTS.md", " ".join(report["issues"]))
        self.assertEqual(contents(self.root), before)


if __name__ == "__main__":
    unittest.main()
