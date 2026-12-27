import io
import json
import threading
import unittest
from unittest.mock import patch

import boto3
import requests
from moto import mock_aws
from PIL import Image

import media


@mock_aws
class Pipeline(unittest.TestCase):
    def setUp(self):
        self.bucket = boto3.resource("s3", region_name="us-east-1").Bucket("boardgames")
        self.bucket.create()
        self.url = "https://cf.geekdo-images.com/test.png"
        self.games = {"own": [{"image": self.url}], "wishlist": [], "preordered": []}
        buf = io.BytesIO()
        Image.new("RGBA", (450, 225)).save(buf, "PNG")
        self.raw = buf.getvalue()

    def manifest(self):
        return json.load(self.bucket.Object("manifest.json").get()["Body"])

    def test_sync_and_repair(self):
        with patch.object(media, "download", return_value=self.raw) as fetch:
            media.sync(self.bucket, self.games)
            variants = self.manifest()["covers"][self.url]
            self.assertEqual(
                [(v["width"], v["height"]) for v in variants], [(320, 160), (450, 225)]
            )
            media.sync(self.bucket, self.games)
            obj = self.bucket.Object(variants[0]["src"][8:])
            obj.delete()
            media.sync(self.bucket, self.games)
            self.assertEqual(
                Image.open(io.BytesIO(obj.get()["Body"].read())).format, "WEBP"
            )
            fetch.assert_called_once_with(self.url)

    def test_failure_retains_manifest(self):
        with patch.object(media, "download", return_value=self.raw):
            media.sync(self.bucket, self.games)
        before = self.manifest()
        self.games["own"].append({"image": "https://cf.geekdo-images.com.invalid/file"})
        with self.assertRaises(RuntimeError):
            media.sync(self.bucket, self.games)
        self.assertEqual(self.manifest(), before)

    def test_reader(self):
        with patch.object(media, "download", return_value=self.raw):
            media.sync(self.bucket, self.games)
        with media.ThreadingHTTPServer(("127.0.0.1", 0), media.Reader) as server:
            server.client = self.bucket.meta.client
            server.bucket_name = self.bucket.name
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                index = requests.get(base + "/images/manifest.json", timeout=3)
                self.assertEqual(index.headers["Cache-Control"], "no-cache")
                cover = requests.get(
                    base + index.json()["covers"][self.url][0]["src"], timeout=3
                )
                self.assertIn("immutable", cover.headers["Cache-Control"])
                self.assertEqual(Image.open(io.BytesIO(cover.content)).size, (320, 160))
                for path in (
                    "/images/originals/" + "a" * 64,
                    "/images/covers/not-an-image",
                ):
                    self.assertEqual(
                        requests.get(base + path, timeout=3).status_code, 404
                    )
            finally:
                server.shutdown()
