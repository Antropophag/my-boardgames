# Boardgames API foundation

This image contains internal probes, migrations, opt-in private collections and opt-in cover publication for the generated public collection. The existing public nginx site has no dependency on this service. Never route probes, metrics or `/internal/covers` through public ingress.

## Invite-only accounts (disabled by default)

Migration `0002` creates private profiles, invitation records, login attempts and sessions. No accounts are seeded. Keep `BOARDGAMES_AUTH_ENABLED` unset in Socrat until the [identity and recovery gates](../docs/adr/0002-boardgames-isolation.md) pass. This does not provision an issuer, change ingress or ship an invitation screen. Use isolated synthetic identities only. Roll back by disabling auth and preserving the schema. Downgrade refuses to drop users or invitations.

For an isolated rehearsal, configure `BOARDGAMES_AUTH_ENABLED=true`, `BOARDGAMES_ORIGIN` (HTTPS origin without trailing slash), exact `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET_FILE` (mounted confidential client secret), `OIDC_AUTHORIZE_URL`, `OIDC_TOKEN_URL` and `OIDC_JWKS_URL` from the trusted provider. Register only `<origin>/api/auth/callback`, code flow, S256, client secret basic, RS256 and a single audience. Allow only the required outbound endpoints. Disable query, body and cookie logging at every proxy, rate-limit login and callback traffic and do not cache `/api/`.

With the separate migration role, run `python invitations.py issue /private/new-token` from `/app` with the exact pre-provisioned subject on stdin and `OIDC_ISSUER` set. Use a private directory. Only the revocation UUID is printed. Deliver the file contents once through a private channel, then remove the file. Do not put the value in a query string. `python invitations.py revoke UUID` cancels an unused invitation. Invitations expire after 24 hours; revocation is not account suspension.

From the configured origin, POST JSON to `/api/auth/login` with `{"invitation":"…"}` for registration or `{}` for a returning user. Navigate to `authorize_url`. The callback consumes a browser-bound five-minute attempt, verifies the identity and redirects to `/` on success. A rejected registration returns 403. The opaque Secure, HttpOnly cookie references an eight-hour server session. GET `/api/me` returns the private profile; GET or PATCH `/api/profiles/{id}` is owner-only and only `display_name` is editable. POST `/api/auth/logout` revokes the local session, not the provider SSO session. All mutations require the exact Origin header.

The Compose rehearsal uses signed synthetic tokens, mocked provider HTTP and real PostgreSQL and API requests, including concurrent invitation redemption. It does not establish guest isolation in Socrat.

## Private collections

With authentication enabled and migration `0004` applied, the same browser session and Origin rules protect `/api/collection`. No public catalogue data is imported or changed. The owner always comes from the session. Unknown and other owners' objects both return 404.

- GET `/api/collection` lists the owner's entries. POST with `{"title":"Azul","wishlist":true}` creates one. Title is required (1–200 characters after trimming). `wishlist` and `preordered` are independent booleans defaulting to false. Neither implies ownership of a physical box.
- GET `/api/collection/{id}` returns `id`, `title`, both flags and `copies` (an array of box UUIDs). PUT replaces the title and flags, preserving boxes. DELETE removes the entry **and all its boxes**.
- POST `/api/collection/{id}/copies` with no body creates one box and returns its `id`. DELETE `/api/collection/{id}/copies/{copy_id}` removes just that box.

No BGG identifier is required. Identical titles are not merged. The schema refuses downgrade while entries exist; retain the data and disable the feature rather than deleting entries for rollback.

## Private storage

These routes require the same session and mutation Origin checks as the collection. Keep them out of public profile responses, caches and exports.

- GET `/api/locations` returns the owner's locations with `id`, `name` and `copy_count` (boxes, not titles). POST `/api/locations` or PUT `/api/locations/{id}` with `{"name":"Home"}` to create or rename. Names are trimmed, 1–100 characters and unique per owner (409 on conflict).
- GET `/api/copies` returns `id`, `item_id` and nullable `location_id` per box. Join by box ID for a private card. Filter with `?location_id=<uuid>` or `?unassigned=true`, not both. Entries without boxes match neither filter.
- PUT `/api/copies/location` with `{"copy_ids":["<uuid>"],"location_id":"<uuid>"}` moves 1–1000 distinct boxes. Use explicit `null` for `location_id` to unassign. An unknown or foreign box or destination returns 404 without moving any boxes.
- DELETE `/api/locations/{id}` clears only the assignments to that location. PostgreSQL retains the boxes and their owner and entry links. Downgrade refuses to discard existing locations.

## Internal cover publication

