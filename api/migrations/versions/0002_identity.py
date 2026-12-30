"""Private profiles, identity-bound invitations and revocable browser sessions."""

from alembic import op

revision = '0002'
down_revision = '0001'


def upgrade():
    op.execute("""
        CREATE TABLE boardgames.users (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            issuer text NOT NULL,
            subject text NOT NULL,
            display_name text NOT NULL DEFAULT '',
            published boolean NOT NULL DEFAULT false,
            UNIQUE (issuer, subject)
        )
    """)
    op.execute("""
        CREATE TABLE boardgames.invitations (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            token_hash bytea UNIQUE NOT NULL,
            issuer text NOT NULL,
            subject text NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            used_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE boardgames.login_attempts (
            state_hash bytea PRIMARY KEY,
            browser_hash bytea NOT NULL,
            nonce text NOT NULL,
            invite_hash bytea,
            expires_at timestamptz NOT NULL DEFAULT now() + interval '5 minutes'
        )
    """)
    op.execute("""
        CREATE TABLE boardgames.sessions (
            token_hash bytea PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES boardgames.users ON DELETE CASCADE,
            expires_at timestamptz NOT NULL DEFAULT now() + interval '8 hours'
        )
    """)
    for table in ('sessions', 'login_attempts'):
        op.execute(f'CREATE INDEX ON boardgames.{table} (expires_at)')
        op.execute(f'GRANT SELECT, INSERT, DELETE ON boardgames.{table} TO boardgames_api')
    op.execute(
        'GRANT SELECT, INSERT (issuer, subject), UPDATE (display_name) '
        'ON boardgames.users TO boardgames_api'
    )
    op.execute('GRANT SELECT, UPDATE (used_at) ON boardgames.invitations TO boardgames_api')


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM boardgames.users) OR EXISTS (SELECT FROM boardgames.invitations)
            THEN RAISE EXCEPTION 'Refusing to remove identity data'; END IF;
        END $$
    """)
    for table in ('sessions', 'login_attempts', 'invitations', 'users'):
        op.execute(f'DROP TABLE boardgames.{table}')
