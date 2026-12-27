"""Prepare private BGG originals and expose only published WebP paths."""

import argparse
import hashlib
import io
import json
import logging
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import boto3
import requests
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageOps

MAX_BYTES = 20 * 1024 * 1024
WIDTHS = (320, 640, 960)
MANIFEST = "manifest.json"
PUBLIC = re.compile(
    r"/images/(manifest\.json|covers/[a-f0-9]{64}-[1-9][0-9]{0,2}\.webp)"
)


def download(url):
    if not url.startswith("https://cf.geekdo-images.com/"):
        raise ValueError("Unexpected BGG origin")
    with requests.get(
        url, timeout=(5, 20), stream=True, allow_redirects=False
    ) as response:
        if response.status_code != 200:
            raise ValueError(f"BGG returned {response.status_code}")
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("Oversized original")
        return bytes(data)


def render(bucket, url, keys):
    original = "originals/" + hashlib.sha256(url.encode()).hexdigest()
    raw = (
        bucket.Object(original).get()["Body"].read()
        if original in keys
        else download(url)
    )
    digest = hashlib.sha256(b"webp-v1:" + raw).hexdigest()
    variants = []
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP", "GIF")) as source:
        if source.width * source.height > 32_000_000:
            raise ValueError("Oversized image dimensions")
        ImageOps.exif_transpose(source, in_place=True)
        image = source.convert("RGBA" if source.has_transparency_data else "RGB")
        if original not in keys:
            bucket.put_object(
                Key=original, Body=raw, ContentType=Image.MIME[source.format]
            )
        for width in sorted({min(w, image.width) for w in WIDTHS}):
            height = max(1, round(width * image.height / image.width))
            key = f"covers/{digest}-{width}.webp"
            if key not in keys:
                out = io.BytesIO()
                image.resize((width, height), Image.Resampling.LANCZOS).save(
                    out, "WEBP", quality=82
                )
                bucket.put_object(
                    Key=key, Body=out.getvalue(), ContentType="image/webp"
                )
                keys.add(key)
            variants.append({"src": "/images/" + key, "width": width, "height": height})
    return variants


def sync(bucket, games):
    urls = {
        game["image"]
        for group in ("own", "wishlist", "preordered")
        for game in games[group]
        if game.get("image")
    }
    if not urls:
        raise ValueError("Refusing to publish an empty collection")
    keys = {item.key for item in bucket.objects.all()}
    old = (
        json.load(bucket.Object(MANIFEST).get()["Body"])["covers"]
        if MANIFEST in keys
        else {}
    )
    covers = {}
    failed = 0
    for url in sorted(urls):
        variants = old.get(url)
        if variants and all(
            v["src"].removeprefix("/images/") in keys for v in variants
        ):
            covers[url] = variants
            continue
        try:
            covers[url] = render(bucket, url, keys)
        except (
            ValueError,
            OSError,
            Image.DecompressionBombError,
            ClientError,
            BotoCoreError,
        ) as error:
            logging.getLogger(__name__).error(
                "Cannot prepare original %s (%s)",
                hashlib.sha256(url.encode()).hexdigest(),
                type(error).__name__,
            )
            failed += 1
    if failed:
        raise RuntimeError(f"{failed} covers unavailable; retaining previous manifest")
    if covers != old:
        bucket.put_object(
            Key=MANIFEST,
            Body=json.dumps({"covers": covers}).encode(),
            ContentType="application/json",
        )
    print(f"{len(covers)} covers ready")


class Reader(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/healthz":
            self.send_response(204)
            self.end_headers()
            return
        match = PUBLIC.fullmatch(path)
        if not match:
            self.send_error(404)
            return
        key = match[1]
        try:
            obj = self.server.client.get_object(Bucket=self.server.bucket_name, Key=key)
            with obj["Body"] as body:
                data = body.read()
        except (ClientError, BotoCoreError, OSError) as exc:
            code = (
                exc.response["Error"]["Code"] if isinstance(exc, ClientError) else None
            )
            self.send_error(404 if code in ("NoSuchKey", "AccessDenied") else 502)
            return
        self.send_response(200)
        self.send_header(
            "Content-Type", "application/json" if key == MANIFEST else "image/webp"
        )
        self.send_header(
            "Cache-Control",
            "no-cache" if key == MANIFEST else "public, max-age=31536000, immutable",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(data)

    do_HEAD = do_GET


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("sync").add_argument("collection", type=Path)
    commands.add_parser("serve")
    args = parser.parse_args()
    config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        connect_timeout=3,
        read_timeout=15,
        retries={"total_max_attempts": 3},
    )
    bucket = boto3.resource(
        "s3", endpoint_url=os.environ["AWS_ENDPOINT_URL"], config=config
    ).Bucket(os.environ["MEDIA_BUCKET"])
    if args.command == "sync":
        sync(bucket, json.loads(args.collection.read_text()))
    else:
        with ThreadingHTTPServer(("", 8080), Reader) as server:
            server.client = bucket.meta.client
            server.bucket_name = bucket.name
            server.serve_forever()


if __name__ == "__main__":
    main()
