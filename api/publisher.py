"""Private collection and publication boundary for the n8n image workflow."""

import hashlib
import hmac
import json
import os
import re
import threading
import time
from pathlib import Path

import boto3
import requests
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

PREFIX = "/internal/covers"
SECRETS = Path("/run/secrets/boardgames-media-writer")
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
        self.condition = {"IfNoneMatch": "*"}
        if MANIFEST in self.existing:
            obj = self.client.get_object(Bucket=self.bucket, Key=MANIFEST)
            with obj["Body"] as body:
                self.condition = {"IfMatch": obj["ETag"]}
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
                **self.condition,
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

    def execute(self, method, path, body):
        with self.lock:
            result = self.dispatch(method, path, body)
            if isinstance(result, bytes) or result["status"] != "busy":
                self.deadline = time.monotonic() + LEASE_SECONDS
            return result

    async def handle(self, request: Request):
        token = request.headers.get("X-Publisher-Token", "").encode()
        headers = {"Cache-Control": "no-store"}
        if not hmac.compare_digest(token, self.token):
            return Response(status_code=401, headers=headers)
        path = request.scope["path"].removeprefix(PREFIX)
        limit = MAX_BYTES if path.startswith("/cover/") else 1024
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                return Response(status_code=413, headers=headers)
            body.extend(chunk)
        try:
            result = await run_in_threadpool(
                self.execute, request.method, path, bytes(body)
            )
        except Conflict:
            return Response(status_code=409, headers=headers)
        except (ValueError, KeyError, TypeError, AttributeError):
            return Response(status_code=400, headers=headers)
        except ClientError as error:
            status = error.response["ResponseMetadata"]["HTTPStatusCode"]
            return Response(
                status_code=409 if status in (409, 412) else 502, headers=headers
            )
        except (OSError, BotoCoreError):
            return Response(status_code=502, headers=headers)
        if isinstance(result, bytes):
            return Response(
                result, media_type="application/octet-stream", headers=headers
            )
        return JSONResponse(result, headers=headers)

    def register(self, app: FastAPI):
        app.get(PREFIX + "/source/{run}/{item}")(self.handle)
        for path in ("/begin", "/cover/{run}/{item}", "/finish/{run}", "/abort/{run}"):
            app.post(PREFIX + path)(self.handle)


def configured_publisher():
    """Use only the dedicated writer mount, never ambient API or node credentials."""

    def secret(name):
        value = (SECRETS / name).read_text().strip()
        if not value:
            raise ValueError(f"Empty writer secret: {name}")
        return value

    client = boto3.client(
        "s3",
        aws_access_key_id=secret("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=secret("AWS_SECRET_ACCESS_KEY"),
        endpoint_url=os.environ["AWS_ENDPOINT_URL"],
        region_name=os.environ["AWS_DEFAULT_REGION"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=15,
            retries={"total_max_attempts": 3},
        ),
    )
    return Publisher(client, os.environ["MEDIA_BUCKET"], secret("PUBLISHER_TOKEN"))
