"""Confidential Authorization Code client for one operator-configured issuer."""

import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

import jwt
import requests
from oauthlib.oauth2 import WebApplicationClient


class Provider:
    def __init__(self):
        self.issuer = os.environ['OIDC_ISSUER']
        self.origin = os.environ['BOARDGAMES_ORIGIN']
        self.client = os.environ['OIDC_CLIENT_ID']
        self.secret = Path(os.environ['OIDC_CLIENT_SECRET_FILE']).read_text().strip()
        self.authorize = os.environ['OIDC_AUTHORIZE_URL']
        self.token = os.environ['OIDC_TOKEN_URL']
        self.keys = os.environ['OIDC_JWKS_URL']
        if not self.client or not self.secret or urlsplit(self.origin).path:
            raise ValueError('Invalid OIDC client or application origin')
        for url in (self.issuer, self.origin, self.authorize, self.token, self.keys):
            parts = urlsplit(url)
            if (
                parts.scheme != 'https'
                or not parts.hostname
                or parts.username is not None
                or parts.query
                or parts.fragment
                or '\\' in url
            ):
                raise ValueError('Expected fixed HTTPS endpoints')
        self.callback = self.origin + '/api/auth/callback'

    def redirect(self, state, nonce, verifier):
        client = WebApplicationClient(self.client)
        return client.prepare_request_uri(
            self.authorize,
            redirect_uri=self.callback,
            scope=['openid'],
            state=state,
            nonce=nonce,
            code_challenge=client.create_code_challenge(verifier, 'S256'),
            code_challenge_method='S256',
        )

    def identity(self, code, nonce, verifier):
        token = requests.post(
            self.token,
            data={
                'grant_type': 'authorization_code',
                'code': code,
                'redirect_uri': self.callback,
                'code_verifier': verifier,
            },
            auth=(self.client, self.secret),
            timeout=5,
            allow_redirects=False,
        )
        if token.status_code != 200:
            raise ValueError('Code exchange failed')
        raw = token.json()['id_token']
        kid = jwt.get_unverified_header(raw)['kid']
        keys = requests.get(self.keys, timeout=5, allow_redirects=False)
        if keys.status_code != 200:
            raise ValueError('Signing keys unavailable')
        key = jwt.PyJWKSet.from_dict(keys.json())[kid]
        if key.public_key_use not in (None, 'sig') or key.algorithm_name != 'RS256':
            raise ValueError('Invalid signing key')
        claims = jwt.decode(
            raw,
            key,
            algorithms=['RS256'],
            issuer=self.issuer,
            audience=self.client,
            options={'strict_aud': True, 'require': ['iss', 'sub', 'aud', 'iat', 'exp', 'nonce']},
        )
        if (
            not secrets.compare_digest(claims['nonce'], nonce)
            or claims.get('azp', self.client) != self.client
            or not claims['sub']
            or len(claims['sub']) > 255
        ):
            raise ValueError('Invalid identity')
        return claims['sub']
