# Decision log

Newest last. Each entry says what was decided and why. Entries later overridden are marked *Superseded* with a pointer; read those only for history.

## From the handoff (Keith + Claude chat)

- **2026-12-06: Use only public fund data; no client data in this tool.** Keeps it free of compliance/privacy concerns; the reviewer reads account numbers off their own systems.
- **2026-12-06: Baseline = LifeStrategy-style allocations; the reviewer works per account, not per household.** LifeStrategy is the most common, plain-vanilla advice at each stock/bond mix, and it has real funds to validate against.
- *Superseded by UI round 1 (3y/5y per year).* **2026-12-07: Returns are cumulative over the period, not annualized, for all periods including 3y/5y (may change).** Assumed to match the reviewer's performance reports; switchable with `returns.annualize_over_1y`.
- **2026-12-07: Risk mapping is linear 20→80 for now; real Nitrogen scores come later through a pluggable mapping.** No Nitrogen scores for the anchor portfolios yet; `risk_mapping.type: anchors` is ready for them.
- **2026-12-07: Bands are standard deviation × adjustable factor; "percent of baseline" was rejected.** Percent bands shrink to nothing near a zero baseline and flip when it's negative.
- **2026-12-07: Data source is Tiingo (free tier, personal key) for the demo; the license must be resolved before a hosted or business version.** Tiingo individual plans are personal/internal use only.
- **2026-12-07: v0 is a local Jekyll site; PDF by printing from the browser.** Cheapest path to something the reviewer can look at and print; hosting waits on the license.
- **2026-12-07: As-of date is end of month.** Matches the quarterly-review cadence and published fund returns.

## Made while building v0

- **2026-12-07: Use the Admiral mutual-fund tickers (VTSAX, VTIAX, VBTLX, VTABX), not the ETFs.** Tiingo covers all four (VTSAX from 2000-11, VTIAX 2010-11, VBTLX 2001-11, VTABX 2013-06). Their monthly returns match the ETF share classes (VTI, VXUS, BND, BNDX) to within 0.01pp on average; the largest single-month gaps (up to ~1.8pp, BND in 2008-12 and 2020-03/04) are ETF premium/discount noise that reverses the next month. NAV-based mutual fund prices avoid that noise. VTABX's 2013 start limits all σ estimates to 2013-07 onward.
- **2026-12-07: Compute total return from `close + divCash` (reinvested on the ex-date) instead of using `adjClose` directly.** It reproduces Tiingo's `adjClose` exactly for every ticker (checked on each build), and `divCash` includes capital-gain distributions (e.g. VSMGX's large 2024-12-30 distribution). Computing it ourselves lets us correct bad distribution records.
- **2026-12-07: Correct six bad Tiingo distribution records for VASIX/VSCGX/VSMGX (2017-12-28 and 2024-12-30) with NAV-implied estimates.** On those days the recorded `divCash` doesn't match the NAV drop: in Dec 2024 VSMGX would have "gained" 3.7% on a day stocks fell ~1%. Uncorrected, the 3y/5y LifeStrategy markers were off by several percentage points. The estimate is the NAV drop not explained by the same-day component-blend move; replace with Vanguard's published distributions when convenient. Only the reference markers are affected; the baseline uses component funds, which passed the same check. The build re-checks every distribution day and warns on new mismatches.
- **2026-12-07: Peer-dispersion σ is the root-mean-square of (peer − baseline), not the standard deviation around the mean difference.** The question is "how far from the baseline do reasonable portfolios land," so distance from zero is what matters. If, say, US-heavy peers beat the baseline in most windows, a mean-centered SD would understate that.
- **2026-12-07: The peer set is the same at every risk level and excludes only the baseline's own combination (60% US / 30% intl bonds), leaving 7 peers.** An earlier version dropped peers that coincided with the baseline at 100% stocks (bond-only variations), which made σ jump at risk 80.
- **2026-12-07: σ uses only months where all four component funds have data (2013-07 on), for every risk level.** Otherwise the all-stocks point would reach back to 2010 (no bond fund needed) and get a different, wider σ than its neighbors.
- *Partly superseded by UI round 1 (historical range off by default).* **2026-12-07: Show both band methods; peer dispersion is primary.** Peer dispersion answers "is this account unusual given the market it just went through?"; absolute is the literal "stddev from historical data" and is shown as a light gray band for comparison. Costs nothing extra to compute.
- **2026-12-07: Reference-fund blend gaps are flagged per period.** Tracking gaps grow with the period, so one threshold doesn't fit all. Since UI round 1: 1m 0.2, qtr 0.3, 12m 0.5, 3y/5y 0.3 per year (were 3y 1.0, 5y 1.5 cumulative).
- **2026-12-07: Charts: Vega-Lite 6 via Altair 6.3, vega@6.4.0 / vega-lite@6.4.1 / vega-embed@7.4.0 pinned from jsDelivr, SVG renderer.** Vega-Lite 6.4.1 matches the schema Altair emits; SVG prints crisply.

