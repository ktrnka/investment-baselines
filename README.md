# Investment baselines

For a quarterly account review: given an account's risk score, what did a plain-vanilla index portfolio at that risk level return over the same dates, and what's a normal range around it? Public fund data only: you read the account's score and return off your own systems and compare. **No client data goes in.**

One chart and table per period (last month, last calendar quarter, last 12 months, last 3 and 5 years per year), plus a methodology page with checks against the real Vanguard funds and definitions.

## Quick start

```bash
cp .env.example .env          # add your TIINGO_API_KEY
uv sync
uv run baseline build         # latest complete month; or --as-of 2026-09, --offline
cd site && bundle install && bundle exec jekyll serve   # http://localhost:4000
```

- Print to PDF from the browser: each period gets its own page.
- "Highlight a risk score" marks that score on every chart and gives its exact numbers. The URL keeps it (`?risk=47`), and the historical-range checkbox (`?hist=1`), so bookmarks and printouts do too.
- The build prints its checks (history used, model vs. LifeStrategy funds, our numbers in Vanguard's published format) and writes `site/_data/baseline.json` and `site/assets/specs/<period>.json`. Both are Tiingo-derived and git-ignored.
- Publish to GitHub Pages: `scripts/publish-pages.sh` (builds locally, force-pushes only the rendered site to the `gh-pages` branch).
- Tests: `uv run pytest` (synthetic data, no network, ~20s). Lint: `uv run ruff check src tests`.

## How it works

- **Model portfolio** at stock share *s*: stocks 60/40 US/international (VTSAX/VTIAX), bonds 70/30 US/international (VBTLX/VTABX), rebalanced monthly. Total return, net of fund expenses, before any advisory fee.
- **Risk score → stock share**: a straight line, 20 = all bonds, 80 = all stocks. **Placeholder** until we have Nitrogen scores; then switch `risk_mapping.type` to `anchors`.
- **Normal range** = model ± 2 std. dev. of how far other index mixes at the same stock share (US/international splits, with or without international bonds) landed from the model, over every past window of the same length since mid-2013.
- **Historical range** (off by default, checkbox): ± 2 std. dev. of the model's own past returns. Much wider.
- **Reference markers**: the four LifeStrategy funds (VASIX, VSCGX, VSMGX, VASGX) and the 100% bonds / 100% stocks ends of the line.

Settings: `config/baseline.yaml`. Why each choice was made: `docs/decisions.md`.

## Validation status (as-of 2026-11)

- Model vs. the actual LifeStrategy funds: within 0.1 percentage points for every fund and period (3y/5y per year).
- Return math: unit tests for compounding, month-end selection, partial months, missing history, distributions, splits.
- Tiingo data: our total return reproduces Tiingo's `adjClose`; six bad LifeStrategy distribution records are replaced with estimates (config `distribution_overrides`).

## Open questions

- **Advisory fee rate.** Decided: show the model net of the advisory fee. Unknown: the rate. Once known, it's one setting applied in `_Calc.show` (`pipeline.py`), and the methodology page's "compare gross of the advisory fee" advice flips to net.
- Real Nitrogen scores for the four LifeStrategy funds and the two ends of the line.
- Is the normal range (model vs. other index mixes) what the reviewer means by "normal"?
- How many standard deviations wide should each period's range be? (2 everywhere, about 95%.)
- Vanguard's published returns aren't entered yet (`validation.published_returns`), so the Vanguard check has no gap column.
- The Morningstar links are unverified (Morningstar blocks automated requests); the Vanguard links work.
- **Tiingo license.** Individual plans are personal/internal use only. `data/cache/` and build outputs stay out of `main`; the site is on GitHub Pages temporarily, which a Tiingo license (or another data source) should replace.
