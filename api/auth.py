"""Private account routes; no externally supplied user identifiers are trusted."""

import secrets
from uuid import UUID

import jwt
import requests
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from collection import collection_router
from invitations import digest
from storage import storage_router

SESSION = '__Host-boardgames'
FLOW = '__Host-boardgames-login'
COOKIE = dict(secure=True, httponly=True, samesite='lax', path='/')


class Login(BaseModel):
    model_config = ConfigDict(extra='forbid')
    invitation: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_-]{43}$')


class Profile(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    display_name: str = Field(min_length=1, max_length=80)


def admit(conn, issuer, subject, invitation):
    identity = {'issuer': issuer, 'subject': subject}
    if invitation is None:
        owner = conn.execute(
            text("""
            SELECT id FROM boardgames.users WHERE issuer = :issuer AND subject = :subject
        """),
            identity,
        ).scalar_one_or_none()
    else:
        used = conn.execute(
            text("""
            UPDATE boardgames.invitations SET used_at = clock_timestamp()
            WHERE token_hash = :token AND issuer = :issuer AND subject = :subject
              AND used_at IS NULL AND revoked_at IS NULL AND expires_at > clock_timestamp()
        """),
            {**identity, 'token': invitation},
        )
        if used.rowcount != 1:
            raise HTTPException(403)
        owner = conn.execute(
            text("""
            INSERT INTO boardgames.users (issuer, subject) VALUES (:issuer, :subject)
            ON CONFLICT DO NOTHING RETURNING id
        """),
            identity,
        ).scalar_one_or_none()
    if owner is None:
        raise HTTPException(403)
    return owner


def register(app, engine, provider):
    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        if request.url.path.startswith('/api/'):
            return JSONResponse({'detail': 'Invalid request'}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    def same_origin(request: Request):
        if request.method != 'GET' and request.headers.get('origin') != provider.origin:
            raise HTTPException(403)

    router = APIRouter(prefix='/api', dependencies=[Depends(same_origin)])

    def current_user(request: Request) -> UUID:
        with engine.connect() as conn:
            owner = conn.execute(
                text("""
                SELECT user_id FROM boardgames.sessions
                WHERE token_hash = :token AND expires_at > now()
            """),
                {'token': digest(request.cookies.get(SESSION, ''))},
            ).scalar_one_or_none()
        if owner is None:
            raise HTTPException(401)
        return owner

    @router.post('/auth/login')
    def login(payload: Login, response: Response):
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM boardgames.login_attempts WHERE expires_at <= now()'))
            conn.execute(text('DELETE FROM boardgames.sessions WHERE expires_at <= now()'))
            conn.execute(
                text("""
                INSERT INTO boardgames.login_attempts (state_hash, browser_hash, nonce, invite_hash)
                VALUES (:state, :browser, :nonce, :invite)
            """),
                {
                    'state': digest(state),
                    'browser': digest(verifier),
                    'nonce': nonce,
                    'invite': digest(payload.invitation) if payload.invitation else None,
                },
            )
        response.set_cookie(FLOW, verifier, max_age=300, **COOKIE)
        return {'authorize_url': provider.redirect(state, nonce, verifier)}

    @router.get('/auth/callback')
    def callback(request: Request):
        state = request.query_params.get('state', '')
        code = request.query_params.get('code', '')
        verifier = request.cookies.get(FLOW, '')
        with engine.begin() as conn:
            attempt = conn.execute(
                text("""
                DELETE FROM boardgames.login_attempts
                WHERE state_hash = :state AND browser_hash = :browser AND expires_at > now()
                RETURNING nonce, invite_hash
            """),
                {'state': digest(state), 'browser': digest(verifier)},
            ).one_or_none()
        if not attempt or not code:
            raise HTTPException(403)
        try:
            subject = provider.identity(code, attempt.nonce, verifier)
        except (jwt.PyJWTError, requests.RequestException, KeyError, TypeError, ValueError):
            raise HTTPException(403) from None
        token = secrets.token_urlsafe(32)
        with engine.begin() as conn:
            owner = admit(conn, provider.issuer, subject, attempt.invite_hash)
            conn.execute(
                text('DELETE FROM boardgames.sessions WHERE token_hash = :old'),
                {'old': digest(request.cookies.get(SESSION, ''))},
            )
            conn.execute(
                text("""
                INSERT INTO boardgames.sessions (token_hash, user_id) VALUES (:token, :owner)
            """),
                {'token': digest(token), 'owner': owner},
            )
        response = RedirectResponse('/', status_code=303)
        response.delete_cookie(FLOW, **COOKIE)
        response.set_cookie(SESSION, token, max_age=28800, **COOKIE)
        return response

    @router.post('/auth/logout', status_code=204)
    def logout(request: Request, response: Response):
        with engine.begin() as conn:
            conn.execute(
                text('DELETE FROM boardgames.sessions WHERE token_hash = :token'),
                {'token': digest(request.cookies.get(SESSION, ''))},
            )
            conn.execute(
                text('DELETE FROM boardgames.login_attempts WHERE browser_hash = :browser'),
                {'browser': digest(request.cookies.get(FLOW, ''))},
            )
        response.delete_cookie(SESSION, **COOKIE)
        response.delete_cookie(FLOW, **COOKIE)

    @router.get('/profiles/{profile_id}')
    def read_profile(profile_id: UUID, owner: UUID = Depends(current_user)):
        if profile_id != owner:
            raise HTTPException(404)
        return profile(owner)

    @router.get('/me')
    def profile(owner: UUID = Depends(current_user)):
        with engine.connect() as conn:
            return dict(
                conn.execute(
                    text("""
                SELECT id, display_name, published FROM boardgames.users WHERE id = :owner
            """),
                    {'owner': owner},
                )
                .mappings()
                .one()
            )

    @router.patch('/profiles/{profile_id}')
    def rename(profile_id: UUID, payload: Profile, owner: UUID = Depends(current_user)):
        if profile_id != owner:
            raise HTTPException(404)
        with engine.begin() as conn:
            conn.execute(
                text('UPDATE boardgames.users SET display_name = :name WHERE id = :owner'),
                {'name': payload.display_name, 'owner': owner},
            )
        return profile(owner)

    router.include_router(collection_router(engine, current_user))
    router.include_router(storage_router(engine, current_user))
    app.include_router(router)
