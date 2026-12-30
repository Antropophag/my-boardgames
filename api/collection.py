"""Owner-scoped manual entries and their physical copies."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text


class Entry(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200, pattern=r'^[^\x00]+$')
    wishlist: StrictBool = False
    preordered: StrictBool = False


def entries(conn, owner, item=None):
    query = text("""
        SELECT i.id, i.title, i.wishlist, i.preordered,
               ARRAY(SELECT c.id FROM boardgames.game_copies c
                     WHERE c.owner_id = i.owner_id AND c.item_id = i.id ORDER BY c.id) AS copies
        FROM boardgames.collection_items i
        WHERE i.owner_id = :owner AND (CAST(:item AS uuid) IS NULL OR i.id = :item)
        ORDER BY i.title, i.id
    """)
    return [dict(row) for row in conn.execute(query, {'owner': owner, 'item': item}).mappings()]


def require_one(result):
    if result.rowcount != 1:
        raise HTTPException(404)


def collection_router(engine, current_user):
    router = APIRouter(prefix='/collection')

    @router.get('')
    def listing(owner: UUID = Depends(current_user)):
        with engine.connect() as conn:
            return entries(conn, owner)

    @router.get('/{item_id}')
    def detail(item_id: UUID, owner: UUID = Depends(current_user)):
        with engine.connect() as conn:
            rows = entries(conn, owner, item_id)
            if not rows:
                raise HTTPException(404)
            return rows[0]

    @router.post('', status_code=201)
    def create(entry: Entry, owner: UUID = Depends(current_user)):
        with engine.begin() as conn:
            item = conn.execute(
                text("""
                INSERT INTO boardgames.collection_items (owner_id, title, wishlist, preordered)
                VALUES (:owner, :title, :wishlist, :preordered) RETURNING id
            """),
                {'owner': owner, **entry.model_dump()},
            ).scalar_one()
            return entries(conn, owner, item)[0]

    @router.put('/{item_id}')
    def replace(item_id: UUID, entry: Entry, owner: UUID = Depends(current_user)):
        with engine.begin() as conn:
            require_one(
                conn.execute(
                    text("""
                UPDATE boardgames.collection_items
                SET title = :title, wishlist = :wishlist, preordered = :preordered
                WHERE owner_id = :owner AND id = :item
            """),
                    {'owner': owner, 'item': item_id, **entry.model_dump()},
                )
            )
            return entries(conn, owner, item_id)[0]

    @router.delete('/{item_id}', status_code=204)
    def remove(item_id: UUID, owner: UUID = Depends(current_user)):
        with engine.begin() as conn:
            require_one(
                conn.execute(
                    text("""
                DELETE FROM boardgames.collection_items WHERE owner_id = :owner AND id = :item
            """),
                    {'owner': owner, 'item': item_id},
                )
            )

    @router.post('/{item_id}/copies', status_code=201)
    def add_copy(item_id: UUID, owner: UUID = Depends(current_user)):
        with engine.begin() as conn:
            copy_id = conn.execute(
                text("""
                INSERT INTO boardgames.game_copies (owner_id, item_id)
                SELECT owner_id, id FROM boardgames.collection_items
                WHERE owner_id = :owner AND id = :item FOR KEY SHARE
                RETURNING id
            """),
                {'owner': owner, 'item': item_id},
            ).scalar_one_or_none()
            if copy_id is None:
                raise HTTPException(404)
            return {'id': copy_id}

    @router.delete('/{item_id}/copies/{copy_id}', status_code=204)
    def remove_copy(item_id: UUID, copy_id: UUID, owner: UUID = Depends(current_user)):
        with engine.begin() as conn:
            require_one(
                conn.execute(
                    text("""
                DELETE FROM boardgames.game_copies
                WHERE owner_id = :owner AND item_id = :item AND id = :copy
            """),
                    {'owner': owner, 'item': item_id, 'copy': copy_id},
                )
            )

    return router
