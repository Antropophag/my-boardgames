# Boardgame covers

Build from the repository root with `docker build -t boardgames-media:local media/`. The same image runs two separate workloads. Supply `AWS_ENDPOINT_URL`, `AWS_DEFAULT_REGION`, `MEDIA_BUCKET`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` at runtime. Use a dedicated private bucket and separate credentials:

- `python /app/media.py sync /site/data/games.json` needs ListBucket plus GetObject and PutObject. Use one writer at a time. BGG original URLs are treated as immutable. The job downloads new originals only from `cf.geekdo-images.com` without redirects, writes resized variants, then replaces `manifest.json` in one PUT. On failure it exits nonzero and the previous manifest remains live. Fix the source or connectivity and retry; completed files are reused. Old files are not deleted.
- `python /app/media.py serve` listens on 8080 behind nginx. Grant GetObject only on `manifest.json` and `covers/*`. `/healthz` is process health, not a bucket check. Only `/images/manifest.json` and hashed WebP paths are served. Do not expose the bucket or the reader service directly.

## Release order

The production ConfigMap tracks the root client. The pending client lives in `rollout/covers/` and is exercised by `scripts/test_covers.py`. Publish to the registry and pin its digest in `homelab` following `docs/applications/boardgames/README.md`. Provision credentials, run the initial sync and verify the public manifest against `data/games.json` and sample WebP downloads before deploying the client. Then reconcile any intervening root changes with the staged client, promote its three files to the root, remove `rollout/covers/` and drop the staged path override in `scripts/test_covers.py` in one PR. Leave `kustomization.yaml` pointing at the root. The client deliberately has no public proxy fallback. A missing entry displays a placeholder until the next successful sync and page refresh. Keep the existing collection workflow and its JSON unchanged.

## Local checks

From `media/` in a Python 3.13 virtual environment:

```sh
pip install -r requirements.txt 'moto[s3]==5.2.7'
python -m unittest
```

The tests use a mocked S3 endpoint and synthetic images. They require no production credentials.
