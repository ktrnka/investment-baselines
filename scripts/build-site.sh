#!/usr/bin/env bash
# Build the report and render the site into docs/, which GitHub Pages serves from main (Settings → Pages → main, /docs).
#   scripts/build-site.sh            # fresh Tiingo data (cache refreshes at most every 24h)
#   scripts/build-site.sh --offline  # cached data only
# Then review `git status docs/` and commit. BASEURL is the path GitHub serves the site under (the repo name).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"

(cd "$root" && uv run baseline build "$@")
(cd "$root/site" && JEKYLL_ENV=production bundle exec jekyll build --quiet --baseurl "${BASEURL:-/investment-baselines}" --destination "$root/docs")
touch "$root/docs/.nojekyll"   # already rendered; GitHub shouldn't run Jekyll again

# Safety: the API key must never land in the committed site.
key="$(sed -n 's/^TIINGO_API_KEY=//p' "$root/.env" 2>/dev/null | tr -d "\"' \r" || true)"
if [ -n "$key" ] && grep -rqF "$key" "$root/docs"; then
  rm -rf "$root/docs"
  echo "ABORT: the Tiingo API key appeared in the rendered site; deleted docs/." >&2
  exit 1
fi
echo "Rendered site in docs/. Review with: git status docs/"
