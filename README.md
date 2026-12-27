# My Boardgames

[My Boardgames](https://www.antropophag.ru/) is a board game collection app running on **Socrat, a Kubernetes cluster**. GitHub Pages was the previous host. The `CNAME` file and static frontend assets do not describe the production architecture.

## How production works

- Argo CD syncs this repository’s `main` branch through `boardgames-content`. [Kustomize](kustomization.yaml) selects the frontend files and collection data that nginx serves from ConfigMaps in the `boardgames` namespace.
- The [collection workflow](.github/workflows/update-collection.yml) refreshes `data/games.json` from BoardGameGeek. Treat it as generated input, not a database for user edits.
- The [media service](media/README.md) provides cover processing and delivery backed by object storage. Its release is coordinated with the frontend.
- The `homelab` repository manages cluster workloads and ingress. See `docs/applications/boardgames/README.md` there for the rollout procedure.

## Developing new features

Design for Socrat. Features that need shared or persistent user data can use backend services and durable storage in the cluster. Verify what is already deployed in `homelab` before choosing dependencies. Keep private user data separate from the public collection export.
