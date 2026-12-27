"""Serve covers or publish authenticated n8n results with separate S3 identities."""

import argparse
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

MANIFEST = "manifest.json"
PUBLIC = re.compile(
    r"/images/(manifest\.json|covers/[a-f0-9]{64}-[1-9][0-9]{0,2}\.webp)"
)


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
    commands.add_parser("publish")
    commands.add_parser("serve")
    args = parser.parse_args()
    config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        connect_timeout=3,
        read_timeout=15,
        retries={"total_max_attempts": 3},
    )
    client = boto3.client(
        "s3", endpoint_url=os.environ["AWS_ENDPOINT_URL"], config=config
    )
    bucket = os.environ["MEDIA_BUCKET"]
    if args.command == "publish":
        from publisher import run

        run(client, bucket, os.environ["PUBLISHER_TOKEN"])
    else:
        with ThreadingHTTPServer(("", 8080), Reader) as server:
            server.client = client
            server.bucket_name = bucket
            server.serve_forever()


if __name__ == "__main__":
    main()
