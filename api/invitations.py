"""Operator-only invitation lifecycle. Never log the invitation token."""

import argparse
import hashlib
import os
import secrets
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from database import engine_for_process


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def issue(conn, issuer: str, subject: str):
    if not issuer.startswith('https://') or not subject or len(subject) > 255:
        raise ValueError('Expected an HTTPS issuer and an exact OIDC subject')
    token = secrets.token_urlsafe(32)
    invitation_id = conn.execute(
        text("""
        INSERT INTO boardgames.invitations (issuer, subject, token_hash, expires_at)
        VALUES (:issuer, :subject, :token_hash, now() + interval '24 hours') RETURNING id
    """),
        {'issuer': issuer, 'subject': subject, 'token_hash': digest(token)},
    ).scalar_one()
    return invitation_id, token


def revoke(conn, invitation_id: UUID) -> bool:
    return (
        conn.execute(
            text("""
        UPDATE boardgames.invitations SET revoked_at = clock_timestamp()
        WHERE id = :id AND used_at IS NULL AND revoked_at IS NULL
    """),
            {'id': invitation_id},
        ).rowcount
        == 1
    )


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='operation', required=True)
    create = commands.add_parser('issue')
    create.add_argument('output', type=Path)
    commands.add_parser('revoke').add_argument('id', type=UUID)
    args = parser.parse_args()
    with engine_for_process().begin() as conn:
        if args.operation == 'issue':
            invitation_id, token = issue(conn, os.environ['OIDC_ISSUER'], input().strip())
            fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write(token)
        elif not revoke(conn, args.id):
            raise SystemExit('No unused invitation found')
    if args.operation == 'issue':
        print(invitation_id)


if __name__ == '__main__':
    main()
