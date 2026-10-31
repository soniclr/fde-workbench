"""Normalized SQLite records. Object extras preserve legacy optional fields only.

Every identity is qualified by project, including reference tables. JSON is used for
unknown fields and field-presence metadata, never as the current project state.
"""

from sqlalchemy import (
    MetaData,
    Table,
    Column,
    String,
    Text,
    Integer,
    Boolean,
    JSON,
    ForeignKeyConstraint,
    CheckConstraint,
    UniqueConstraint,
)

metadata = MetaData()
projects = Table(
    "projects",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", Text, nullable=False),
    Column("root", Text, nullable=False, unique=True),
    Column("demo", Boolean, nullable=False),
    Column("archived", Boolean, nullable=False, server_default="0"),
    Column("archived_at", String),
    Column("position", Integer, nullable=False),
    Column("registry_extra", JSON, nullable=False),
    Column("kind", String, nullable=False),
    Column("project_name", Text),
    Column("revision", Integer, nullable=False),
    Column("state_extra", JSON, nullable=False),
    Column("state_present", JSON, nullable=False),
    CheckConstraint("revision >= 0", name="ck_project_revision"),
)
settings = Table(
    "settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("active_project_id", String),
    Column("mode", String),
    ForeignKeyConstraint(["active_project_id"], ["projects.id"]),
)
imports = Table(
    "imports", metadata, Column("id", String, primary_key=True), Column("created_at", String, nullable=False)
)

CONTEXT_FIELDS = ("goal", "stage", "health", "next_milestone", "adoption", "reuse", "evidence")
context = Table(
    "project_context",
    metadata,
    Column("project_id", String, primary_key=True),
    *(Column(key, Text) for key in CONTEXT_FIELDS),
    Column("extra", JSON, nullable=False),
    Column("present", JSON, nullable=False),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
)

# Mapping: table -> columns with source JSON spelling. All other scalar properties
# survive in extras; list associations live in dedicated tables below.
SPECS = {
    "requirements": ("name",),
    "requirement_versions": ("name", "path", "status", "summary"),
    "iterations": ("name", "scopeVersion", "scope", "remaining", "status", "path"),
    "builds": ("name", "path", "status", "summary", "iterationScopeVersion"),
    "tasks": ("title", "owner", "status", "due", "note", "evidence"),
    "validations": (
        "name",
        "environment",
        "dataVersion",
        "configVersion",
        "result",
        "status",
        "evidence",
        "note",
        "path",
    ),
    "decisions": ("name", "status", "scope", "decider", "evidence", "path"),
    "deployments": ("name", "status", "environment", "evidence", "path"),
    "deliveries": ("name", "status", "evidence", "path"),
}
TABLES = {}
for name, fields in SPECS.items():
    cols = [
        Column("project_id", String, primary_key=True),
        Column("id", String, primary_key=True),
        Column("position", Integer, nullable=False),
        *(Column(key, Text) for key in fields),
        Column("extra", JSON, nullable=False),
        Column("present", JSON, nullable=False),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    ]
    if name == "requirement_versions":
        cols += [
            Column("requirement_id", String, nullable=False),
            ForeignKeyConstraint(
                ["project_id", "requirement_id"], ["requirements.project_id", "requirements.id"]
            ),
        ]
    if name == "builds":
        cols += [
            Column("iteration_id", String, nullable=False),
            ForeignKeyConstraint(["project_id", "iteration_id"], ["iterations.project_id", "iterations.id"]),
        ]
    if name == "tasks":
        cols += [
            Column("iteration_id", String),
            ForeignKeyConstraint(["project_id", "iteration_id"], ["iterations.project_id", "iterations.id"]),
        ]
    if name in ("validations", "deployments", "deliveries"):
        cols += [
            Column("build_id", String),
            ForeignKeyConstraint(["project_id", "build_id"], ["builds.project_id", "builds.id"]),
        ]
    if name == "validations":
        # A real validation must always identify its historical build.
        next(c for c in cols if isinstance(c, Column) and c.name == "build_id").nullable = False
    if name in ("deployments", "deliveries"):
        cols += [
            Column("candidate_build_id", String),
            Column("actual_build_id", String),
            ForeignKeyConstraint(["project_id", "candidate_build_id"], ["builds.project_id", "builds.id"]),
            ForeignKeyConstraint(["project_id", "actual_build_id"], ["builds.project_id", "builds.id"]),
        ]
    TABLES[name] = Table(name, metadata, *cols)

REF_TABLES = {}
for owner in ("iterations", "builds", "tasks", "validations", "deliveries"):
    name = owner + "_requirements"
    REF_TABLES[owner] = Table(
        name,
        metadata,
        Column("project_id", String, primary_key=True),
        Column("owner_id", String, primary_key=True),
        Column("version_id", String, primary_key=True),
        Column("position", Integer, nullable=False),
        ForeignKeyConstraint(["project_id", "owner_id"], [owner + ".project_id", owner + ".id"]),
        ForeignKeyConstraint(
            ["project_id", "version_id"], ["requirement_versions.project_id", "requirement_versions.id"]
        ),
    )
# A validation's scope must belong to its chosen build, in the same project.
validation_build_refs = Table(
    "validation_build_requirements",
    metadata,
    Column("project_id", String, primary_key=True),
    Column("validation_id", String, primary_key=True),
    Column("build_id", String, primary_key=True),
    Column("version_id", String, primary_key=True),
    ForeignKeyConstraint(["project_id", "validation_id"], ["validations.project_id", "validations.id"]),
    ForeignKeyConstraint(
        ["project_id", "build_id", "version_id"],
        ["builds_requirements.project_id", "builds_requirements.owner_id", "builds_requirements.version_id"],
    ),
)
activity = Table(
    "activity",
    metadata,
    Column("project_id", String, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("sequence", Integer),
    Column("revision", Integer),
    Column("type", Text),
    Column("summary", Text),
    Column("detail", Text),
    Column("extra", JSON, nullable=False),
    Column("present", JSON, nullable=False),
    ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
)

operations = Table(
    "operations",
    metadata,
    Column("id", String, primary_key=True),
    Column("project_id", String, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("status", String, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("error", Text),
    ForeignKeyConstraint(["project_id"], ["projects.id"]),
)
audit = Table(
    "audit",
    metadata,
    Column("id", String, primary_key=True),
    Column("project_id", String, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("actor", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("evidence", Text),
    Column("before", JSON, nullable=False),
    Column("after", JSON, nullable=False),
    ForeignKeyConstraint(["project_id"], ["projects.id"]),
    UniqueConstraint("project_id", "revision"),
)
