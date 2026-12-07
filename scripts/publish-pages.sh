#!/usr/bin/env bash
# Build the report locally and publish ONLY the rendered site to the gh-pages branch of the GitHub remote.
#
#   scripts/publish-pages.sh            # fresh Tiingo data (cache refreshes at most every 24h)
#   scripts/publish-pages.sh --offline  # cached data only
#
# Why this shape (docs/decisions.md, "Publishing"): the Tiingo key never leaves this machine, `main` never holds
# Tiingo-derived data, and gh-pages is force-pushed as a single commit so old copies of the data don't pile up.
# GitHub setup, once: Settings → Pages → "Deploy from a branch", branch gh-pages, folder / (root).
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
remote="${REMOTE:-origin}"
url="$(git -C "$root" remote get-url "$remote")" || { echo "No git remote '$remote'. Add one first: git remote add origin <url>" >&2; exit 1; }

# Project pages are served from /<repo>/; a <user>.github.io repo is served from /.
repo="$(basename "$url" .git)"
case "$repo" in *.github.io) baseurl="" ;; *) baseurl="/$repo" ;; esac

out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT

echo "== Building report data"
(cd "$root" && uv run baseline build "$@")

echo "== Rendering site (baseurl '$baseurl')"
(cd "$root/site" && JEKYLL_ENV=production bundle exec jekyll build --quiet --baseurl "$baseurl" --destination "$out/site")
touch "$out/site/.nojekyll"   # already rendered; tell GitHub not to run Jekyll again

# Safety: the API key must not appear anywhere in what gets published.
key="$(sed -n 's/^TIINGO_API_KEY=//p' "$root/.env" 2>/dev/null | tr -d "\"' \r" || true)"
if [ -n "$key" ] && grep -rqF "$key" "$out/site"; then
  echo "ABORT: the Tiingo API key appears in the rendered site." >&2
  exit 1
fi

echo "== Files to publish:"
(cd "$out/site" && find . -type f | sort | sed 's|^\./|  |')

name="$(git -C "$root" config user.name)"
email="$(git -C "$root" config user.email)"
read -r -p "Force-push these to $remote/gh-pages ($url) as $name <$email>? [y/N] " ok
[ "$ok" = "y" ] || { echo "Not published."; exit 0; }

cd "$out/site"
git init -q -b gh-pages
git -c user.name="$name" -c user.email="$email" add -A
git -c user.name="$name" -c user.email="$email" commit -q -m "Publish report ($(date -u +%Y-%m-%dT%H:%MZ))"
git push --force "$url" gh-pages
echo "Published. Pages URL: https://<user>.github.io$baseurl/ (it can take a minute to update)."
