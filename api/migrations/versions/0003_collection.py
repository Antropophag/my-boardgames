"""Keep manual entries private and physical copies bound to their owner."""

from alembic import op

revision = '0003'
down_revision = '0002'


def upgrade():
    op.execute("""
        CREATE TABLE boardgames.collection_items (
            owner_id uuid NOT NULL REFERENCES boardgames.users(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
            wishlist boolean NOT NULL DEFAULT false,
            preordered boolean NOT NULL DEFAULT false,
            PRIMARY KEY (owner_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE boardgames.game_copies (
            owner_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL,
            PRIMARY KEY (owner_id, id),
            FOREIGN KEY (owner_id, item_id)
                REFERENCES boardgames.collection_items (owner_id, id) ON DELETE CASCADE
        )
    """)
    op.execute('CREATE INDEX ON boardgames.game_copies (owner_id, item_id)')
    op.execute("""
        GRANT SELECT, INSERT (owner_id, title, wishlist, preordered),
              UPDATE (title, wishlist, preordered), DELETE
        ON boardgames.collection_items TO boardgames_api
    """)
    op.execute("""
        GRANT SELECT, INSERT (owner_id, item_id), DELETE
        ON boardgames.game_copies TO boardgames_api
    """)


def downgrade():
    op.execute('LOCK TABLE boardgames.collection_items IN ACCESS EXCLUSIVE MODE')
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM boardgames.collection_items)
            THEN RAISE EXCEPTION 'Refusing to remove collection data'; END IF;
        END $$
    """)
    op.execute('DROP TABLE boardgames.game_copies')
    op.execute('DROP TABLE boardgames.collection_items')
