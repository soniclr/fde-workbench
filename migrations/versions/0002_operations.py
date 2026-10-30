"""Durable file outbox and before/after local audit."""
from alembic import op
import sqlalchemy as sa
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('operations',
        sa.Column('id',sa.String,primary_key=True), sa.Column('project_id',sa.String,nullable=False),
        sa.Column('revision',sa.Integer,nullable=False), sa.Column('status',sa.String,nullable=False),
        sa.Column('payload',sa.JSON,nullable=False), sa.Column('error',sa.Text),
        sa.ForeignKeyConstraint(['project_id'],['projects.id']))
    op.create_table('audit',
        sa.Column('id',sa.String,primary_key=True),sa.Column('project_id',sa.String,nullable=False),
        sa.Column('revision',sa.Integer,nullable=False),sa.Column('actor',sa.String,nullable=False),
        sa.Column('created_at',sa.String,nullable=False),sa.Column('evidence',sa.Text),
        sa.Column('before',sa.JSON,nullable=False),sa.Column('after',sa.JSON,nullable=False),
        sa.ForeignKeyConstraint(['project_id'],['projects.id']),sa.UniqueConstraint('project_id','revision'))

def downgrade():
    raise RuntimeError('Destructive downgrade is disabled; restore a verified backup into a new directory.')
