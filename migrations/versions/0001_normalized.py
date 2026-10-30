"""Initial normalized project records and fixed historical associations."""
from alembic import op
from migrations.schema_v1 import metadata
revision = '0001'
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    metadata.create_all(op.get_bind())

def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into a new directory.')
