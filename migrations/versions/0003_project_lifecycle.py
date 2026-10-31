"""Reversible project removal; original records and directory bindings remain intact."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("projects", sa.Column("archived", sa.Boolean(), nullable=False, server_default="0"))
    op.add_column("projects", sa.Column("archived_at", sa.String()))


def downgrade():
    raise RuntimeError("Destructive downgrade is disabled; restore a verified backup into a new directory.")
