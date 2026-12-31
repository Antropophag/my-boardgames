"""Run inside the disposable Compose network. Only identity provider HTTP is mocked."""

import base64
import hashlib
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch

import jwt
import requests
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from invitations import issue, revoke

origin = 'https://boardgames.example'
issuer = 'https://id.example/'
secret = tempfile.NamedTemporaryFile()
secret.write(b'fixture')
secret.flush()
os.environ.update(
    BOARDGAMES_AUTH_ENABLED='true',
    BOARDGAMES_ORIGIN=origin,
    OIDC_ISSUER=issuer,
    OIDC_CLIENT_ID='games',
    OIDC_CLIENT_SECRET_FILE=secret.name,
    OIDC_TOKEN_URL=issuer + 'token',
    OIDC_AUTHORIZE_URL=issuer + 'authorize',
    OIDC_JWKS_URL=issuer + 'keys',
)
from main import app
from auth import SESSION, FLOW

admin = create_engine('postgresql+psycopg://migrator:fixture-migrate@db/boardgames')
signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
jwk = jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key(), as_dict=True)
flows = {}
server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8099, access_log=False))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)


def call(method, path, cookies=None, body=None, status=200, source=origin):
    result = requests.request(
        method,
        'http://127.0.0.1:8099/api/' + path,
        headers={'Origin': source},
        cookies=cookies,
        json=body,
        timeout=5,
        allow_redirects=False,
    )
    assert result.status_code == status, (method, path.split('?')[0], result.status_code, status)
    assert result.headers['Cache-Control'] == 'no-store'
    return result


def exchange(url, data, **kwargs):
    params, subject, overrides = flows[data['code']]
    challenge = hashlib.sha256(data['code_verifier'].encode()).digest()
    assert base64.urlsafe_b64encode(challenge).decode().rstrip('=') == params['code_challenge'][0]
    assert data['redirect_uri'] == origin + '/api/auth/callback'
    assert kwargs['auth'] == ('games', 'fixture') and url == issuer + 'token'
    now = int(time.time())
    claims = dict(
        iss=issuer, sub=subject, aud='games', iat=now, exp=now + 120, nonce=params['nonce'][0]
    )
    claims.update(overrides)
    token = jwt.encode(claims, signing_key, algorithm='RS256', headers={'kid': 'k'})
    return Mock(status_code=200, json=lambda: {'id_token': token})


def start(subject, invitation=None, **claims):
    response = call('POST', 'auth/login', body={'invitation': invitation})
    url = response.json()['authorize_url']
    assert not invitation or invitation not in url
    endpoint = urlsplit(url)
    assert endpoint._replace(query='').geturl() == issuer + 'authorize'
    params = parse_qs(endpoint.query)
    assert params['client_id'] == ['games']
    assert params['response_type'] == ['code']
    assert params['scope'] == ['openid']
    assert params['redirect_uri'] == [origin + '/api/auth/callback']
    assert params['code_challenge_method'] == ['S256']
    assert 'code_verifier' not in params and 'client_secret' not in params
    state = params['state'][0]
    flows[state] = params, subject, claims
    return 'auth/callback?state=' + state + '&code=' + state, {FLOW: response.cookies[FLOW]}


def finish(flow, expected=303):
    response = call('GET', *flow, status=expected)
    if expected == 303:
        assert all(
            flag in response.headers['Set-Cookie']
            for flag in ('Secure', 'HttpOnly', 'SameSite=lax')
        )
        return {SESSION: response.cookies[SESSION]}


def activate(flow):
    barrier.wait(timeout=5)
    return requests.request(
        'GET',
        'http://127.0.0.1:8099/api/' + flow[0],
        cookies=flow[1],
        timeout=6,
        allow_redirects=False,
    )


