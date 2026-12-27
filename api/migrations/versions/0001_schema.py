"""Create the application namespace without granting runtime DDL."""

from alembic import op

revision = '0001'
down_revision = None


def upgrade():
    op.execute('CREATE SCHEMA boardgames')
    op.execute('GRANT USAGE ON SCHEMA boardgames TO boardgames_api')
    op.execute('GRANT SELECT ON public.alembic_version TO boardgames_api')


def downgrade():
    op.execute('DROP SCHEMA boardgames RESTRICT')
    op.execute('REVOKE SELECT ON public.alembic_version FROM boardgames_api')
