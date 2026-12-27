"""Private collection and publication boundary for the n8n image workflow."""

import hashlib
import hmac
import json
import re
import threading
import time
from http import HTTPStatus
from pathlib import Path

import requests
import waitress
from botocore.exceptions import BotoCoreError, ClientError

MAX_BYTES = 20 * 1024 * 1024
LEASE_SECONDS = 30 * 60
PROFILE = "wishlist-preview-v2"
MANIFEST = "manifest.json"
ORIGIN = "https://cf.geekdo-images.com/"
RUN = r"[a-zA-Z0-9_-]{1,80}"


def download(url):
    if not url.startswith(ORIGIN):
        raise ValueError("Invalid BGG origin")
    with requests.get(
        url, timeout=(5, 20), stream=True, allow_redirects=False
    ) as response:
        if response.status_code != 200:
            raise requests.RequestException("BGG original unavailable")
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("Oversized original")
        return bytes(data)


def webp_size(data):
    """Read the WebP canvas, including transparent and animated Sharp output."""

    def number(field):
        return int.from_bytes(field, "little")

    if (
        len(data) < 30
        or data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
        or number(data[4:8]) != len(data) - 8
    ):
        raise ValueError("Not a complete WebP container")
    offset = 12
    canvas = None
    frame = None
    while offset < len(data):
        kind = data[offset : offset + 4]
        size = number(data[offset + 4 : offset + 8])
        header = data[offset + 8 : offset + 18]
        offset += 8 + size + size % 2
        if offset > len(data):
            raise ValueError("Truncated WebP chunk")
        if kind == b"VP8X" and size == 10:
            canvas = (1 + number(header[4:7]), 1 + number(header[7:10]))
        elif kind == b"VP8 " and size > 10 and header[3:6] == b"\x9d\x01\x2a":
            frame = (number(header[6:8]) & 16383, number(header[8:10]) & 16383)
        elif kind == b"VP8L" and size > 5 and header[0] == 47:
            packed = number(header[1:5])
            frame = (1 + (packed & 16383), 1 + ((packed >> 14) & 16383))
        elif kind == b"ANMF" and size > 24:
            frame = canvas
    if (
        not frame
        or (canvas and frame != canvas)
        or not (0 < frame[0] <= 480 and 0 < frame[1] <= 960)
    ):
        raise ValueError("Expected a Wishlist preview")
    return frame


class Conflict(Exception):
    """Stale execution, incomplete batch or changed input."""


