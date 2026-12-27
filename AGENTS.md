# Deployment context

Target the Socrat Kubernetes cluster, not GitHub Pages. Before choosing an architecture or storage model, read [README.md](README.md) and check the `boardgames` deployment in `homelab` for existing services and rollout constraints.

For frontend changes, check `boardgames-web` in [kustomization.yaml](kustomization.yaml) to identify the deployed client. During a staged rollout it can differ from the root files.
