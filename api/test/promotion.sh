#!/usr/bin/env bash
set -euo pipefail
script=$(cd "$(dirname "$0")/.." && pwd)/promote.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git init -q --bare -b main "$work/remote"
git init -q -b main "$work/source"
cd "$work/source"
git config user.name Fixture
git config user.email fixture@example.invalid
git remote add origin "$work/remote"
mkdir api
echo original > api/version
git add api
git commit -qm first
git push -q origin main
GITHUB_SHA=$(git rev-parse HEAD)
IMAGE_DIGEST=sha256:$(printf 'a%.0s' {1..64})
export GITHUB_SHA IMAGE_DIGEST
if IMAGE_DIGEST=latest bash "$script"; then exit 1; fi
bash "$script"
git fetch -q origin
first=$(git rev-parse origin/api-stage)
[[ $(git ls-tree --name-only "$first") == release.json ]]
[[ $(git show "$first:release.json") == "{\"imageDigest\":\"$IMAGE_DIGEST\",\"sourceCommit\":\"$GITHUB_SHA\"}" ]]
bash "$script"
[[ $(git rev-parse origin/api-stage) == "$first" ]]
echo next > api/version
git commit -qam second
second=$(git rev-parse HEAD)
touch catalogue
git add catalogue
git commit -qm catalogue
git push -q origin main
git checkout -q --detach "$second"
IMAGE_DIGEST=sha256:$(printf 'b%.0s' {1..64})
GITHUB_SHA=$second bash "$script"
git fetch -q origin
[[ $(git rev-parse origin/api-stage^) == "$first" ]]
git checkout -q --detach "$GITHUB_SHA"
bash "$script"
git fetch -q origin
[[ $(git show origin/api-stage:release.json) == *"$second"* ]]
