"""Private storage locations and optional assignments for individual boxes."""

from alembic import op

revision = '0004'
down_revision = '0003'


def upgrade():
    op.execute("""
        CREATE TABLE boardgames.storage_locations (
            owner_id uuid NOT NULL REFERENCES boardgames.users(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
            PRIMARY KEY (owner_id, id),
            UNIQUE (owner_id, name)
        )
    """)
    op.execute("""
        ALTER TABLE boardgames.game_copies ADD COLUMN location_id uuid,
            ADD FOREIGN KEY (owner_id, location_id)
                REFERENCES boardgames.storage_locations (owner_id, id)
                ON DELETE SET NULL (location_id)
    """)
    op.execute('CREATE INDEX ON boardgames.game_copies (owner_id, location_id)')
    op.execute("""
        GRANT SELECT, INSERT (owner_id, name), UPDATE (name), DELETE
        ON boardgames.storage_locations TO boardgames_api
    """)
    op.execute('GRANT UPDATE (location_id) ON boardgames.game_copies TO boardgames_api')


def downgrade():
    op.execute('LOCK TABLE boardgames.storage_locations IN ACCESS EXCLUSIVE MODE')
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM boardgames.storage_locations)
            THEN RAISE EXCEPTION 'Refusing to remove storage locations'; END IF;
        END $$
    """)
    op.execute('ALTER TABLE boardgames.game_copies DROP COLUMN location_id')
    op.execute('DROP TABLE boardgames.storage_locations')
