"""Project removal is reversible metadata, never a deletion of files or history."""

import copy
import hashlib
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from sqlalchemy import insert, select

from backend import models
from backend.database import make_engine, migrate, schema_status, upgrade_database
from backend.domain import WorkbenchError
from backend.repository import Repository
from test_repository import fixture


class ProjectLifecycleRepositoryChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="fde-project-lifecycle-")
        self.base = Path(self.temporary.name).resolve()
        self.path = self.base / "workbench.sqlite3"
        self.repository = Repository(self.path)
        self.addCleanup(self.temporary.cleanup)
        self.addCleanup(self.repository.close)
        self.projects = []
        for project_id in ("alpha", "beta"):
            project, state = fixture(project_id)
            root = self.base / project_id
            project["root"] = str(root)
            for relative in ("02需求/说明.md", "04开发情况/说明.md", "04开发情况/构建.md"):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("原始资料：" + project_id + "：" + relative, encoding="utf-8")
            state["tasks"] = [
                {
                    "id": "task-" + project_id,
                    "title": "独立行动 " + project_id,
                    "owner": "本机用户",
                    "status": "进行中",
                    "requirement_version_ids": ["version-" + project_id],
                    "iteration_id": "iteration-" + project_id,
                    "progress": [],
                }
            ]
            self.projects.append((project, state))
        self.repository.import_projects(self.projects, active_project_id="alpha")

    def hashes(self):
        return {
            p.relative_to(self.base).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for project, _ in self.projects
            for p in Path(project["root"]).rglob("*")
            if p.is_file()
        }

    def assert_business_state_unchanged(self, expected, actual):
        self.assertEqual(
            {k: v for k, v in expected.items() if k not in ("revision", "activity")},
            {k: v for k, v in actual.items() if k not in ("revision", "activity")},
        )

    def test_archive_restore_keep_files_identifiers_and_fixed_relationships(self):
        before = copy.deepcopy(self.projects[0][1])
        files = self.hashes()
        result = self.repository.archive_project("alpha", 0)
        self.assertEqual(result["revision"], 1)
        self.assertTrue(result["archived"])
        self.assertTrue(result["archived_at"])
        active = self.repository.registry()
        self.assertEqual([p["id"] for p in active["projects"]], ["beta"])
        self.assertEqual(active["active_project_id"], "beta")
        self.assertEqual(len(self.repository.registry(include_archived=True)["projects"]), 2)
        removed = self.repository.archived_projects()
        self.assertEqual([(p["id"], p["revision"]) for p in removed], [("alpha", 1)])
        self.assertEqual(removed[0]["root"], self.projects[0][0]["root"])
        archived = self.repository.load("alpha")
        self.assert_business_state_unchanged(before, archived)
        self.assertEqual(archived["activity"][-1]["type"], "archive_project")
        self.assertEqual(self.hashes(), files)

        restored = self.repository.restore_project("alpha", 1)
        self.assertEqual(restored["revision"], 2)
        self.assertFalse(restored["archived"])
        self.assertEqual(self.repository.registry()["active_project_id"], "alpha")
        self.assertEqual(self.repository.archived_projects(), [])
        self.assert_business_state_unchanged(before, self.repository.load("alpha"))
        self.assertEqual(self.hashes(), files)
        self.assertEqual(self.repository.pending_operations(), [])
        with self.repository.engine.connect() as connection:
            audits = list(
                connection.execute(
                    select(models.audit)
                    .where(models.audit.c.project_id == "alpha")
                    .order_by(models.audit.c.revision)
                ).mappings()
            )
        self.assertEqual([a["revision"] for a in audits], [1, 2])
        self.assertTrue(all(a["actor"] == "local-user" for a in audits))
        self.assertFalse(audits[0]["before"]["archived"])
        self.assertTrue(audits[0]["after"]["archived"])
        self.assertFalse(audits[1]["after"]["archived"])
        with sqlite3.connect(self.path) as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_removing_all_projects_and_restoring_survives_repository_reopen(self):
        self.repository.archive_project("alpha", 0)
        self.repository.archive_project("beta", 0)
        self.assertEqual(self.repository.registry()["projects"], [])
        self.assertIsNone(self.repository.registry()["active_project_id"])
        self.repository.close()
        self.repository = Repository(self.path)
        self.addCleanup(self.repository.close)
        self.assertEqual(len(self.repository.archived_projects()), 2)
        self.assertEqual(self.repository.load("alpha")["revision"], 1)
        self.repository.restore_project("beta", 1)
        self.assertEqual([p["id"] for p in self.repository.registry()["projects"]], ["beta"])
        self.assertEqual(self.repository.registry()["active_project_id"], "beta")
        self.assertEqual([p["id"] for p in self.repository.archived_projects()], ["alpha"])
        self.assertEqual(len(self.repository.load("beta")["tasks"]), 1)

    def test_stale_lifecycle_requests_and_archived_mutations_are_refused(self):
        with self.assertRaises(WorkbenchError) as stale:
            self.repository.archive_project("alpha", 1)
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(self.repository.load("alpha"), self.projects[0][1])
        self.repository.archive_project("alpha", 0)
        archived = self.repository.load("alpha")
        changed = copy.deepcopy(archived)
        changed["revision"] += 1
        attempts = (
            lambda: self.repository.archive_project("alpha", 1),
            lambda: self.repository.restore_project("alpha", 0),
            lambda: self.repository.select("alpha"),
            lambda: self.repository.rebind("alpha", str(self.base / "moved")),
            lambda: self.repository.save("alpha", 1, changed),
        )
        for attempt in attempts:
            with self.assertRaises(WorkbenchError):
                attempt()
            self.assertEqual(self.repository.load("alpha"), archived)
        self.repository.restore_project("alpha", 1)
        with self.assertRaises(WorkbenchError):
            self.repository.save("alpha", 1, changed)
        with self.assertRaises(WorkbenchError) as missing:
            self.repository.archive_project("missing", 0)
        self.assertEqual(missing.exception.status, 404)
        self.assertEqual(self.repository.load("alpha")["revision"], 2)

    def test_pending_file_operation_blocks_archive_until_finished(self):
        state = copy.deepcopy(self.projects[0][1])
        state["revision"] = 1
        self.repository.save("alpha", 0, state, {"id": "pending-files"})
        with self.assertRaises(WorkbenchError):
            self.repository.archive_project("alpha", 1)
        self.assertEqual(self.repository.load("alpha"), state)
        self.assertEqual([p["id"] for p in self.repository.registry()["projects"]], ["alpha", "beta"])
        self.repository.finish_operation("pending-files")
        self.repository.archive_project("alpha", 1)
        self.assertEqual(self.repository.load("alpha")["revision"], 2)
        self.assertEqual([p["id"] for p in self.repository.registry()["projects"]], ["beta"])

    def test_lifecycle_audit_failure_rolls_back_flags_history_and_selection(self):
        before = self.repository.load("alpha")
        with self.repository.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER reject_lifecycle_audit BEFORE INSERT ON audit "
                "BEGIN SELECT RAISE(ABORT, 'injected audit failure'); END"
            )
        with self.assertRaises(WorkbenchError):
            self.repository.archive_project("alpha", 0)
        self.assertEqual(self.repository.load("alpha"), before)
        self.assertEqual(self.repository.registry()["active_project_id"], "alpha")
        self.assertEqual(self.repository.archived_projects(), [])
        with self.repository.engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER reject_lifecycle_audit")
        self.repository.archive_project("alpha", 0)
        archived = self.repository.load("alpha")
        with self.repository.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER reject_lifecycle_audit BEFORE INSERT ON audit "
                "BEGIN SELECT RAISE(ABORT, 'injected audit failure'); END"
            )
        with self.assertRaises(WorkbenchError):
            self.repository.restore_project("alpha", 1)
        self.assertEqual(self.repository.load("alpha"), archived)
        self.assertEqual(self.repository.registry()["active_project_id"], "beta")
        self.assertEqual([p["id"] for p in self.repository.archived_projects()], ["alpha"])

    def test_import_and_file_outbox_are_one_transaction(self):
        project, state = fixture("created")
        operation = {
            "id": "directory-creation",
            "project_id": "created",
            "kind": "create_project",
            "root": project["root"],
            "revision": 0,
        }
        with self.assertRaises(WorkbenchError):
            self.repository.import_projects(
                [(project, state)],
                operations=[
                    operation,
                    {"id": "wrong-project", "project_id": "not-in-this-import", "revision": 0},
                ],
            )
        self.assertEqual(len(self.repository.registry()["projects"]), 2)
        self.assertEqual(self.repository.pending_operations(), [])
        self.repository.import_projects([(project, state)], operations=[operation])
        self.assertEqual(self.repository.load("created"), state)
        pending = self.repository.pending_operations("created")
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["kind"], "create_project")
        self.assertEqual(pending[0]["revision"], 0)
        self.assertEqual(pending[0]["root"], project["root"])


