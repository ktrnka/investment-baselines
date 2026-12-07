"""Altair → Vega-Lite specs: one chart per period, return vs. risk score with bands and reference markers.

All labels come from the report, so the charts stay correct when the config changes. Comparison bands (e.g. the
historical range) are hidden until the page sets the `show_hist` signal (the "Show historical range" checkbox).
"""

from __future__ import annotations

import json

import altair as alt
import pandas as pd

# Reference palette (dataviz skill): slot 1 blue, slot 2 orange; neutrals for comparison bands and endpoints.
BLUE = "#257de0"
BLUE_BAND = "#9cc4f2"  # light step of the same blue, so the band swatch reads differently from the line
COMPARE_BAND = "#d6d6d6"  # gray, drawn behind the primary band when shown
ORANGE = "#f47230"
INK = "#191919"
INK_2 = "#666666"
PLOT_HEIGHT = 300
SHOW_COMPARISON = "show_hist"  # Vega signal the page toggles
RISK_PICK = "risk_pick"  # Vega signal set by the page's risk-score box (-1 = none)
PICK_INK = "#0b4ea2"  # darker step of the series blue, for the picked score


def _lit(s: str) -> str:
    """A string literal for a Vega expression (safe for quotes in labels)."""
    return json.dumps(s)


def period_chart(period: dict, report: dict) -> alt.LayerChart:
    k, cover = period["k"], period["k_coverage"]
    methods = report["bands"]["shown"]  # primary first
    primary, compare = methods[0], methods[1:]
    per_year = period["annualized"]

    rows = []
    for g in period["grid"]:
        row = {"risk": g["risk"], "stock_pct": round(g["s"] * 100), "baseline": g["baseline"], "baseline_total": g["baseline_total"]}
        for m in methods:
            b = g["bands"][m["name"]]
            row[f"{m['name']}_lo"], row[f"{m['name']}_hi"] = b["lo"], b["hi"]
        rows.append(row)
    grid = pd.DataFrame(rows)
    refs = pd.DataFrame(period["references"])

    # Legend entries (in display order) and their colors. Comparison bands stay out of the legend: they're
    # off by default, and the checkbox that shows them names them.
    model_name = report["baseline_label"]
    primary_name = f"{primary['label']} (±{k:g} std. dev., about {cover}%)"
    fund_name = "Vanguard LifeStrategy fund (actual)"
    end_name = "100% bonds / 100% stocks (model)"
    color = alt.Color(
        "series:N",
        scale=alt.Scale(domain=[model_name, primary_name, fund_name, end_name], range=[BLUE, BLUE_BAND, ORANGE, INK_2]),
        legend=alt.Legend(title=None, orient="bottom", columns=2, labelLimit=420),
    )

    all_x = [g["risk"] for g in period["grid"]] + list(refs["risk"] if len(refs) else [])
    x = alt.X(
        "risk:Q",
        title="Risk score" + (" (illustrative, not Nitrogen)" if report["mapping"]["placeholder"] else ""),
        scale=alt.Scale(domain=[min(all_x) - 3, max(all_x) + 3], nice=False),
        axis=alt.Axis(values=list(range(0, 101, 10))),
    )
    y_title = f"{period['label']}: return (%{', per year' if per_year else ''})"

    show_cmp = alt.param(name=SHOW_COMPARISON, value=False)
    pick = alt.param(name=RISK_PICK, value=-1)
    base = alt.Chart(grid)
    layers = [
        base.transform_filter(SHOW_COMPARISON)
        .mark_area(color=COMPARE_BAND, opacity=0.8)
        .encode(x=x, y=alt.Y(f"{m['name']}_lo:Q", title=y_title), y2=f"{m['name']}_hi:Q")
        for m in reversed(compare)
    ]
    layers.append(
        base.transform_calculate(series=_lit(primary_name))
        .mark_area(opacity=0.75)
        .encode(x=x, y=alt.Y(f"{primary['name']}_lo:Q", title=y_title), y2=f"{primary['name']}_hi:Q", color=color)
    )
    layers.append(alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=INK_2, strokeWidth=1, strokeDash=[2, 2]).encode(y="y:Q"))
    layers.append(base.transform_calculate(series=_lit(model_name)).mark_line(strokeWidth=2).encode(x=x, y="baseline:Q", color=color))
    layers += _hover_layers(base, x, methods, per_year)
    if len(refs):
        layers += _reference_layers(refs, x, color, fund_name, end_name, per_year)
    layers += _pick_layers(base, x, primary, per_year)

    # No chart title: the page's section heading names the period and dates.
    return (
        alt.layer(*layers)
        .add_params(show_cmp, pick)
        .properties(width=680, height=PLOT_HEIGHT)
        .configure_view(stroke=None)
        .configure_axis(gridColor="#e8e8e8", domainColor="#bbbbbb", tickColor="#bbbbbb", labelColor=INK_2, titleColor=INK_2)
        .configure_legend(labelColor=INK, symbolStrokeWidth=0, symbolOpacity=0.9, labelFontSize=11)
    )


