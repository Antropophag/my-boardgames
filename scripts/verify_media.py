"""Exercise the candidate media stack in a disposable, offline Docker network."""

import argparse
import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("homelab", type=Path)
    parser.add_argument("wishlist", type=Path)
    args = parser.parse_args()
    home = args.homelab.resolve()
    sharp = args.wishlist.resolve() / "services/image-optimizer"
    workflows = json.loads(
        subprocess.check_output(["node", home / "scripts/n8n/boardgames/workflows.cjs"])
    )
    nginx = next(yaml.safe_load_all((home / "deploy/boardgames/web.yaml").read_text()))[
        "data"
    ]["default.conf"]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        project = "cover-test-" + secrets.token_hex(4)
        compose = ["docker", "compose", "-p", project, "-f", str(work / "stack.json")]
        trigger, publisher, password = (secrets.token_hex(24) for _ in range(3))
        credentials = [
            {
                "id": "boardgames" + kind,
                "name": "Boardgames " + kind.lower(),
                "type": "httpHeaderAuth",
                "data": {"name": name, "value": value},
            }
            for kind, name, value in [
                ("Trigger", "X-Boardgames-Token", trigger),
                ("Publisher", "X-Publisher-Token", publisher),
            ]
        ]
        for flow in workflows:
            flow["settings"].pop("errorWorkflow", None)
        (work / "flows.json").write_text(json.dumps(workflows))
        (work / "credentials.json").write_text(json.dumps(credentials))
        (work / "default.conf").write_text(nginx)
        (work / "games.json").write_text(
            json.dumps(
                {
                    "own": [{"image": "https://cf.geekdo-images.com/a.png"}],
                    "preordered": [],
                    "wishlist": [],
                }
            )
        )
        (work / "Dockerfile").write_text(
            'FROM node:24-alpine\nWORKDIR /app\nCOPY package*.json ./\nRUN npm ci\nCOPY *.cjs ./\nRUN node --test test.cjs\nCMD ["node", "server.cjs"]\n'
        )
        storage = {
            "AWS_ACCESS_KEY_ID": "fixtureuser",
            "AWS_SECRET_ACCESS_KEY": password,
            "AWS_DEFAULT_REGION": "us-east-1",
            "MEDIA_BUCKET": "boardgames",
            "AWS_ENDPOINT_URL": "http://rustfs:9000",
        }
        writer = work / "writer"
        writer.mkdir()
        for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
            (writer / name).write_text(storage[name])
        (writer / "PUBLISHER_TOKEN").write_text(publisher)
        app = {"build": str(ROOT / "media"), "environment": storage}
        services = {
            "rustfs": {
                "image": "rustfs/rustfs:1.0.4",
                "environment": {
                    "RUSTFS_ACCESS_KEY": "fixtureuser",
                    "RUSTFS_SECRET_KEY": password,
                    "RUSTFS_VOLUMES": "/data",
                },
                "tmpfs": ["/data:mode=1777"],
            },
            "optimizer": {
                "build": {
                    "context": str(sharp),
                    "dockerfile": str(work / "Dockerfile"),
                },
                "networks": {
                    "default": {
                        "aliases": [
                            "wishlist-image-optimizer.wishlist.svc.cluster.local"
                        ]
                    }
                },
            },
            "boardgames-media": app,
            "api": {
                "build": str(ROOT / "api"),
                "environment": {
                    "DATABASE_URL": "postgresql+psycopg://unused@localhost/unused",
                    "BOARDGAMES_COVERS_ENABLED": "true",
                    "AWS_ENDPOINT_URL": storage["AWS_ENDPOINT_URL"],
                    "AWS_DEFAULT_REGION": storage["AWS_DEFAULT_REGION"],
                    "MEDIA_BUCKET": storage["MEDIA_BUCKET"],
                },
                "volumes": [
                    f"{writer}:/run/secrets/boardgames-media-writer:ro",
                    f"{work}/games.json:/site/data/games.json:ro",
                    f"{ROOT}/scripts/media_fixture.py:/app/media_fixture.py:ro",
                ],
                "command": ["python", "media_fixture.py", "api"],
                "networks": {
                    "default": {
                        "aliases": ["boardgames-api.boardgames.svc.cluster.local"]
                    }
                },
            },
            "web": {
                "image": "nginxinc/nginx-unprivileged:stable-alpine",
                "volumes": [f"{work}/default.conf:/etc/nginx/conf.d/default.conf:ro"],
                "depends_on": ["boardgames-media"],
            },
            "n8n": {
                "image": "n8nio/n8n:2.6.4",
                "environment": {
                    "N8N_DIAGNOSTICS_ENABLED": "false",
                    "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
                    "N8N_PERSONALIZATION_ENABLED": "false",
                    "N8N_SSRF_PROTECTION_ENABLED": "false",
                },
                "volumes": [
                    f"{work}/flows.json:/tmp/flows.json:ro",
                    f"{work}/credentials.json:/tmp/credentials.json:ro",
                ],
                "entrypoint": ["sh", "-ec"],
                "command": [
                    "n8n import:credentials --input=/tmp/credentials.json && n8n import:workflow --input=/tmp/flows.json && "
                    + "".join(
                        "n8n publish:workflow --id=" + flow["id"] + " && "
                        for flow in workflows
                    )
                    + "exec n8n start"
                ],
            },
        }
        (work / "stack.json").write_text(
            json.dumps(
                {
                    "services": services,
                    "networks": {
                        "default": {
                            "internal": True,
                            "ipam": {
                                "config": [
                                    {
                                        "subnet": os.environ.get(
                                            "FIXTURE_SUBNET", "10.244.248.0/28"
                                        )
                                    }
                                ]
                            },
                        }
                    },
                }
            )
        )
        try:
            subprocess.run([*compose, "up", "-d", "--build"], check=True)
            for stage in ["initial", "failure"]:
                if stage == "failure":
                    subprocess.run([*compose, "stop", "optimizer"], check=True)
                    games = work / "games.json"
                    games.write_text(games.read_text().replace("a.png", "b.png"))
                subprocess.run(
                    [
                        *compose,
                        "exec",
                        "-T",
                        "-e",
                        "FIXTURE_TRIGGER",
                        "api",
                        "python",
                        "media_fixture.py",
                        stage,
                    ],
                    env={**os.environ, "FIXTURE_TRIGGER": trigger},
                    check=True,
                )
        except subprocess.CalledProcessError:
            subprocess.run(
                [*compose, "logs", "--tail", "25", "n8n", "web", "api", "rustfs"],
                check=False,
            )
            raise
        finally:
            subprocess.run([*compose, "down", "-v", "--rmi", "local"], check=True)


if __name__ == "__main__":
    main()
