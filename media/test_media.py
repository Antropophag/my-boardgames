import base64
import json
import os
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import boto3
import publisher
import requests
import waitress
from moto import mock_aws

import media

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
        server = waitress.create_server(self.app, host="127.0.0.1", port=0)
        self.base = f"http://127.0.0.1:{server.effective_port}"
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.addCleanup(server.task_dispatcher.shutdown)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.trigger.pull_trigger, server.close)

    def call(self, path, status=200, method="POST", **kwargs):
        response = requests.request(
            method,
            self.base + path,
            headers={"X-Publisher-Token": "test", "Connection": "close"},
            timeout=5,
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
        self.call(f"/cover/1/{item}", data=iter([preview]))
        self.assertEqual(self.call("/finish/1").json(), {"status": "complete"})
        return self.manifest()["covers"][self.url][0]

    def check_reader(self, variant, preview):
        with media.ThreadingHTTPServer(("127.0.0.1", 0), media.Reader) as server:
            server.client = self.bucket.meta.client
            server.bucket_name = self.bucket.name
            threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
            ).start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                index = requests.get(base + "/images/manifest.json", timeout=3)
                self.assertEqual(index.headers["Cache-Control"], "no-cache")
                self.assertEqual(index.json()["covers"][self.url], [variant])
                cover = requests.get(base + variant["src"], timeout=3)
                self.assertIn("immutable", cover.headers["Cache-Control"])
                self.assertEqual(cover.content, preview)
                self.assertEqual(
                    requests.head(base + variant["src"], timeout=3).status_code, 200
                )
                for path in (
                    "/images/originals/" + "a" * 64,
                    "/images/covers/not-an-image",
                    "/begin",
                ):
                    self.assertEqual(
                        requests.get(base + path, timeout=3).status_code, 404
                    )
            finally:
                server.shutdown()

    def test_auth_and_origin(self):
        self.assertEqual(
            requests.get(self.base + "/healthz", timeout=3).status_code, 204
        )
        for path in ("/begin", "/finish/1", "/abort/1", "/cover/1/id", "/source/1/id"):
            self.assertEqual(
                requests.post(self.base + path, timeout=3).status_code, 401
            )
        with patch.object(publisher.requests, "get") as get:
            with self.assertRaises(ValueError):
                publisher.download("https://cf.geekdo-images.com.invalid/file")
            get.assert_not_called()
            get.return_value.__enter__.return_value.status_code = 302
            with self.assertRaises(requests.RequestException):
                publisher.download(self.url)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_lease_fences_abandoned_and_aborted_runs(self):
        item = self.begin()["items"][0]["id"]
        self.assertEqual(self.begin("2"), {"status": "busy", "items": []})
        self.call(f"/cover/2/{item}", 409, data=PREVIEW)
        self.call("/abort/2", 409)
        self.call("/abort/1")
        self.assertEqual(self.begin("2")["status"], "active")
        self.app.deadline = 0
        self.assertEqual(self.begin("3")["status"], "active")
        self.call(f"/cover/2/{item}", 409, data=PREVIEW)
        self.call("/finish/2", 409)
        self.call("/abort/3")

    def test_profile_migration_rerun_and_repair(self):
        old = {"covers": {self.url: [{"src": "/images/covers/legacy.webp"}]}}
        self.bucket.put_object(Key="manifest.json", Body=json.dumps(old).encode())
        self.bucket.put_object(Key="covers/legacy.webp", Body=b"old")
        variant = self.publish()
        self.assertEqual((variant["width"], variant["height"]), (120, 60))
        self.assertRegex(variant["src"], r"^/images/covers/[0-9a-f]{64}-120\.webp$")
        self.check_reader(variant, PREVIEW)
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
        self.call(path, 400, data=PREVIEW[:-1])
        self.call("/finish/2", 409)
        self.call(path, data=PREVIEW)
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
        self.call(f"/cover/1/{item}", data=preview.content)
        self.call("/finish/1")
        variant = self.manifest()["covers"][self.url][0]
        self.assertEqual((variant["width"], variant["height"]), (480, 240))
        self.check_reader(variant, preview.content)
