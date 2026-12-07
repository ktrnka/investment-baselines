"""End-to-end: synthetic prices + config → report, chart specs, and the CLI writing files."""

from __future__ import annotations

import json

import pytest
import yaml
from click.testing import CliRunner

from baseline.build import cli
from baseline.charts import period_chart
from baseline.config import parse_config
from baseline.pipeline import build_report, resolve_period


def test_report_shape_and_invariants(raw_config, records):
    cfg = parse_config(raw_config)
    report = build_report(cfg, records)
    json.dumps(report)  # serializable

    assert report["as_of"] == "2019-12"
    assert [p["key"] for p in report["periods"]] == ["1m", "qtr", "12m", "3y", "5y"]
    assert [m["name"] for m in report["bands"]["shown"]] == ["peer_dispersion", "absolute"]
    for p in report["periods"]:
        assert len(p["grid"]) == 61
        assert [r["risk"] for r in p["table"]] == list(range(20, 81, 5))
        for row in p["grid"]:
            for b in row["bands"].values():
                assert b["sigma"] >= 0
                assert b["lo"] <= row["baseline"] <= b["hi"]
    # Reference funds are blends of the components, so the blend check passes and nothing is flagged.
    assert not any(v["flag"] for p in report["periods"] for v in p["validation"])
    assert report["data_quality"]["distribution_flags"] == []


def test_bad_distribution_record_is_flagged(raw_config, records):
    ticker = raw_config["reference_funds"][2]["ticker"]
    day = next(r for r in records[ticker] if r["date"].startswith("2018-12-20"))
    day["divCash"] += 2.0  # recorded distribution with no matching NAV drop
    report = build_report(parse_config(raw_config), records)
    assert [(f["ticker"], f["date"]) for f in report["data_quality"]["distribution_flags"]] == [(ticker, "2018-12-20")]
    assert any("check divCash" in w for w in report["warnings"])


def test_override_fixes_flag_and_notices_upstream_change(raw_config, records):
    ticker = raw_config["reference_funds"][2]["ticker"]
    day = next(r for r in records[ticker] if r["date"].startswith("2018-12-20"))
    good = day["divCash"]
    day["divCash"] = good + 2.0
    raw_config["distribution_overrides"] = [{"ticker": ticker, "date": "2018-12-20", "div_cash": good, "tiingo": good + 2.0}]
    report = build_report(parse_config(raw_config), records)
    assert report["data_quality"]["distribution_flags"] == []
    assert not any("fixed upstream" in w for w in report["warnings"])

    day["divCash"] = good  # Tiingo fixed it
    report = build_report(parse_config(raw_config), records)
    assert any("fixed upstream" in w for w in report["warnings"])


def test_labels_follow_config(raw_config, records):
    raw_config["baseline"]["us_share_of_stocks"] = 0.5
    report = build_report(parse_config(raw_config), records)
    assert "50%/50% US/intl stocks" in report["baseline_label"]
    names = [r["name"] for r in report["periods"][0]["references"] if r["kind"] == "endpoint"]
    assert "100% stocks = 50% VTSAX + 50% VTIAX" in names


def test_single_band_method(raw_config, records):
    raw_config["bands"]["compare_with"] = []
    report = build_report(parse_config(raw_config), records)
    assert [m["name"] for m in report["bands"]["shown"]] == ["peer_dispersion"]
    assert list(report["periods"][0]["table"][0]["bands"]) == ["peer_dispersion"]
    spec = period_chart(report["periods"][0], report).to_dict()
    assert "vega-lite" in spec["$schema"]


def test_early_as_of_without_5y_history(raw_config, records):
    report = build_report(parse_config(raw_config), records, "2016-06")
    five = report["periods"][-1]
    assert all(row["baseline"] is None for row in five["grid"])
    assert any("not enough history" in w for w in report["warnings"])
    period_chart(five, report).to_dict()  # charts still build with no data