def check_storage(a, b, boxes, item_id):
    def move(ids, location, status=204):
        call('PUT', 'copies/location', a, {'copy_ids': ids, 'location_id': location}, status)

    def ids(query=''):
        return {row['id'] for row in call('GET', 'copies' + query, a).json()}

    call('GET', 'locations', status=401)
    call('GET', 'copies', status=401)
    call('POST', 'locations', a, {'name': ' '}, 422)
    home = {'name': 'Дом'}
    place = call('POST', 'locations', a, home, 201).json()['id']
    path = 'locations/' + place
    call('POST', 'locations', a, {'name': ' Дом '}, 409)
    other = call('POST', 'locations', b, home, 201).json()['id']
    call('PUT', path, b, {'name': 'Чужое'}, 404)
    call('DELETE', path, b, status=404)
    assert call('GET', 'locations', a).json() == [{'id': place, **home, 'copy_count': 0}]
    call('PUT', path, a, {'name': 'Шкаф'})
    second = call('POST', 'locations', a, home, 201).json()['id']
    call('PUT', path, a, home, 409)
    foreign = call('POST', 'collection', b, {'title': 'Другая'}, 201).json()['id']
    foreign_box = call('POST', f'collection/{foreign}/copies', b, status=201).json()['id']
    move([], place, 422)
    move([boxes[0], boxes[0]], place, 422)
    move(boxes, place)
    assert ids('?location_id=' + place) == set(boxes)
    assert not ids('?unassigned=true')
    assert call('GET', 'copies?location_id=' + place, b).json() == []
    assert {'id': place, 'name': 'Шкаф', 'copy_count': 2} in call('GET', 'locations', a).json()
    move([boxes[0], foreign_box], second, 404)
    move(boxes, other, 404)
    move([boxes[1], foreign_box], None, 404)
    assert ids('?location_id=' + place) == set(boxes)
    try:
        with admin.begin() as conn:
            conn.execute(
                text('UPDATE boardgames.game_copies SET location_id=:other WHERE id=:box'),
                {'other': other, 'box': boxes[0]},
            )
    except IntegrityError as error:
        assert error.orig.sqlstate == '23503'
    else:
        raise AssertionError('Cross-owner location accepted')
    move(boxes, None)
    assert ids('?unassigned=true') == set(boxes)
    move(boxes, place)
    move([boxes[0]], second)
    call('DELETE', path, a, status=204)
    assert ids('?unassigned=true') == {boxes[1]}
    assert ids('?location_id=' + second) == {boxes[0]}
    assert call('GET', 'locations', a).json() == [{'id': second, **home, 'copy_count': 1}]
    move([boxes[0]], None)
    assert ids('?unassigned=true') == set(boxes)
    assert all(row['item_id'] == item_id for row in call('GET', 'copies', a).json())
    call('DELETE', 'collection/' + foreign, b, status=204)
    print('Private storage rehearsal passed')


with admin.begin() as conn:
    _, alice = issue(conn, issuer, 'alice')
    _, bob = issue(conn, issuer, 'bob')
    revoked, invalid = issue(conn, issuer, 'revoked')
    assert revoke(conn, revoked)
    expired, stale = issue(conn, issuer, 'expired')
    conn.execute(
        text('UPDATE boardgames.invitations SET expires_at = now() WHERE id=:id'), {'id': expired}
    )

