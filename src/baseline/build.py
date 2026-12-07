"""CLI: fetch prices → build the report → write site/_data/baseline.json and site/assets/specs/*.json."""

from __future__ import annotations

import json
from pathlib import Path

import click
from dotenv import load_dotenv

from . import charts
from .config import ConfigError, load_config
from .fetch import FetchError, TiingoCache
from .pipeline import build_report

ROOT = Path(__file__).resolve().parents[2]


@click.group()
def cli():
    """Risk-level return baselines."""


@cli.command()
@click.option("--as-of", "as_of_arg", help="Month to report, YYYY-MM (default: most recent complete month in the data).")
@click.option("--offline", is_flag=True, help="Use cached data only; never call Tiingo.")
@click.option(
    "--config", "config_path", default=str(ROOT / "config" / "baseline.yaml"), show_default=True, type=click.Path(exists=True, dir_okay=False)
)
@click.option(
    "--site-dir",
    default=str(ROOT / "site"),
    show_default=True,
    type=click.Path(file_okay=False),
    help="Jekyll site to write data and chart specs into.",
)
def build(as_of_arg: str | None, offline: bool, config_path: str, site_dir: str):
    """Fetch prices, compute baselines and bands, write JSON + chart specs for the site."""
    load_dotenv(ROOT / ".env")
    try:
        cfg = load_config(Path(config_path))
    except ConfigError as e:
        raise click.ClickException(f"{config_path}: {e}") from None

    cache_dir = Path(cfg.data.cache_dir)
    cache = TiingoCache(cache_dir if cache_dir.is_absolute() else ROOT / cache_dir, cfg.data.start_date, cfg.data.max_cache_age_hours, offline)
    try:
        records = {t: cache.get(t) for t in cfg.tickers}
    except FetchError as e:
        raise click.ClickException(str(e)) from None
    for note in cache.notes:
        click.secho(f"  ! {note}", fg="yellow")
    source = "offline" if offline else "downloaded: " + (", ".join(cache.downloaded) or "none, cache fresh")
    click.echo(f"Data: {len(cfg.tickers)} tickers ({source})")

    try:
        report = build_report(cfg, records, as_of_arg)
    except ValueError as e:
        raise click.ClickException(str(e)) from None

    print_summary(report, applied_overrides=len(cfg.distribution_overrides))
    write_outputs(report, Path(site_dir))


def print_summary(report: dict, applied_overrides: int) -> None:
    click.echo(f"As of: {report['as_of']} (last trading day {report['as_of_date']})")
    if applied_overrides:
        click.echo(f"Applied {applied_overrides} distribution override(s) from config (estimates; see config comments).")

    click.echo()
    names = [m["name"] for m in report["bands"]["shown"]]
    click.echo(f"{'Period':<7}" + "".join(f"{'σ basis: ' + n:<44}" for n in names))
    for p in report["periods"]:
        cells = []
        for n in names:
            b = p["sigma_basis"][n]
            peers = f" × {b['n_peers']} peers" if n == "peer_dispersion" else ""
            cells.append(f"{b['n_windows']:>3} windows{peers}, {b['first_window_start']}–{b['last_window_end']}".ljust(44))
        click.echo(f"{p['key']:<7}" + "".join(cells))

    click.echo()
    click.echo("Blend vs. actual reference fund (blend − actual, percentage points; * = over validation.flag_gap_pp):")
    click.echo(f"{'':<8}" + "".join(f"{p['key']:>9}" for p in report["periods"]))
    for ref in report["periods"][0]["references"]:
        if ref["kind"] != "fund":
            continue
        cells = []
        for p in report["periods"]:
            v = next((x for x in p["validation"] if x["ticker"] == ref["ticker"]), None)
            cells.append(f"{v['gap_pp']:>+8.2f}{'*' if v['flag'] else ' '}" if v else f"{'n/a':>9}")
        click.echo(f"{ref['ticker']:<8}" + "".join(cells))

    click.echo()
    click.echo("Compare with Vanguard's published month-end returns (1y; 3y/5y/10y annualized, as Vanguard shows them):")
    for row in report["published_check"]:
        extra = f"   gaps vs published: {row['gap_pp']}" if "gap_pp" in row else ""
        click.echo(f"  {row['ticker']}: 1y {row['1y']}%  3y {row['3y']}%/yr  5y {row['5y']}%/yr  10y {row['10y']}%/yr{extra}")

    if report["warnings"]:
        click.echo()
        click.echo(f"Warnings ({len(report['warnings'])}):")
        for w in report["warnings"]:
            click.secho(f"  ! {w}", fg="yellow")


def write_outputs(report: dict, site: Path) -> None:
    data_path = site / "_data" / "baseline.json"
    specs = site / "assets" / "specs"
    data_path.parent.mkdir(parents=True, exist_ok=True)
    specs.mkdir(parents=True, exist_ok=True)
    data_path.write_text(json.dumps(report, indent=1))
    for old in specs.glob("*.json"):  # drop specs for periods no longer configured, so they don't get published
        old.unlink()
    for p in report["periods"]:
        (specs / f"{p['key']}.json").write_text(charts.period_chart(p, report).to_json(indent=None))
    click.echo()
    click.echo(f"Wrote {data_path} and {len(report['periods'])} chart specs.")
