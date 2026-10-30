"""Schema evolution and low-level relational integrity acceptance checks."""

from pathlib import Path
from tempfile import TemporaryDirectory
import copy
import hashlib
import sqlite3
import unittest
from unittest.mock import patch

from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError
from backend import models
from backend.database import make_engine, migrate, schema_status, upgrade_database
from backend.domain import DomainRules, WorkbenchError
from backend.repository import Repository


def fixture(project_id):
    state = DomainRules.empty_state("项目 " + project_id)
    state["requirements"] = [
        {
            "id": "requirement-" + project_id,
            "name": "原中文需求",
            "versions": [
                {
                    "id": "version-" + project_id,
                    "name": "v1",
                    "status": None,
                    "path": "02需求/说明.md",
                    "unknown": {"nested": [None, "中文"]},
                }
            ],
        }
    ]
    state["iterations"] = [
        {
            "id": "iteration-" + project_id,
            "name": "迭代",
            "scopeVersion": "范围v1",
            "path": "04开发情况/说明.md",
            "requirementVersions": ["version-" + project_id],
            "builds": [
                {
                    "id": "build-" + project_id,
                    "name": "构建v1",
                    "path": "04开发情况/构建.md",
                    "requirementVersions": ["version-" + project_id],
                    "iterationScopeVersion": "范围v1",
                }
            ],
        }
    ]
    state["validations"] = [
        {
            "id": "validation-" + project_id,
            "name": "验证",
            "build": "build-" + project_id,
            "requirementVersions": ["version-" + project_id],
            "actual_run": False,
        }
    ]
    project = {
        "id": project_id,
        "name": state["project_name"],
        "root": "/tmp/project-" + project_id,
        "demo": True,
    }
    return project, state


class RepositoryChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="fde-repository-")
        self.path = Path(self.temporary.name) / "workbench.sqlite3"

    def tearDown(self):
        self.temporary.cleanup()

    def test_explicit_upgrade_preserves_old_records_and_backup(self):
        engine = make_engine(self.path)
        migrate(engine, "0001")
        # The old schema has the same business tables, without audit/outbox.
        old = Repository.__new__(Repository)
        old.db_path, old.engine = self.path, engine
        project, state = fixture("a")
        old.import_projects([(project, state)], import_id="legacy-import")
        old.close()
        self.assertTrue(schema_status(self.path)["upgrade_available"])
        with self.assertRaises(WorkbenchError):
            Repository(self.path)
        result = upgrade_database(self.path)
        self.assertTrue(result["upgraded"])
        self.assertEqual(schema_status(result["backup"])["revision"], "0001")
        repository = Repository(self.path)
        self.addCleanup(repository.close)
        self.assertEqual(repository.load(project["id"]), state)
        self.assertTrue(repository.has_import("legacy-import"))
        newer = copy.deepcopy(state)
        newer["revision"] += 1
        repository.save(project["id"], 0, newer, operation={"id": "upgrade-action", "docs": []})
        self.assertEqual(repository.pending_operations()[0]["id"], "upgrade-action")
        with repository.engine.connect() as connection:
            row = connection.execute(models.audit.select()).mappings().one()
            self.assertEqual(row["actor"], "local-user")
            self.assertEqual(row["before"], state)
            self.assertEqual(row["after"], newer)

    def test_upgrade_failure_only_changes_candidate(self):
        engine = make_engine(self.path)
        migrate(engine, "0001")
        engine.dispose()
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()

        def fail(candidate_engine):
            with candidate_engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE partial_upgrade (value TEXT)")
            raise RuntimeError("injected migration failure")

        with patch("backend.database.migrate", side_effect=fail):
            with self.assertRaises(RuntimeError):
                upgrade_database(self.path)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)
        self.assertEqual(schema_status(self.path)["revision"], "0001")
        backups = list((self.path.parent / "backups").glob("*.sqlite3"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(schema_status(backups[0])["revision"], "0001")
        self.assertFalse(list(self.path.parent.glob(".upgrade-*")))

    def test_fresh_failed_migration_cleans_only_its_new_file(self):
        with patch("backend.database.migrate", side_effect=RuntimeError("injected init failure")):
            with self.assertRaises(RuntimeError):
                Repository(self.path)
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"not a database")
        before = self.path.read_bytes()
        with self.assertRaises(WorkbenchError):
            Repository(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_cross_project_foreign_keys_reject_raw_sql(self):
        repository = Repository(self.path)
        self.addCleanup(repository.close)
        repository.import_projects([fixture("a"), fixture("b")])
        for owner, owner_id in [
            ("iterations", "iteration-a"),
            ("builds", "build-a"),
            ("validations", "validation-a"),
        ]:
            with self.assertRaises(IntegrityError), repository.engine.begin() as connection:
                connection.execute(
                    insert(models.REF_TABLES[owner]).values(
                        project_id="a", owner_id=owner_id, version_id="version-b", position=3
                    )
                )
        with self.assertRaises(IntegrityError), repository.engine.begin() as connection:
            connection.execute(
                models.TABLES["validations"]
                .update()
                .where(models.TABLES["validations"].c.project_id == "a")
                .values(build_id="build-b")
            )
        with sqlite3.connect(self.path) as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_immutable_history_and_pending_operation_fail_with_whole_transaction(self):
        repository = Repository(self.path)
        self.addCleanup(repository.close)
        project, state = fixture("a")
        repository.import_projects([(project, state)])
        updated = copy.deepcopy(state)
        updated["revision"] += 1
        updated["iterations"][0]["builds"][0]["requirementVersions"] = []
        with self.assertRaises(WorkbenchError):
            repository.save("a", 0, updated, {"id": "invalid-action"})
        self.assertEqual(repository.load("a"), state)
        self.assertEqual(repository.pending_operations(), [])

    def test_requirement_iteration_and_build_owners_remain_historical(self):
        repository = Repository(self.path)
        self.addCleanup(repository.close)
        project, state = fixture("a")
        repository.import_projects([(project, state)])
        changed_version = copy.deepcopy(state)
        changed_version["requirements"][0]["versions"][0]["path"] = "02需求/另一份.md"
        changed_scope = copy.deepcopy(state)
        changed_scope["iterations"][0]["scopeVersion"] = "范围v2"
        moved_build = copy.deepcopy(state)
        second_iteration = copy.deepcopy(moved_build["iterations"][0])
        second_iteration["id"] = "new-iteration"
        moved_build["iterations"][0]["builds"] = []
        moved_build["iterations"].append(second_iteration)
        for changed in (changed_version, changed_scope, moved_build):
            changed["revision"] = 1
            with self.subTest(change=changed):
                with self.assertRaises(WorkbenchError):
                    repository.save("a", 0, changed)
                self.assertEqual(repository.load("a"), state)
        appended_version = copy.deepcopy(state)
        appended_version["revision"] = 1
        appended_version["requirements"][0]["versions"].append(
            {"id": "version-a-v2", "name": "v2", "path": "02需求/v2.md"}
        )
        repository.save("a", 0, appended_version)
        self.assertEqual(repository.load("a"), appended_version)

    def test_rebind_audits_roots_increments_revision_and_blocks_stale_pages(self):
        repository = Repository(self.path)
        self.addCleanup(repository.close)
        project, state = fixture("a")
        repository.import_projects([(project, state)])
        repository.rebind("a", "/tmp/relocated-a")
        rebound = repository.load("a")
        self.assertEqual(rebound["revision"], 1)
        self.assertEqual(rebound["activity"][-1]["type"], "rebind_project")
        self.assertEqual(rebound["iterations"], state["iterations"])
        with repository.engine.connect() as connection:
            event = connection.execute(models.audit.select()).mappings().one()
            self.assertEqual(event["actor"], "local-user")
            self.assertEqual(event["before"]["root"], project["root"])
            self.assertEqual(event["after"]["root"], "/tmp/relocated-a")
        stale = copy.deepcopy(state)
        stale["revision"] = 1
        with self.assertRaises(WorkbenchError):
            repository.save("a", 0, stale)
        pending = copy.deepcopy(rebound)
        pending["revision"] += 1
        repository.save("a", 1, pending, {"id": "pending-operation"})
        with self.assertRaises(WorkbenchError):
            repository.rebind("a", "/tmp/another-a")
        self.assertEqual(repository.registry()["projects"][0]["root"], "/tmp/relocated-a")
        self.assertEqual(repository.load("a"), pending)


if __name__ == "__main__":
    unittest.main()