@pytest.mark.parametrize("as_of", ["2019-13", "2020-01", "2011-01", "soon"])
def test_bad_as_of_is_a_clear_error(raw_config, records, as_of):
    with pytest.raises(ValueError, match="as-of"):
        build_report(parse_config(raw_config), records, as_of)


def test_cli_writes_site_files(tmp_path, raw_config, records):
    cache = tmp_path / "cache"
    cache.mkdir()
    for t, recs in records.items():
        (cache / f"{t}.json").write_text(json.dumps(recs))
    raw_config["data"]["cache_dir"] = str(cache)
    cfg_path = tmp_path / "baseline.yaml"
    cfg_path.write_text(yaml.safe_dump(raw_config))
    site = tmp_path / "site"
    (site / "assets" / "specs").mkdir(parents=True)
    (site / "assets" / "specs" / "3m.json").write_text("{}")  # left over from a period no longer configured

    result = CliRunner().invoke(cli, ["build", "--offline", "--config", str(cfg_path), "--site-dir", str(site)])
    assert result.exit_code == 0, result.output
    assert json.loads((site / "_data" / "baseline.json").read_text())["as_of"] == "2019-12"
    assert sorted(p.name for p in (site / "assets" / "specs").iterdir()) == ["12m.json", "1m.json", "3y.json", "5y.json", "qtr.json"]
    assert "Blend vs. actual" in result.output


def test_last_quarter_is_latest_complete_calendar_quarter(raw_config, records):
    import pandas as pd

    assert resolve_period("qtr", "last_quarter", pd.Period("2019-11", "M")).end == pd.Period("2019-09", "M")
    assert resolve_period("qtr", "last_quarter", pd.Period("2019-09", "M")).end == pd.Period("2019-09", "M")
    report = build_report(parse_config(raw_config), records, "2019-11")
    q = next(p for p in report["periods"] if p["key"] == "qtr")
    assert q["label"] == "Last quarter (Q3 2019)"
    assert (q["start_date"], q["end_date"]) == ("2019-06-28", "2019-09-30")
    one = next(p for p in report["periods"] if p["key"] == "1m")
    assert (one["start_date"], one["end_date"]) == ("2019-10-31", "2019-11-29")


def test_annualized_with_total_alongside(raw_config, records):
    report = build_report(parse_config(raw_config), records)
    by_key = {p["key"]: p for p in report["periods"]}
    assert not by_key["12m"]["annualized"] and by_key["12m"]["grid"][0]["baseline_total"] is None
    three = by_key["3y"]
    assert three["annualized"]
    for row in three["grid"]:
        assert row["baseline"] == pytest.approx(((1 + row["baseline_total"] / 100) ** (1 / 3) - 1) * 100, abs=1e-3)


def test_verification_details_add_up(raw_config, records):
    report = build_report(parse_config(raw_config), records)
    for p in report["periods"]:
        ex = p["example"]
        assert sum(r["weight"] for r in ex["rows"]) == pytest.approx(100)
        assert sum(r["contribution"] for r in ex["rows"]) == pytest.approx(ex["weighted_sum"], abs=0.02)
        assert ex["model_total"] == pytest.approx(ex["weighted_sum"] + ex["rebalancing_effect"], abs=0.02)
        if p["months"] == 1:
            assert ex["rebalancing_effect"] == pytest.approx(0, abs=0.01)  # one month: no rebalancing effect
        for f in p["funds"]:
            if f["n_distributions"] == 0:  # no distributions: total return is just the price change
                assert f["total_return"] == pytest.approx((f["end_price"] / f["start_price"] - 1) * 100, abs=0.01)


def test_chart_has_page_controlled_params(raw_config, records):
    report = build_report(parse_config(raw_config), records)
    spec = period_chart(report["periods"][0], report).to_dict()
    assert {p["name"] for p in spec["params"]} >= {"show_hist", "risk_pick"}
