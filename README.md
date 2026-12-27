https://antropophag.ru

## Production (Socrat)

Argo CD's [boardgames-content](https://github.com/alchemmist/homelab/blob/main/deploy/boardgames/content.yaml) automatically reconciles `main`, including merged PRs and collection updates. Edit `index.html`, `main.js` and `styles.css` at the repository root. Only files listed in `kustomization.yaml` ship; add new static files to the appropriate ConfigMap. Nginx reads directory mounts, so allow time for reconciliation and volume propagation. No separate deploy workflow or cluster credentials are needed.

Preview with `kubectl kustomize .`. After merging, compare the changed file with its HTTPS response, for example `curl -fsS https://www.antropophag.ru/main.js | diff - main.js` from the merged revision. Revert via Git to roll back. The [pending cover client](media/README.md) is not deployed.

## Multi-user collections on Socrat

The next release targets independent, invite-only collections with optional BGG import and private storage locations. These are product decisions, not a description of deployed features.

- [Accepted scope and privacy rules](docs/adr/0001-multi-user-collections.md)
- [Domain glossary](CONTEXT.md)
- [Proposed architecture, rollout and implementation issues](docs/architecture.md)