def _hover_layers(base: alt.Chart, x: alt.X, methods: list[dict], per_year: bool) -> list:
    """Crosshair + tooltip with exact numbers at each risk score."""
    hover = alt.selection_point(fields=["risk"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    unit = "%/yr" if per_year else "%"
    tooltip = [
        alt.Tooltip("risk:Q", title="Risk score"),
        alt.Tooltip("stock_pct:Q", title="Stocks (%)"),
        alt.Tooltip("baseline:Q", title=f"Model return ({unit})", format=".2f"),
    ]
    if per_year:
        tooltip.append(alt.Tooltip("baseline_total:Q", title="Model, total for period (%)", format=".2f"))
    for m in methods:
        tooltip += [
            alt.Tooltip(f"{m['name']}_lo:Q", title=f"{m['label']} low ({unit})", format=".2f"),
            alt.Tooltip(f"{m['name']}_hi:Q", title=f"{m['label']} high ({unit})", format=".2f"),
        ]
    return [
        base.mark_rule(color=INK_2, strokeWidth=12, opacity=0).encode(x=x, tooltip=tooltip).add_params(hover),
        base.mark_rule(color=INK_2, strokeWidth=1).encode(x=x).transform_filter(hover),
        base.mark_point(filled=True, size=40, color=BLUE, stroke="white", strokeWidth=2).encode(x=x, y="baseline:Q").transform_filter(hover),
    ]


def _pick_layers(base: alt.Chart, x: alt.X, primary: dict, per_year: bool) -> list:
    """Highlight the score typed into the page's risk-score box: a guide line, the normal range at that score as a
    dark bar, and the model value as a labeled dot. Labels flip to the left near the right edge so they stay inside."""
    lo, hi = f"{primary['name']}_lo", f"{primary['name']}_hi"
    picked = base.transform_filter(f"datum.risk == {RISK_PICK}")
    unit = "%/yr" if per_year else "%"
    label = picked.transform_calculate(
        label=f"'Risk ' + datum.risk + ': ' + format(datum.baseline, '.1f') + '{unit}  (' + format(datum.{lo}, '.1f') + ' to ' + format(datum.{hi}, '.1f') + ')'"
    )
    text = {"fontSize": 11, "fontWeight": "bold", "color": PICK_INK, "dy": -14}
    return [
        picked.mark_rule(color=PICK_INK, strokeWidth=1, strokeDash=[4, 3], opacity=0.6).encode(x=x),
        picked.mark_rule(color=PICK_INK, strokeWidth=7, opacity=0.55).encode(x=x, y=f"{lo}:Q", y2=f"{hi}:Q"),
        picked.mark_point(filled=True, size=110, color=PICK_INK, stroke="white", strokeWidth=2, opacity=1).encode(x=x, y="baseline:Q"),
    ] + [
        # Drawn twice: a thick white copy underneath acts as a halo so the label stays readable over other labels.
        label.transform_filter(cond).mark_text(align=align, dx=dx, **text, **style).encode(x=x, y="baseline:Q", text="label:N")
        for cond, align, dx in (("datum.risk <= 60", "left", 10), ("datum.risk > 60", "right", -10))
        for style in ({"stroke": "white", "strokeWidth": 4, "strokeJoin": "round"}, {})
    ]


def _reference_layers(refs: pd.DataFrame, x: alt.X, color: alt.Color, fund_name: str, end_name: str, per_year: bool) -> list:
    """Actual reference funds (labeled circles) and the 100%-bonds / 100%-stocks ends of the model (labeled diamonds)."""
    tooltip = [
        alt.Tooltip("name:N", title="Portfolio"),
        alt.Tooltip("risk:Q", title="Risk score", format=".0f"),
        alt.Tooltip("value:Q", title=f"Return ({'%/yr' if per_year else '%'})", format=".2f"),
    ]
    if per_year:
        tooltip.append(alt.Tooltip("value_total:Q", title="Total for period (%)", format=".2f"))
    tooltip.append(alt.Tooltip("blend:Q", title="Model at same mix", format=".2f"))
    rc = alt.Chart(refs)
    funds = rc.transform_filter("datum.kind == 'fund'")
    ends = rc.transform_filter("datum.kind == 'endpoint'")
    return [
        funds.transform_calculate(series=_lit(fund_name))
        .mark_point(filled=True, size=90, shape="circle", stroke="white", strokeWidth=2, opacity=1)
        .encode(x=x, y="value:Q", color=color, tooltip=tooltip),
        funds.mark_text(dy=-12, fontSize=10, color=INK).encode(x=x, y="value:Q", text="ticker:N"),
        ends.transform_calculate(series=_lit(end_name))
        .mark_point(filled=True, size=80, shape="diamond", stroke="white", strokeWidth=2, opacity=1)
        .encode(x=x, y="value:Q", color=color, tooltip=tooltip),
    ] + [
        # Recipe labels for the ends of the line sit in the bottom corners, under each end, where they can't collide
        # with the fund labels along the line. A thick white copy underneath keeps them readable over the band.
        ends.transform_filter(cond)
        .mark_text(align=align, baseline="bottom", dx=dx, fontSize=10, color=INK_2, **style)
        .encode(x=x, y=alt.value(PLOT_HEIGHT - 4), text="name:N")
        for cond, align, dx in (("datum.s == 0", "left", -4), ("datum.s == 1", "right", 4))
        for style in ({"stroke": "white", "strokeWidth": 4, "strokeJoin": "round"}, {})
    ]
