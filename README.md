# My Boardgames

[My Boardgames](https://www.antropophag.ru/) is a board game collection app running on **Socrat, a Kubernetes cluster**. GitHub Pages was the previous host. The `CNAME` file and static frontend assets do not describe the production architecture.

## Production (Socrat)

Argo CD's [boardgames-content](https://github.com/alchemmist/homelab/blob/main/deploy/boardgames/content.yaml) automatically reconciles `main`, including merged PRs and collection updates. Edit `index.html`, `main.js` and `styles.css` at the repository root. Only files listed in [kustomization.yaml](kustomization.yaml) ship through this channel; add new static files to the appropriate ConfigMap. Nginx reads directory mounts, so allow time for reconciliation and volume propagation. No separate deploy workflow or cluster credentials are needed for content changes.

Preview with `kubectl kustomize .`. After merging, compare the changed file with its HTTPS response, for example `curl -fsS https://www.antropophag.ru/main.js | diff - main.js` from the merged revision. Revert via Git to roll back. The [pending cover client](media/README.md) is not deployed.

The [collection workflow](.github/workflows/update-collection.yml) refreshes `data/games.json` from BoardGameGeek. Treat it as generated public input, not a database for user edits. Keep private user data separate from this export.

The `homelab` repository manages workloads and ingress. See `docs/applications/boardgames/README.md` there for the rollout procedure. The [API dev workflow](api/README.md) is separate from frontend delivery. Publishing a container image does not deploy the API to production.

## Multi-user collections on Socrat

The next release targets independent, invite-only collections with optional BGG import and private storage locations. The [private library preview](docs/library/README.md) includes desktop and mobile screenshots and an interactive local rehearsal. It is not deployed.

- [Accepted scope and privacy rules](docs/adr/0001-multi-user-collections.md)
- [Domain glossary](CONTEXT.md)
- [Proposed architecture, rollout and implementation issues](docs/architecture.md)
- [Proposed isolation and recovery requirements](docs/adr/0002-boardgames-isolation.md)
