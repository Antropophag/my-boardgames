import json
import threading
import unittest
from http.client import HTTPConnection

import boto3
from moto import mock_aws

import media


@mock_aws
class ReaderTest(unittest.TestCase):
    def test_only_immutable_covers_and_manifest_are_public(self):
        bucket = boto3.resource("s3", region_name="us-east-1").Bucket("boardgames")
        bucket.create()
        key = "covers/" + "a" * 64 + "-480.webp"
        manifest = {"covers": {"example": [{"src": "/images/" + key}]}}
        bucket.put_object(Key="manifest.json", Body=json.dumps(manifest).encode())
        bucket.put_object(Key=key, Body=b"preview")
        with media.ThreadingHTTPServer(("127.0.0.1", 0), media.Reader) as server:
            server.client = bucket.meta.client
            server.bucket_name = bucket.name
            threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
            ).start()
            try:
                client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                self.addCleanup(client.close)
                client.request("GET", "/images/manifest.json")
                index = client.getresponse()
                self.assertEqual(index.headers["Cache-Control"], "no-cache")
                self.assertEqual(json.load(index), manifest)
                client.request("GET", "/images/" + key)
                cover = client.getresponse()
                self.assertIn("immutable", cover.headers["Cache-Control"])
                self.assertEqual(cover.read(), b"preview")
                client.request("HEAD", "/images/" + key)
                self.assertEqual(client.getresponse().status, 200)
                for path in (
                    "/images/originals/" + "a" * 64,
                    "/images/covers/not-an-image",
                    "/begin",
                    "/internal/covers/begin",
                ):
                    client.request("GET", path)
                    self.assertEqual(client.getresponse().status, 404)
            finally:
                server.shutdown()