class Publisher:
    """One Recreate replica serializes workflow actions, including final publication."""

    def __init__(self, client, bucket, token, collection=Path("/site/data/games.json")):
        if not token:
            raise ValueError("Missing publisher token")
        self.client = client
        self.bucket = bucket
        self.token = token.encode()
        self.collection = collection
        self.lock = threading.Lock()
        self.owner = None
        self.deadline = 0

    def keys(self):
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket
        )
        return {item["Key"] for page in pages for item in page.get("Contents", [])}

    def begin(self, run):
        if not isinstance(run, str) or not re.fullmatch(RUN, run):
            raise ValueError("Invalid execution ID")
        if self.owner:
            return {"status": "busy", "items": []}
        self.snapshot = self.collection.read_bytes()
        games = json.loads(self.snapshot)
        urls = {
            game["image"]
            for group in ("own", "wishlist", "preordered")
            for game in games[group]
            if game.get("image")
        }
        if not urls or not all(url.startswith(ORIGIN) for url in urls):
            raise ValueError("Invalid collection")
        self.existing = self.keys()
        self.previous = {}
        if MANIFEST in self.existing:
            obj = self.client.get_object(Bucket=self.bucket, Key=MANIFEST)
            with obj["Body"] as body:
                self.previous = json.load(body)
        cached = (
            self.previous.get("covers", {})
            if self.previous.get("profile") == PROFILE
            else {}
        )
        self.covers = {}
        self.pending = {}
        for url in sorted(urls):
            variants = cached.get(url)
            if variants and all(
                v["src"].removeprefix("/images/") in self.existing for v in variants
            ):
                self.covers[url] = variants
            else:
                self.pending[hashlib.sha256(url.encode()).hexdigest()] = url
        self.owner = run
        return {"status": "active", "items": [{"id": key} for key in self.pending]}

    def store(self, item, data):
        width, height = webp_size(data)
        digest = hashlib.sha256(PROFILE.encode() + b":" + data).hexdigest()
        key = f"covers/{digest}-{width}.webp"
        if key not in self.existing:
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType="image/webp"
            )
            self.existing.add(key)
        url = self.pending.pop(item)
        self.covers[url] = [{"src": "/images/" + key, "width": width, "height": height}]
        return {"status": "stored"}

    def finish(self):
        if self.pending:
            raise Conflict
        keys = self.keys()
        if any(
            v["src"].removeprefix("/images/") not in keys
            for variants in self.covers.values()
            for v in variants
        ):
            raise Conflict
        manifest = {"profile": PROFILE, "covers": self.covers}
        if self.collection.read_bytes() != self.snapshot:
            raise Conflict
        if manifest != self.previous:
            self.client.put_object(
                Bucket=self.bucket,
                Key=MANIFEST,
                Body=json.dumps(manifest).encode(),
                ContentType="application/json",
            )
        self.owner = None
        return {"status": "complete"}

    def dispatch(self, method, path, body):
        if time.monotonic() >= self.deadline:
            self.owner = None
        if method == "POST" and path == "/begin":
            return self.begin(json.loads(body)["run"])
        match = re.fullmatch(
            rf"/(source|cover|finish|abort)/({RUN})(?:/([0-9a-f]{{64}}))?", path
        )
        if not match:
            raise ValueError("Unknown operation")
        action, run, item = match.groups()
        if run != self.owner or (item and item not in self.pending):
            raise Conflict
        if method == "GET" and action == "source" and item:
            return download(self.pending[item])
        if method == "POST":
            if action == "cover" and item:
                return self.store(item, body)
            if action == "finish" and not item:
                return self.finish()
            if action == "abort" and not item:
                self.owner = None
                return {"status": "aborted"}
        raise ValueError("Invalid operation")

    def __call__(self, environ, respond):
        method = environ["REQUEST_METHOD"]
        path = environ["PATH_INFO"]
        token = environ.get("HTTP_X_PUBLISHER_TOKEN", "").encode()
        status = HTTPStatus.OK
        result = None
        if path == "/healthz" and method == "GET":
            status = HTTPStatus.NO_CONTENT
        elif not hmac.compare_digest(token, self.token):
            status = HTTPStatus.UNAUTHORIZED
        else:
            try:
                body = environ["wsgi.input"].read()
                with self.lock:
                    result = self.dispatch(method, path, body)
                    if isinstance(result, bytes) or result["status"] != "busy":
                        self.deadline = time.monotonic() + LEASE_SECONDS
            except Conflict:
                status = HTTPStatus.CONFLICT
            except (ValueError, KeyError, TypeError, AttributeError):
                status = HTTPStatus.BAD_REQUEST
            except (OSError, ClientError, BotoCoreError):
                status = HTTPStatus.BAD_GATEWAY
        if isinstance(result, bytes):
            payload = result
            content_type = "application/octet-stream"
        else:
            payload = json.dumps(result).encode() if result else b""
            content_type = "application/json"
        respond(
            f"{status.value} {status.phrase}",
            [("Content-Type", content_type), ("Cache-Control", "no-store")],
        )
        return [payload]


def run(client, bucket, token):
    waitress.serve(
        Publisher(client, bucket, token),
        host="0.0.0.0",
        port=8080,
        inbuf_overflow=MAX_BYTES + 1,
        max_request_body_size=MAX_BYTES,
        outbuf_overflow=MAX_BYTES + 1,
    )
