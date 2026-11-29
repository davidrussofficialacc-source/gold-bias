#!/usr/bin/env bash
# Publish a built site folder to the `pages` branch (one commit, replaced each time).
# Does nothing if the folder wasn't built (e.g. the AI pass had nothing to add).
set -euo pipefail
dir="$1"
if [ ! -f "$dir/index.html" ]; then
  echo "nothing to publish in $dir"
  exit 0
fi
cd "$dir"
git init -q -b pages
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
git commit -q -m "update $(date -u +%Y-%m-%dT%H:%MZ)"
git push -q -f "https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" pages
