import base64
import json
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import boto3
import publisher
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

PREVIEW = base64.b64decode(
    "UklGRkIAAABXRUJQVlA4IDYAAABwBACdASp4ADwAPm02mUmkIyKhIQgAgA2JaQAACLUSrzW19OnTp06dOnTfAAD++5zAAAAAAAA="
)


def png():
    def chunk(name, body):
        data = name + body
        return struct.pack(">I", len(body)) + data + struct.pack(">I", zlib.crc32(data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 800, 400, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(400 * (1 + 800 * 3))))
        + chunk(b"IEND", b"")
    )


@mock_aws
class Pipeline(unittest.TestCase):
    def setUp(self):
        self.bucket = boto3.resource("s3", region_name="us-east-1").Bucket("boardgames")
        self.bucket.create()
        self.url = "https://cf.geekdo-images.com/test.png"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.collection = Path(directory.name) / "games.json"
        self.games = {"own": [{"image": self.url}], "wishlist": [], "preordered": []}
        self.collection.write_text(json.dumps(self.games))
        self.app = publisher.Publisher(
            self.bucket.meta.client, self.bucket.name, "test", self.collection
        )
        api = FastAPI(redirect_slashes=False)
        self.app.register(api)
        self.http = self.enterContext(TestClient(api))

    def call(self, path, status=200, method="POST", **kwargs):
        response = self.http.request(
            method,
            publisher.PREFIX + path,
            headers={"X-Publisher-Token": "test"},
            **kwargs,
        )
        self.assertEqual(response.status_code, status, path)
        return response

    def begin(self, run="1"):
        return self.call("/begin", json={"run": run}).json()

    def manifest(self):
        return json.load(self.bucket.Object("manifest.json").get()["Body"])

    def publish(self, preview=PREVIEW):
        item = self.begin()["items"][0]["id"]
        self.call(f"/cover/1/{item}", content=iter([preview]))
        self.assertEqual(self.call("/finish/1").json(), {"status": "complete"})
        return self.manifest()["covers"][self.url][0]

    def test_mount_is_required_even_with_ambient_credentials(self):
        with (
            patch.object(publisher, "SECRETS", self.collection.parent),
            patch.dict(
                os.environ,
                {"AWS_ACCESS_KEY_ID": "ambient", "AWS_SECRET_ACCESS_KEY": "ambient"},
            ),
            self.assertRaises(FileNotFoundError),
        ):
            publisher.configured_publisher()

    def test_auth_and_origin(self):
        self.assertEqual(self.http.post("/begin").status_code, 404)
        for path in ("/begin", "/finish/1", "/abort/1", "/cover/1/id"):
            self.assertEqual(self.http.post(publisher.PREFIX + path).status_code, 401)
        self.assertEqual(
            self.http.get(publisher.PREFIX + "/source/1/id").status_code, 401
        )
        with patch.object(publisher.requests, "get") as get:
            with self.assertRaises(ValueError):
                publisher.download("https://cf.geekdo-images.com.invalid/file")
            get.assert_not_called()
            get.return_value.__enter__.return_value.status_code = 302
            with self.assertRaises(requests.RequestException):
                publisher.download(self.url)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_concurrent_writer_cannot_replace_manifest(self):
        for run in ("1", "2"):
            with self.subTest(run=run):
                item = self.begin(run)["items"][0]["id"]
                self.call(f"/cover/{run}/{item}", content=PREVIEW)
                other = {"covers": {}, "revision": run}
                self.bucket.put_object(
                    Key="manifest.json", Body=json.dumps(other).encode()
                )
                self.call(f"/finish/{run}", 409)
                self.assertEqual(self.manifest(), other)
                self.call(f"/abort/{run}")

    def test_oversized_requests_are_rejected_before_publication(self):
        self.call("/begin", 413, content=b"x" * 1025)
        item = self.begin()["items"][0]["id"]
        with patch.object(publisher, "MAX_BYTES", len(PREVIEW)):
            self.call(f"/cover/1/{item}", 413, content=iter([PREVIEW, b"!"]))
        self.call("/finish/1", 409)
        self.assertEqual(self.app.keys(), set())

    def test_lease_fences_abandoned_and_aborted_runs(self):
        item = self.begin()["items"][0]["id"]
        self.assertEqual(self.begin("2"), {"status": "busy", "items": []})
        self.call(f"/cover/2/{item}", 409, content=PREVIEW)
        self.call("/abort/2", 409)
        self.call("/abort/1")
        self.assertEqual(self.begin("2")["status"], "active")
        self.app.deadline = 0
        self.assertEqual(self.begin("3")["status"], "active")
        self.call(f"/cover/2/{item}", 409, content=PREVIEW)
        self.call("/finish/2", 409)
        self.call("/abort/3")

    def test_profile_migration_rerun_and_repair(self):
        old = {"covers": {self.url: [{"src": "/images/covers/legacy.webp"}]}}
        self.bucket.put_object(Key="manifest.json", Body=json.dumps(old).encode())
        self.bucket.put_object(Key="covers/legacy.webp", Body=b"old")
        variant = self.publish()
        self.assertEqual((variant["width"], variant["height"]), (120, 60))
        self.assertRegex(variant["src"], r"^/images/covers/[0-9a-f]{64}-120\.webp$")
        self.assertEqual(
            self.bucket.Object(variant["src"][8:]).get()["Body"].read(), PREVIEW
        )
        with patch.object(self.app.client, "put_object") as put:
            self.assertEqual(self.begin("2")["items"], [])
            self.call("/finish/2")
            put.assert_not_called()
        self.bucket.Object(variant["src"].removeprefix("/images/")).delete()
        self.assertEqual(self.publish(), variant)

    def test_invalid_or_incomplete_batch_and_input_change_keep_manifest(self):
        self.publish()
        before = self.manifest()
        self.games["own"].append({"image": self.url + "2"})
        self.collection.write_text(json.dumps(self.games))
        items = self.begin("2")["items"]
        self.assertEqual(len(items), 1)
        path = "/cover/2/" + items[0]["id"]
        self.call(path, 400, content=PREVIEW[:-1])
        self.call("/finish/2", 409)
        self.call(path, content=PREVIEW)
        self.collection.write_text("{}")
        self.call("/finish/2", 409)
        self.assertEqual(self.manifest(), before)

    @unittest.skipUnless(
        os.environ.get("TEST_OPTIMIZER_PORT"), "No local Wishlist optimizer"
    )
    def test_real_wishlist_optimizer(self):
        base = f"http://127.0.0.1:{int(os.environ['TEST_OPTIMIZER_PORT'])}"
        item = self.begin()["items"][0]["id"]
        with patch.object(publisher, "download", return_value=png()) as fetch:
            original = self.call(f"/source/1/{item}", method="GET").content
            fetch.assert_called_once_with(self.url)
        master = requests.post(base + "/master", data=original, timeout=15)
        master.raise_for_status()
        self.assertEqual(master.content[8:16], b"WEBPVP8L")
        preview = requests.post(base + "/preview", data=master.content, timeout=15)
        preview.raise_for_status()
        self.call(f"/cover/1/{item}", content=preview.content)
        self.call("/finish/1")
        variant = self.manifest()["covers"][self.url][0]
        self.assertEqual((variant["width"], variant["height"]), (480, 240))
        self.assertEqual(
            self.bucket.Object(variant["src"][8:]).get()["Body"].read(), preview.content
        )