keys = Mock(status_code=200, json=lambda: {'keys': [dict(jwk, kid='k')]})
with patch('oidc.requests.post', exchange), patch('oidc.requests.get', return_value=keys):
    call('GET', 'me', status=401)
    rejected = requests.request(
        'GET', 'http://127.0.0.1:8099/api/auth/callback?error=access_denied',
        headers={'Accept': 'text/html'}, allow_redirects=False, timeout=5,
    )
    assert rejected.status_code == 303 and rejected.headers['Location'] == '/#login-failed'
    assert rejected.headers['Cache-Control'] == 'no-store'
    invalid_input = call('POST', 'auth/login', body={'invitation': 'private-canary'}, status=422)
    assert 'private-canary' not in invalid_input.text
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with patch.dict(globals(), signing_key=other_key):
        finish(start('alice', alice), 403)
    call('POST', 'auth/login', body={}, source='https://other.example', status=403)
    for sub, token in [('revoked', invalid), ('expired', stale), ('bob', alice), ('alice', None)]:
        finish(start(sub, token), 403)
    for claims in [
        {'iss': 'https://other.example'},
        {'aud': 'other'},
        {'nonce': 'wrong'},
        {'exp': 1},
    ]:
        finish(start('alice', alice, **claims), 403)
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(activate, [start('alice', alice), start('alice', alice)]))
    assert sorted(r.status_code for r in attempts) == [303, 403]
    a = {SESSION: next(r.cookies[SESSION] for r in attempts if r.status_code == 303)}
    finish(start('alice', alice), 403)
    flow = start('bob', bob)
    finish((flow[0], {}), 403)
    b = finish(flow)
    finish(flow, 403)
    profile = call('GET', 'me', a).json()
    assert not profile['published'] and profile['id'] != call('GET', 'me', b).json()['id']
    path = 'profiles/' + profile['id']
    name = {'display_name': 'Alice'}
    call('PATCH', path, a, name, 403, 'https://other.example')
    call('PATCH', path, a, name)
    call('PATCH', path, a, {**name, 'published': True}, 422)
    call('GET', path, status=401)
    call('GET', path, b, status=404)
    call('PATCH', path, b, {'display_name': 'Bob'}, 404)
    call('GET', 'collection', status=401)
    wanted = {'title': '  Каркассон  ', 'wishlist': True}
    call('POST', 'collection', a, wanted, 403, 'https://other.example')
    call('POST', 'collection', a, {'title': ' '}, 422)
    call('POST', 'collection', a, {**wanted, 'owner_id': profile['id']}, 422)
    item = call('POST', 'collection', a, wanted, 201).json()
    assert item['title'] == 'Каркассон' and item['wishlist'] and item['copies'] == []
    item_path = 'collection/' + item['id']
    preorder = {'title': 'Каркассон: охотники', 'preordered': True}
    changed = call('PUT', item_path, a, preorder).json()
    assert changed['preordered'] and not changed['wishlist'] and not changed['copies']
    copies = item_path + '/copies'
    boxes = [call('POST', copies, a, status=201).json()['id'] for _ in range(2)]
    assert boxes[0] != boxes[1]
    one_box = copies + '/' + boxes[0]
    assert call('GET', 'collection', b).json() == []
    call('GET', item_path, b, status=404)
    call('PUT', item_path, b, wanted, 404)
    call('POST', copies, b, status=404)
    call('DELETE', one_box, b, status=404)
    call('DELETE', item_path, b, status=404)
    bob_id = call('GET', 'me', b).json()['id']
    try:
        with admin.begin() as conn:
            conn.execute(
                text('INSERT INTO boardgames.game_copies (owner_id, item_id) VALUES (:bob, :item)'),
                {'bob': bob_id, 'item': item['id']},
            )
    except IntegrityError as error:
        assert error.orig.sqlstate == '23503'
    else:
        raise AssertionError('Cross-owner copy accepted')
    call('POST', 'auth/logout', a, status=204)
    call('GET', 'me', a, status=401)
    a = finish(start('alice'))
    assert call('GET', path, a).json()['display_name'] == 'Alice'
    assert call('GET', 'collection', a).json() == [{**changed, 'copies': sorted(boxes)}]
    assert call('PUT', item_path, a, wanted).json()['copies'] == sorted(boxes)
    check_storage(a, b, boxes, item['id'])
    call('DELETE', one_box, a, status=204)
    assert call('GET', item_path, a).json()['copies'] == [boxes[1]]
    call('DELETE', item_path, a, status=204)
    assert call('GET', 'collection', a).json() == []
    with admin.connect() as conn:
        assert conn.execute(text('SELECT count(*) FROM boardgames.game_copies')).scalar_one() == 0
    with admin.begin() as conn:
        conn.execute(text('UPDATE boardgames.sessions SET expires_at = now()'))
    call('GET', 'me', b, status=401)
print('Invitation and session rehearsal passed')
