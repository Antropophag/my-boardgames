#!/usr/bin/env bash
set -euo pipefail

[[ $IMAGE_DIGEST =~ ^sha256:[0-9a-f]{64}$ ]]
[[ $GITHUB_SHA =~ ^[0-9a-f]{40}$ ]]
[[ $(git rev-parse HEAD) == "$GITHUB_SHA" ]]
export GIT_AUTHOR_NAME='github-actions[bot]' GIT_COMMITTER_NAME='github-actions[bot]'
export GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
blob=$(printf '{"imageDigest":"%s","sourceCommit":"%s"}\n' "$IMAGE_DIGEST" "$GITHUB_SHA" | git hash-object -w --stdin)
tree=$(printf '100644 blob %s\trelease.json\n' "$blob" | git mktree)
for attempt in 1 2 3; do
  git fetch --no-tags origin
  git merge-base --is-ancestor "$GITHUB_SHA" origin/main
  if ! git diff --quiet "$GITHUB_SHA" origin/main -- api .github/workflows/api.yaml; then
    echo 'Superseded by a newer API change; skipping promotion.'
    exit 0
  fi
  parents=()
  if git show-ref --verify --quiet refs/remotes/origin/api-dev; then
    previous=$(git rev-parse origin/api-dev)
    if [[ $(git rev-parse "$previous^{tree}") == "$tree" ]]; then exit 0; fi
    parents=(-p "$previous")
  fi
  commit=$(git commit-tree "$tree" "${parents[@]}" -m "Promote API $GITHUB_SHA to dev")
  if git push origin "$commit:refs/heads/api-dev"; then exit 0; fi
  sleep "$attempt"
done
exit 1
