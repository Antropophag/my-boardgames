"""Container-side assertions for verify_media.py. No production data or network."""

import os
import struct
import sys
import time
import zlib

import boto3
import publisher
import requests
import uvicorn
from botocore.exceptions import ClientError


def png(_url):
    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 960, 640, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\0\x80\xff" * 960) * 640))
        + chunk(b"IEND", b"")
    )


def check(stage):
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL"],
        aws_access_key_id=(publisher.SECRETS / "AWS_ACCESS_KEY_ID").read_text(),
        aws_secret_access_key=(publisher.SECRETS / "AWS_SECRET_ACCESS_KEY").read_text(),
    )
    hook = "http://n8n:5678/webhook/boardgames-covers"
    manifest = "http://web:8080/images/manifest.json"

    def trigger():
        return requests.post(
            hook,
            headers={"X-Boardgames-Token": os.environ["FIXTURE_TRIGGER"]},
            json={},
            timeout=100,
        )

    if stage == "initial":
        for _ in range(120):
            try:
                if (
                    requests.get("http://n8n:5678/healthz/readiness", timeout=2).ok
                    and requests.get("http://rustfs:9000/health", timeout=2).status_code
                    < 500
                ):
                    break
            except requests.RequestException:
                pass
            time.sleep(1)
        time.sleep(2)
        s3.create_bucket(Bucket="boardgames")
        api = "http://127.0.0.1:8080"
        assert requests.get(api + "/healthz", timeout=5).ok
        assert (
            requests.post(
                api + "/internal/covers/begin", json={}, timeout=5
            ).status_code
            == 401
        )
        probe = {"Bucket": "boardgames", "Key": "conditional-check"}
        etag = s3.put_object(**probe, Body=b"first", IfNoneMatch="*")["ETag"]
        s3.put_object(**probe, Body=b"second", IfMatch=etag)
        for condition in ({"IfNoneMatch": "*"}, {"IfMatch": etag}):
            try:
                s3.put_object(**probe, Body=b"stale", **condition)
            except ClientError as error:
                assert error.response["ResponseMetadata"]["HTTPStatusCode"] == 412
            else:
                raise AssertionError("RustFS accepted a stale conditional write")
        for _ in range(60):
            status = requests.post(hook, json={}, timeout=5).status_code
            if status in (401, 403):
                break
            time.sleep(1)
        assert status in (401, 403), status
        response = trigger()
        assert response.ok and response.json()["status"] == "complete", (
            response.status_code
        )
    before = requests.get(manifest, timeout=10)
    before.raise_for_status()
    entry = before.json()["covers"]["https://cf.geekdo-images.com/a.png"][0]
    assert (entry["width"], entry["height"]) == (480, 320)
    url = "http://web:8080" + entry["src"]
    cover = requests.get(url, timeout=10)
    assert (
        cover.ok
        and cover.content[8:12] == b"WEBP"
        and "immutable" in cover.headers["Cache-Control"]
    )
    assert (
        requests.head(url, timeout=10).status_code
        == requests.head(manifest, timeout=10).status_code
        == 200
    )
    assert (
        requests.get(
            "http://rustfs:9000/boardgames/" + entry["src"][8:], timeout=5
        ).status_code
        == 403
    )
    assert (
        requests.get("http://web:8080/images/originals/secret", timeout=5).status_code
        == 404
    )
    keys = s3.list_objects_v2(Bucket="boardgames")["Contents"]
    response = trigger()
    if stage == "initial":
        assert response.ok and response.json()["status"] == "complete"
        assert keys == s3.list_objects_v2(Bucket="boardgames")["Contents"]
    else:
        assert not response.ok
    assert requests.get(manifest, timeout=10).content == before.content
    print(stage, "passed")


if __name__ == "__main__":
    if sys.argv[1] == "api":
        publisher.download = png
        uvicorn.run(
            "main:app", host="0.0.0.0", port=8080, access_log=False, proxy_headers=False
        )
    else:
        check(sys.argv[1])
