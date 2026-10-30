"""Migration entrypoint; callers provide the exact local connection to upgrade."""
from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config

def run(connection):
    context.configure(connection=connection, transactional_ddl=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()

if config.attributes.get('connection') is not None:
    run(config.attributes['connection'])
else:
    engine = engine_from_config(config.get_section(config.config_ini_section), prefix='sqlalchemy.', poolclass=pool.NullPool)
    with engine.connect() as connection:
        run(connection)
