"""Private storage locations, copy filters and atomic assignment."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


class Location(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100, pattern=r'^[^\x00]+$')


class Assignment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    copy_ids: list[UUID] = Field(min_length=1, max_length=1000)
    location_id: UUID | None

    @field_validator('copy_ids')
    @classmethod
    def distinct(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError('Duplicate copy')
        return ids


def save_name(engine, owner, name, location=None):
    if location is None:
        query = text("""
            INSERT INTO boardgames.storage_locations (owner_id, name)
            VALUES (:owner, :name) RETURNING id, name
        """)
    else:
        query = text("""
            UPDATE boardgames.storage_locations SET name = :name
            WHERE owner_id = :owner AND id = :location RETURNING id, name
        """)
    try:
        with engine.begin() as conn:
            row = (
                conn.execute(query, {'owner': owner, 'name': name, 'location': location})
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise HTTPException(404)
            return dict(row)
    except IntegrityError as error:
        if error.orig.sqlstate == '23505':
            raise HTTPException(409, 'Location name already exists') from None
        raise


def storage_router(engine, current_user):
    router = APIRouter()

    @router.get('/locations')
    def locations(owner: UUID = Depends(current_user)):
        with engine.connect() as conn:
            rows = conn.execute(
                text("""
                SELECT l.id, l.name, count(c.id) AS copy_count
                FROM boardgames.storage_locations l
                LEFT JOIN boardgames.game_copies c
                  ON c.owner_id = l.owner_id AND c.location_id = l.id
                WHERE l.owner_id = :owner GROUP BY l.owner_id, l.id ORDER BY l.name
            """),
                {'owner': owner},
            )
            return [dict(row) for row in rows.mappings()]

    @router.post('/locations', status_code=201)
    def create(payload: Location, owner: UUID = Depends(current_user)):
        return save_name(engine, owner, payload.name)

    @router.put('/locations/{location_id}')
    def rename(location_id: UUID, payload: Location, owner: UUID = Depends(current_user)):
        return save_name(engine, owner, payload.name, location_id)

    @router.delete('/locations/{location_id}', status_code=204)
    def delete(location_id: UUID, owner: UUID = Depends(current_user)):
        with engine.begin() as conn:
            result = conn.execute(
                text("""
                DELETE FROM boardgames.storage_locations WHERE owner_id = :owner AND id = :location
            """),
                {'owner': owner, 'location': location_id},
            )
            if result.rowcount != 1:
                raise HTTPException(404)

    @router.get('/copies')
    def copies(
        location_id: UUID | None = None,
        unassigned: bool = False,
        owner: UUID = Depends(current_user),
    ):
        if unassigned and location_id is not None:
            raise HTTPException(422)
        with engine.connect() as conn:
            rows = conn.execute(
                text("""
                SELECT id, item_id, location_id FROM boardgames.game_copies
                WHERE owner_id = :owner AND (CAST(:location AS uuid) IS NULL OR location_id = :location)
                  AND (NOT :unassigned OR location_id IS NULL)
                ORDER BY id
            """),
                {'owner': owner, 'location': location_id, 'unassigned': unassigned},
            )
            return [dict(row) for row in rows.mappings()]

    @router.put('/copies/location', status_code=204)
    def move(payload: Assignment, owner: UUID = Depends(current_user)):
        params = {'owner': owner, 'location': payload.location_id, 'ids': payload.copy_ids}
        with engine.begin() as conn:
            if payload.location_id is not None:
                target = conn.execute(
                    text("""
                    SELECT id FROM boardgames.storage_locations
                    WHERE owner_id = :owner AND id = :location FOR KEY SHARE
                """),
                    params,
                ).scalar_one_or_none()
                if target is None:
                    raise HTTPException(404)
            locked = conn.execute(
                text("""
                SELECT id FROM boardgames.game_copies
                WHERE owner_id = :owner AND id = ANY(:ids) ORDER BY id FOR UPDATE
            """),
                params,
            ).all()
            if len(locked) != len(payload.copy_ids):
                raise HTTPException(404)
            conn.execute(
                text("""
                UPDATE boardgames.game_copies SET location_id = :location
                WHERE owner_id = :owner AND id = ANY(:ids)
            """),
                params,
            )

    return router
