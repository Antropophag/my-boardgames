# Boardgame covers

Build from the repository root with `docker build -t boardgames-media:local media/`. The same image runs two separate workloads. Supply `AWS_ENDPOINT_URL`, `AWS_DEFAULT_REGION`, `MEDIA_BUCKET`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` at runtime. Use a dedicated private bucket and separate credentials:

- `python /app/media.py publish` is a private service on 8080 for n8n only. Mount `/site/data/games.json` read-only and set `PUBLISHER_TOKEN` from a Secret. Grant ListBucket, GetObject on `manifest.json` and PutObject on `manifest.json` and `covers/*` only. No deletes, public access, or credentials in the workflow payload.
- `python /app/media.py serve` listens on 8080 behind nginx. Grant GetObject only on `manifest.json` and `covers/*`. `/healthz` is process health, not a bucket check. Only `/images/manifest.json` and hashed WebP paths are served. Do not expose the bucket or the reader service directly.

## Publisher protocol

Only `GET /healthz` is unauthenticated. Store `X-Publisher-Token` in an n8n header credential. Never expose this service through ingress. The CronJob only triggers n8n; neither it nor the optimizer receives S3 credentials.

1. `POST /begin` with `{"run":"123"}` (a unique n8n execution ID, 1–80 letters, digits, `_` or `-`). `busy` means stop without processing. `active` includes `items`, one opaque `id` per missing preview. BGG URLs are treated as immutable. The publisher checks both the manifest profile and object existence before reusing a result.
2. For each item, `GET /source/<run>/<id>` returns original bytes, restricted to HTTPS `cf.geekdo-images.com` without redirects. Pass them through the shared Wishlist `/master` → `/preview` workflow. `POST /cover/<run>/<id>` with the binary preview. The publisher reads WebP dimensions without encoding. It stores one display derivative per source (fit inside 480×960), not the lossless master. The immutable key hashes the profile `wishlist-preview-v2` and the actual preview bytes. Bump `PROFILE` when changing the pipeline to invalidate old manifest entries.
3. `POST /finish/<run>` even for an empty work list. The service checks that all previews exist and the collection snapshot is current before replacing the manifest with one PUT. `complete` confirms publication. Failures before this PUT leave the previous manifest available; unreferenced immutable objects may remain. On error `POST /abort/<run>` or allow the idle lease to expire. Rerun with a fresh execution ID.

Run **one publisher process in one Recreate replica**. Its in-memory lease expires after 30 minutes without a successful action. A restart discards pending state; old requests cannot publish without the matching live lease (HTTP 409). Do not scale horizontally without distributed coordination.

## Release order

The production ConfigMap tracks the root client. The pending client lives in `rollout/covers/` and is exercised by `scripts/test_covers.py`. Publish to the registry and pin its digest in `homelab` following `docs/applications/boardgames/README.md`. Provision credentials, run the initial sync and verify the public manifest against `data/games.json` and sample WebP downloads before deploying the client. Then reconcile any intervening root changes with the staged client, promote its three files to the root, remove `rollout/covers/` and drop the staged path override in `scripts/test_covers.py` in one PR. Leave `kustomization.yaml` pointing at the root. The client deliberately has no public proxy fallback. A missing entry displays a placeholder until the next successful sync and page refresh. Keep the existing collection workflow and its JSON unchanged.

## Local checks

From `media/` in a Python 3.13 virtual environment:

```sh
pip install -r requirements.txt 'moto[s3]==5.2.7'
python -m unittest
```

The tests use a mocked S3 endpoint and synthetic images. They require no production credentials. To exercise the real Sharp pipeline as well, run a local Wishlist `services/image-optimizer/server.cjs` with its locked dependencies installed, then run `TEST_OPTIMIZER_PORT=8081 python -m unittest`. This optional test posts only to loopback.

## Offline end-to-end check

From the repository root, run `uv run --no-project --with pyyaml python scripts/verify_media.py ../homelab ../wishlist` with Docker Compose, Node and the matching GitOps and Wishlist checkouts. Use the `homelab` branch containing `scripts/n8n/boardgames` and the unmodified Wishlist optimizer (tested at `e1171ce7`). Set `FIXTURE_SUBNET` to an unused private /28 if necessary. Builds need registry access. The disposable internal network has no published ports, production tokens or external runtime dependencies. The fixture uses throwaway bucket credentials for both services, so it does not prove production IAM policy enforcement.

The check runs Wishlist's native master and preview tests, generates n8n workflows with production alert delivery omitted, and replaces only the BGG download with synthetic PNG bytes. It checks webhook authentication, preview dimensions, private RustFS, nginx GET and HEAD, an unchanged second run and a failed run with the optimizer stopped. The previous manifest must survive.