## Code review pass (2026-12-07)

- **2026-12-07: Split the build into `pipeline.py` (pure computation) and `build.py` (fetch, print, write).** The old 260-line `build()` couldn't be tested without the real repo paths and Tiingo data. Now the whole pipeline runs in tests on synthetic prices.
- **2026-12-07: Validate config at load with stdlib dataclasses; reject unknown keys.** A typo like `us_share_of_stock` used to be silently ignored. (pydantic would be shorter, but adding a dependency wasn't approved in that session; dataclasses are enough here.)
- **2026-12-07: All page and chart labels come from the report.** The legend said "60/40" and the page said the funds land at "32 / 44 / 56 / 68" as literals, which would have gone wrong silently with the first config change (the expected Nitrogen-score swap).
- **2026-12-07: `bands.show_both` → `bands.compare_with: [...]`, and the code handles any number of band methods.** The "other method" logic assumed exactly two and was duplicated in three places.
- **2026-12-07: Distribution overrides record the value Tiingo reported; the build warns if Tiingo's value changes.** Otherwise a fix upstream would leave our estimate quietly overriding correct data.
- **2026-12-07: Fetch politeness: after a 429, send no more requests that run; if a download fails and a cached copy exists, use it with a note.** No automatic retries, so a rate-limited run never makes things worse.
- **2026-12-07: CDN scripts pinned by explicit file path with SRI hashes; Liquid output escaped; tickers validated before becoming file paths.** Cheap hardening; the site is local-only, but the page should be safe to open regardless of what's in config/data.
- **2026-12-07: Vectorized the rolling-window math (numpy).** The build was ~14s, nearly all in ~2,500 pandas pipelines for σ; now ~3s. A test checks the vectorized version against the pandas reference.

## UI round 1 (2026-12-07): Keith's review + a simulated-advisor review

Keith's notes: too text-heavy; "cumulative" wasn't understood; wanted tickers at the all-stocks/all-bonds ends,
exact dates for short periods, plain names instead of "peer dispersion"/"absolute swing"/"2σ", definitions, and easy verification.
A subagent reviewed the page as an experienced advisor; treated as one simulated sample, not the reviewer's view.

- **2026-12-07: 3y/5y shown per year (annualized), with the total for the period alongside** (supersedes the cumulative-only decision).
  Morningstar, fact sheets and performance reports default to annualized; Keith chose this. Bands and checks use the per-year figure.
- **2026-12-07: Replace trailing 3 months with the last complete calendar quarter** (`last_quarter` period). The reviewer looks at the past quarter and the
  past month. At an as-of of Nov 2026 the quarter is Q3 (Jun 30 → Sep 30 close). No YTD for now.
- **2026-12-07: Plain names: "model portfolio", "normal range" (was peer dispersion), "historical range" (was absolute swing), "±2 std. dev.
  (about 95%)".** The historical range is off by default behind a checkbox (`?hist=1` turns it on); it dominated the charts and confused both readers.
- **2026-12-07: Every period shows its exact close-to-close dates.** "2026-11 through 2026-11" wasn't a date range.
- **2026-12-07: Ends of the line labeled with their recipes (e.g. "60% VTSAX + 40% VTIAX"), not proxy funds.** No single fund matches the
  blends exactly; Keith chose component tickers.
- **2026-12-07: Verification built into the page.** Each period has a "Check these numbers" section: every fund's start/end close price,
  distributions and total return with links to Morningstar/Vanguard, plus a worked example rebuilding the model from the four funds (and the
  rebalancing effect, shown rather than hidden). Methodology, Vanguard comparison, data corrections and build notes moved to a separate page.
- **2026-12-07: Definitions live in `site/_data/glossary.yml`;** terms on the page are dotted links that show the definition on hover and jump to
  the glossary on the methodology page. One source for both.
- **2026-12-07: Compliance-style wording up top:** "hypothetical index model portfolios for internal review, not for clients" and "risk scores are
  illustrative, not Nitrogen Risk Numbers." History since mid-2013 (no 2008) is stated next to the ranges.
- **2026-12-07: "Highlight a risk score" box.** Marks the score on every chart (normal range at that score as a dark bar, model value
  labeled) and adds a line above each table with that score's exact model return and ranges, since the tables only list every 5 points.
  Kept in the URL (`?risk=47`) so a bookmark or printout keeps it. Done in the browser from data already on the page; no account data
  is entered or stored anywhere but the URL.

## Review round 3 (2026-12-07): readability, interpretability, trust

- **2026-12-07: Each period states how closely the model tracked the real LifeStrategy funds** ("within 0.04 points this period"), linking to
  the full table. It's the strongest evidence the numbers are right, and it was buried on the methodology page.
- **2026-12-07: End-of-line recipes moved to the chart's bottom corners** (with a white halo) instead of next to the diamonds, where they
  collided with the VASGX label on some charts.
- **2026-12-07: A narrow normal range for bond-heavy portfolios is intended.** At risk 20 the 5-year range is about ±0.4%/yr. Keith:
  low risk should mean a lower standard deviation, so a conservative account outside a tight range is worth a look. No bond peers added.
- **2026-12-07: The baseline will be net of the advisory fee, once the rate is known.** The account's return is what the client sees after
  the fee, so the baseline should match. Not implemented yet: the rate is unknown, and a placeholder rate would make every number on the
  page wrong without it being obvious.
- Smaller: "Q3 2026" not "2026 Q3"; the model-vs-fund table says positive = model did better; correction amounts shown to 4 decimals;
  removed a duplicated sentence and fixed "gaps" wording in the historical-range description.

## Publishing (2026-12-07)

- **2026-12-07: Temporarily publish the site on GitHub Pages, public repo.** So the reviewer can open it without a local setup. This
  redistributes Tiingo-derived numbers, which the personal-use license doesn't cover; accepted as temporary until a license or another
  data source is sorted out. Pages are marked `noindex` to keep them out of search results.
- *Superseded by the next entry.* **2026-12-07: Build locally and force-push only the rendered site to `gh-pages` (`scripts/publish-pages.sh`).** The API key never leaves
  this machine, `main` never holds Tiingo data, and the force-push keeps just one copy of the data instead of a history of them.
  (Rejected: a GitHub Action, which would store the key on GitHub.)
- **2026-12-07: Instead, commit the rendered site to `docs/` on `main` (`scripts/build-site.sh`); Pages serves `main` /docs.** Keith: the
  gh-pages script was more setup than this needs. Publishing is now build, commit, push. Cost: each publish adds a copy of the
  Tiingo-derived numbers to `main`'s history. The raw cache stays ignored, and the key still never leaves this machine.
  `decisions.md` moved from `docs/` to the repo root, since GitHub only serves `/` or `/docs`.
- **2026-12-07: History squashed and docs scrubbed before the repo went public.** Removed personal details about the reviewer; commits use
  a GitHub noreply address.
