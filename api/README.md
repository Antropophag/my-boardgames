# Boardgames API foundation

This image contains only internal probes and migrations. It does not expose collections or accept user data. The existing public nginx site has no dependency on this service. Do not route the probes or metrics through public ingress.

## Disposable rehearsal

Run `bash api/test/rehearse.sh` with Docker Compose v2+, Bash and curl. It builds one image, starts PostgreSQL 17 with synthetic local credentials, runs the API and a separate nginx, then removes the temporary project. No cluster context or real secret is needed. The workflow runs this test on API changes.

The test checks migration up/down/up, database outage and recovery, error counts, synthetic path/query redaction in API logs and metrics, and byte equality of the page, script and public JSON while the API is stopped. This is not a browser test or an Argo CD deployment. The nginx fixture is only for public files. It does not test ingress logging.

To refresh the image lock from this directory: `uv pip compile --python-version 3.13 --python-platform linux -o requirements.txt requirements.in`. Rebuild and rehearse after changing the lock.

## Staging delivery

Pull requests only rehearse. After a push to `main` affecting the API or its workflow, the [API workflow](../.github/workflows/api.yaml) runs the same tests and pushes that exact image to `ghcr.io/antropophag/my-boardgames-api:<commit>` using the job token. The package must allow this repository to publish. A separate job writes only `release.json` to the orphan `api-stage` branch with the verified registry `imageDigest` and `sourceCommit`. It skips superseded API changes, tolerates unrelated catalogue commits and never force-pushes. Restrict changes to the release branch and main to trusted publishers: the digest selects code with access to the staging database.

The staging ApplicationSet in `homelab` can read that digest once activated. No write key to `homelab`, cluster token or Harbor account is needed here. Keep this release feed separate from production and from `boardgames-content`. For rollback, pause automated promotion and pin the known-good digest in the staging GitOps source before resuming releases. Re-running a superseded build is not a rollback.

## Non-production GitOps handoff

Keep these resources in `homelab`, **not** the public content Kustomization. The application repository does not provision infrastructure. Before accepting users, complete the isolation and recovery checks in [#29](https://github.com/Antropophag/my-boardgames/issues/29).

1. Prepare an isolated namespace and a disposable dedicated database, never the production database. Provision a migration role owning that database and a `boardgames_api` login without DDL or membership in the migration role. Keep public schema creation restricted to its owner. Use separate mounted libpq service files for API and migration credentials (`DATABASE_URL=postgresql+psycopg://`, `PGSERVICE=boardgames`, `PGSERVICEFILE` pointing to the mount, TLS `verify-full` with a mounted CA). Never reuse the fixture credentials.
2. Publish the tested image through the approved registry workflow. Pin the same immutable digest for the migration Job and API Deployment in the staging GitOps source. Run `alembic upgrade head` once as the migration role before starting replicas. Block rollout on failure. Never run migrations on API startup.
3. Run the default image entrypoint as UID 10001, one process per pod, port 8080. Use `/healthz` for liveness, `/readyz` for readiness (database connection, revision present and schema usage). Set a probe timeout above the database connection timeout, e.g. 8 seconds. Keep `/metrics` on the internal network; scrape `boardgames_http_requests_total{status="5xx"}`. Disable request/query logging at any upstream proxies. Keep the existing web Deployment and its collection readiness independent.
4. Verify Argo CD revision and image digest, migration success, readiness, error counter and log privacy on synthetic traffic. Stop only the disposable API and verify the public fixture still loads. Restore the API and verify recovery.
5. Revert the staging release in Git. For the first release this means removing the staging API workload through the normal GitOps process. Only on the empty disposable database, run a separate `alembic downgrade base` Job with the same digest and verify readiness fails before upgrading again. The initial downgrade refuses to drop a nonempty application schema. For later releases keep migrations compatible with the previous image; never automatically downgrade user data.

Record the staging revision, digest and checks in [#30](https://github.com/Antropophag/my-boardgames/issues/30). Local Compose success alone does not complete this gate.
