# CLAUDE.md: investment-baselines

Risk-level return baselines for a financial planner to sanity-check client accounts in quarterly reviews. The repo is public: no names or details about the planner, their firm or their tools beyond what the site shows. README.md: usage, current validation status, open questions. decisions.md: why each choice was made; add a dated entry for any new decision, and mark entries it supersedes.

## Ground rules
- **No client/account data**, ever. Public fund data only.
- Tiingo data is personal-use licensed: never commit the raw cache (`data/cache/`). The rendered site in `docs/` (Tiingo-derived numbers) is committed and served by GitHub Pages, temporarily, until a proper license or alternative is sorted out (see decisions.md). Don't edit `docs/` by hand: rebuild with `scripts/build-site.sh`.
- Tiingo free tier: 50 requests/hour. The cache refreshes each ticker at most every 24h; use `--offline` while iterating.

## Layout
| What | Where |
|---|---|
| All settings (funds, periods, k, peers, mapping, data fixes, links) | `config/baseline.yaml`, validated by `src/baseline/config.py` (unknown keys are errors) |
| CLI (`uv run baseline build`): fetch → report → print/write | `src/baseline/build.py` |
| The computation (pure: records + config → report dict) | `src/baseline/pipeline.py` |
| Tiingo client + cache (24h cache, stops after a 429) | `src/baseline/fetch.py` |
| Return math / portfolio weights and peers | `src/baseline/returns.py`, `src/baseline/portfolios.py` |
| Risk mapping / band method interfaces | `src/baseline/risk.py`, `src/baseline/bands.py` |
| Chart specs (Altair → Vega-Lite), incl. the `show_hist` / `risk_pick` signals the page sets | `src/baseline/charts.py` → `site/assets/specs/` |
| Jekyll pages (Liquid over `site/_data/baseline.json`) | `site/index.html` (report + page JS), `site/methodology.html` (checks, definitions), `site/assets/css/style.css`, `site/_includes/` (term, pct, money) |
| Definitions (hover text + glossary), hand-written | `site/_data/glossary.yml` |
| Rendered site, committed and served by GitHub Pages (never edit by hand) | `docs/`, from `scripts/build-site.sh` |

## Extending
- New band method: implement `BandMethod` in `bands.py`, register it in `make_methods` and `config.BAND_METHODS`; the site and charts pick it up from `report["bands"]["shown"]`.
- Report-wide return adjustment (the planned advisory fee): `_Calc.show` in `pipeline.py` is the one place every displayed return passes through.
- Labels on the page/charts come from the report, never hard-coded numbers, so config changes can't make them lie.
- Wording: plain advisor language ("model portfolio", "normal range", "per year"); define any new term in `glossary.yml` and link it with `{% include term.html id=... %}`. Internal names differ: normal range = `peer_dispersion`, historical range = `absolute`.
- Tests use synthetic Tiingo-shaped records (`tests/conftest.py`), never real Tiingo data.

## Gotchas
- Vega-Lite's version in `site/_config.yml` must match the schema Altair emits; upgrade both together (SRI recipe is in that file).
- Liquid can't apply filters inside a `for` tag: `assign` first.

## Checks before showing results
1. `uv run pytest`, then `uv run baseline build --offline` (drop `--offline` for fresh data) and read its output: history used per period, model-vs-LifeStrategy gaps (`*` = over threshold), warnings.
2. Look at the rendered page, including print preview. Serve with `cd site && bundle exec jekyll serve` (port 4000), then screenshot headless:
   `google-chrome --headless=new --hide-scrollbars --virtual-time-budget=9000 --window-size=900,9000 --screenshot=<scratch>/p.png "http://127.0.0.1:4000/?risk=47"`
   (charts need the virtual-time budget to render; crop tall shots before reading them).
