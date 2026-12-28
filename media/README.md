# Boardgame covers

Build the reader from the repository root with `docker build -t boardgames-media:local media/`. `python /app/media.py serve` listens on 8080 behind nginx. Supply `AWS_ENDPOINT_URL`, `AWS_DEFAULT_REGION`, `MEDIA_BUCKET`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` to the reader. Grant GetObject only on `manifest.json` and `covers/*` in the private boardgames bucket. `/healthz` is process health, not a bucket check. Only `/images/manifest.json` and hashed WebP paths are served. Do not expose the bucket or the reader service directly.

The scheduled trigger uses `requests` in this image with only the n8n webhook token. There is no `publish` command. The [existing FastAPI backend](../api/README.md#internal-cover-publication) now owns publication. It is disabled by default; the pending production backend is a prerequisite, not a reason to route production requests to dev.

## Publisher protocol

All operations below are relative to `/internal/covers` on the private API and require `X-Publisher-Token` stored in an n8n header credential. Never expose this prefix through ingress. Neither n8n, the trigger nor the optimizer receives S3 credentials. Request bodies are limited to 20 MiB for previews and 1 KiB for control operations.

1. `POST /begin` with `{"run":"123"}` (a unique n8n execution ID, 1–80 letters, digits, `_` or `-`). `busy` means stop without processing. `active` includes `items`, one opaque `id` per missing preview. BGG URLs are treated as immutable. The publisher checks both the manifest profile and object existence before reusing a result.
2. For each item, `GET /source/<run>/<id>` returns original bytes, restricted to HTTPS `cf.geekdo-images.com` without redirects. Pass them through the shared Wishlist `/master` → `/preview` workflow. `POST /cover/<run>/<id>` with the binary preview. The publisher reads WebP dimensions without encoding. It stores one display derivative per source (fit inside 480×960), not the lossless master. The immutable key hashes the profile `wishlist-preview-v2` and the actual preview bytes. Bump `PROFILE` when changing the pipeline to invalidate old manifest entries.
3. `POST /finish/<run>` even for an empty work list. The service checks that all previews exist and the collection snapshot is current before replacing the manifest with one PUT. `complete` confirms publication. Failures before this PUT leave the previous manifest available; unreferenced immutable objects may remain. On error `POST /abort/<run>` or allow the idle lease to expire. Rerun with a fresh execution ID.

Enable publication on **one API process in one Recreate replica** only. The in-memory lease expires after 30 minutes without a successful action. A restart discards pending state; old requests cannot publish without the matching live lease (HTTP 409). The manifest PUT uses the ETag from `/begin` (`If-Match`), or `If-None-Match: *` for creation. A stale conditional write returns 409. Never retry unconditionally. If a response is lost, inspect the manifest before starting a new run. Conditional writes are a final guard, not distributed lease coordination; do not scale out while enabled.

## Release order

The production ConfigMap tracks the root client. The pending client lives in `rollout/covers/` and is exercised by `scripts/test_covers.py`. Publish and pin the API and reader images separately in `homelab` following `docs/applications/boardgames/README.md`. Provision credentials, run the initial sync and verify the public manifest against `data/games.json` and sample WebP downloads before deploying the client. Then reconcile any intervening root changes with the staged client, promote its three files to the root, remove `rollout/covers/` and drop the staged path override in `scripts/test_covers.py` in one PR. Leave `kustomization.yaml` pointing at the root. The client deliberately has no public proxy fallback. A missing entry displays a placeholder until the next successful sync and page refresh. Keep the existing collection workflow and its JSON unchanged.

## Local checks

From `media/` in a Python 3.13 virtual environment:

```sh
pip install -r requirements.txt 'moto[s3]==5.2.7'
python -m unittest
```

The reader test uses a mocked S3 endpoint. For lease, credential, upload, conditional-write and optional native optimizer tests see [API checks](../api/README.md#internal-cover-publication).

## Offline end-to-end check

From the repository root, run `uv run --no-project --with pyyaml python scripts/verify_media.py ../homelab ../wishlist` with Docker Compose, Node and the matching GitOps and Wishlist checkouts. Use the `homelab` branch containing `scripts/n8n/boardgames` and the unmodified Wishlist optimizer (tested at `e1171ce7`). Set `FIXTURE_SUBNET` to an unused private /28 if necessary. Builds need registry access. The disposable internal network has no published ports, production tokens or external runtime dependencies. The fixture uses throwaway bucket credentials for both services, so it does not prove production IAM policy enforcement.

The check runs Wishlist's native master and preview tests, generates n8n workflows with production alert delivery omitted, and replaces only the BGG download with synthetic PNG bytes. It checks webhook authentication, preview dimensions, private RustFS, nginx GET and HEAD, an unchanged second run and a failed run with the optimizer stopped. The previous manifest must survive.
