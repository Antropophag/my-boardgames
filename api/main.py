import logging
import os

from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from sqlalchemy.exc import SQLAlchemyError

from database import engine_for_process

app = FastAPI(openapi_url=None, redirect_slashes=False)
if os.environ.get('BOARDGAMES_COVERS_ENABLED') == 'true':
    from publisher import configured_publisher

    configured_publisher().register(app)

engine = engine_for_process()
auth_enabled = os.environ.get('BOARDGAMES_AUTH_ENABLED') == 'true'
if auth_enabled:
    from auth import register
    from oidc import Provider

    register(app, engine, Provider())
requests = Counter('boardgames_http_requests', 'HTTP responses by status class', ['status'])


@app.middleware('http')
async def record_response(request: Request, call_next):
    try:
        response = await call_next(request)
    except Exception:
        logging.error('Unhandled API failure')
        response = Response(status_code=500)
    if (auth_enabled and request.url.path == '/api/auth/callback'
            and response.status_code == 403 and 'text/html' in request.headers.get('accept', '')):
        response = RedirectResponse('/#login-failed', status_code=303)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
    requests.labels(f'{response.status_code // 100}xx').inc()
    return response


@app.get('/healthz')
def alive():
    return {'status': 'ok'}


@app.get('/readyz')
def ready():
    try:
        with engine.connect() as connection:
            usable = connection.exec_driver_sql(
                "SELECT has_schema_privilege(current_user, 'boardgames', 'USAGE') "
                "AND EXISTS (SELECT 1 FROM public.alembic_version)"
            ).scalar_one()
            if usable and auth_enabled:
                usable = connection.exec_driver_sql(
                    "SELECT EXISTS (SELECT 1 FROM public.alembic_version WHERE version_num = '0004')"
                ).scalar_one()
            if usable:
                return {'status': 'ready'}
    except SQLAlchemyError:
        pass
    return Response(status_code=503)


@app.get('/metrics')
def metrics():
    return Response(generate_latest(), headers={'Content-Type': CONTENT_TYPE_LATEST})