By default, including in dev, no cover endpoints are registered and no writer credentials are read. Only `BOARDGAMES_COVERS_ENABLED=true` enables the [n8n protocol](../media/README.md#publisher-protocol). This is an API feature, not a separate process, service or database migration. It reuses the backend's lifecycle, request metrics and private network boundary. Unlike direct n8n S3 writes, only the API holds a write key and validates the collection and every referenced derivative before committing a manifest. The trust boundary includes the entire enabled API process; never mount the writer Secret on migration jobs or grant it to clients, the reader, n8n or the optimizer.

Wait for a private production API deployment; never point the production workflow at dev. Enable only on a single Recreate replica with one Uvicorn process. Keep the existing database readiness checks. Permit the n8n workers to call these authenticated routes only on the private network. Mount the public collection at `/site/data/games.json` read-only. Set `AWS_ENDPOINT_URL`, `AWS_DEFAULT_REGION` and `MEDIA_BUCKET`. Mount three nonempty files from the dedicated Secret `boardgames-media-writer` read-only at `/run/secrets/boardgames-media-writer/` for UID 10001: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `PUBLISHER_TOKEN`. Missing or empty files prevent startup; the writer does not fall back to ambient credentials. Rotate via a controlled restart with the trigger suspended.

Scope the writer to ListBucket on the dedicated bucket, GetObject on `manifest.json`, and PutObject on `manifest.json` and `covers/*` only. No deletes. Verify RustFS rejects stale `If-Match` and duplicate `If-None-Match: *` PUTs before enabling the trigger. Do not deploy if the store ignores preconditions. On failure suspend the trigger, wait for the lease to drain, disable the feature and retain existing objects. A failed batch does not require a database rollback.

From `api/` in Python 3.13, run `pip install -r requirements.txt 'moto[s3]==5.2.7' httpx2` then `python -m unittest discover -s test -p test_covers.py`. Tests use synthetic images and mocked S3. Optionally start Wishlist's `services/image-optimizer/server.cjs` locally and set `TEST_OPTIMIZER_PORT=8081` to exercise the real Sharp adapter on loopback. The [full Docker check](../media/README.md#offline-end-to-end-check) exercises n8n and RustFS.

## Disposable rehearsal

Run `bash api/test/rehearse.sh` with Docker Compose v2+, Bash and curl. It builds one image, starts PostgreSQL 17 with synthetic local credentials, runs the API and a separate nginx, then removes the temporary project. No cluster context or real secret is needed. The workflow runs this test on API changes.

The test checks migration up/down/up, database outage and recovery, error counts, synthetic path/query redaction in API logs and metrics, and byte equality of the page, script and public JSON while the API is stopped. This is not a browser test or an Argo CD deployment. The nginx fixture is only for public files. It does not test ingress logging.

To refresh the image lock from this directory: `uv pip compile --python-version 3.13 --python-platform linux -o requirements.txt requirements.in`. Rebuild and rehearse after changing the lock.

The image checks dependencies during build, then removes pip and its ensurepip bootstrap copy. Inspect runtime distributions with `python -c 'from importlib.metadata import version; print(version("oauthlib"))'`, not `pip list`. Rebuild rather than installing packages in a running pod.

The API uses OAuthLib only as an authorization code client to prepare the browser redirect and PKCE challenge. It does not issue tokens or implement device grants. The lock requires the fixes for [GHSA-7984-qgvg-3j9c](https://github.com/advisories/GHSA-7984-qgvg-3j9c) and [GHSA-3jp2-3mrg-2vxc](https://github.com/advisories/GHSA-3jp2-3mrg-2vxc) regardless. Scan the published digest before rollout and review remaining OS findings separately.

## Dev delivery

Pull requests only rehearse. After a push to `main` affecting the API or its workflow, the [API workflow](../.github/workflows/api.yaml) runs the same tests and pushes that exact image to `ghcr.io/antropophag/my-boardgames-api:<commit>` using the job token. The package must allow this repository to publish. A separate job writes only `release.json` to the orphan `api-dev` branch with the verified registry `imageDigest` and `sourceCommit`. It skips superseded API changes, tolerates unrelated catalogue commits and never force-pushes. Restrict changes to the release branch and main to trusted publishers: the digest selects code with access to the dev database.

The dev ApplicationSet in `homelab` can read that digest once activated. No write key to `homelab`, cluster token or Harbor account is needed here. Keep this release feed separate from production and from `boardgames-content`. For rollback, pause automated promotion and pin the known-good digest in the dev GitOps source before resuming releases. Re-running a superseded build is not a rollback.

## Non-production GitOps handoff

Keep these resources in `homelab`, **not** the public content Kustomization. The application repository does not provision infrastructure. Before accepting users, complete the isolation and recovery checks in [#29](https://github.com/Antropophag/my-boardgames/issues/29).

1. Prepare an isolated namespace and a disposable dedicated database, never the production database. Provision a migration role owning that database and a `boardgames_api` login without DDL or membership in the migration role. Keep public schema creation restricted to its owner. Use separate mounted libpq service files for API and migration credentials (`DATABASE_URL=postgresql+psycopg://`, `PGSERVICE=boardgames`, `PGSERVICEFILE` pointing to the mount, TLS `verify-full` with a mounted CA). Never reuse the fixture credentials.
2. Publish the tested image through the approved registry workflow. Pin the same immutable digest for the migration Job and API Deployment in the dev GitOps source. Run `alembic upgrade head` once as the migration role before starting replicas. Block rollout on failure. Never run migrations on API startup.
3. Run the default image entrypoint as UID 10001, one process per pod, port 8080. Use `/healthz` for liveness, `/readyz` for readiness (database connection, revision present and schema usage). Set a probe timeout above the database connection timeout, e.g. 8 seconds. Keep `/metrics` on the internal network; scrape `boardgames_http_requests_total{status="5xx"}`. Disable request/query logging at any upstream proxies. Keep the existing web Deployment and its collection readiness independent.
4. Verify Argo CD revision and image digest, migration success, readiness, error counter and log privacy on synthetic traffic. Stop only the disposable API and verify the public fixture still loads. Restore the API and verify recovery.
5. Revert the dev release in Git. For the first release this means removing the dev API workload through the normal GitOps process. Only on the empty disposable database, run a separate `alembic downgrade base` Job with the same digest and verify readiness fails before upgrading again. The initial downgrade refuses to drop a nonempty application schema. For later releases keep migrations compatible with the previous image; never automatically downgrade user data.

Record the dev revision, digest and checks in [#30](https://github.com/Antropophag/my-boardgames/issues/30). Local Compose success alone does not complete this gate.
