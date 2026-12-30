# Private library preview

[Desktop](desktop.png) · [Phone](mobile.png) — Chromium screenshots of synthetic entries from `scripts/library_ui.py`. No real accounts or private data.

From the repository root, install Playwright and its Chromium build in a Python environment:

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/library_ui.py --preview
```

The preview pauses on a populated collection. Use the browser to try moves, filters and edits. The script intercepts network traffic; changes are temporary. Close the preview when finished. Run without `--preview` for the repeatable desktop and phone checks. `--capture docs/library` refreshes these screenshots. These checks do not test Authentik, real devices or the production ingress.

## Deployment boundary

`rollout/library/` is deliberately absent from `boardgames-web`. Do not replace the public catalogue. When identity isolation and recovery have been accepted, serve just `index.html`, `library.js` and `library.css` at the root of a dedicated HTTPS origin matching `BOARDGAMES_ORIGIN`. Route only the private client API paths to the [authenticated service](../../api/README.md) on that origin. Keep probes, metrics and cover operations private. The OIDC callback sends the browser to `/` on success and `/#login-failed` on denial. Never log codes, cookies or invite bodies. The client accepts invitations by manual code entry, not URL parameters. Do not mount the preview fixture in a deployed client.