class ProjectLifecycleUpgradeChecks(unittest.TestCase):
    def test_populated_0002_upgrade_retains_original_business_and_outbox(self):
        with TemporaryDirectory(prefix="fde-lifecycle-upgrade-") as temp:
            path = Path(temp) / "old.sqlite3"
            engine = make_engine(path)
            migrate(engine, "0002")
            legacy = Repository.__new__(Repository)
            legacy.db_path, legacy.engine = path, engine
            project, state = fixture("old")
            operation = {"id": "old-files", "project_id": "old", "revision": 0, "docs": []}
            legacy.import_projects([(project, state)], import_id="old-import", operations=[operation])
            with engine.begin() as connection:
                connection.execute(
                    insert(models.audit).values(
                        id="old-audit",
                        project_id="old",
                        revision=0,
                        actor="local-user",
                        created_at="2026-10-30",
                        evidence="旧库记录",
                        before={},
                        after=state,
                    )
                )
            legacy.close()
            before = path.read_bytes()
            with self.assertRaises(WorkbenchError):
                Repository(path)
            self.assertEqual(path.read_bytes(), before)
            result = upgrade_database(path)
            self.assertEqual(schema_status(path)["revision"], "0003")
            self.assertEqual(schema_status(result["backup"])["revision"], "0002")
            repository = Repository(path)
            try:
                self.assertEqual(repository.load("old"), state)
                self.assertTrue(repository.has_import("old-import"))
                self.assertEqual(repository.archived_projects(), [])
                self.assertNotIn("archived", repository.registry()["projects"][0])
                self.assertEqual(repository.pending_operations()[0]["id"], "old-files")
                repository.finish_operation("old-files")
                repository.archive_project("old", 0)
                with repository.engine.connect() as connection:
                    audit = (
                        connection.execute(select(models.audit).where(models.audit.c.id == "old-audit"))
                        .mappings()
                        .one()
                    )
                    self.assertEqual(audit["after"], state)
                self.assertEqual(repository.load("old")["iterations"], state["iterations"])
            finally:
                repository.close()
