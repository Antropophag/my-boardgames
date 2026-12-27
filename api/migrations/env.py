from alembic import context

from database import engine_for_process

with engine_for_process().connect() as connection:
    context.configure(connection=connection, version_table_schema='public')
    with context.begin_transaction():
        context.run_migrations()
