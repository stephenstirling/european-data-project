"""Plotly figure construction, in Python.

Every chart is built here as a plotly.graph_objects Figure, serialized to JSON,
and drawn by plotly.js in the browser. Chart definitions live next to the data
logic; the frontend draws whatever it's handed.

All plotly.py / plotly.js, both MIT licensed and fully self-hosted.

THEMING: figures are built server-side, so the browser cannot restyle them with
CSS. Each builder therefore takes a `theme` and pulls its colors from THEMES
below. The values here are the counterpart of the CSS custom properties in
web/style.css and must be kept in sync by hand — if you change an accent in one
place, change it in both.

COLOR NOTE: this deliberately does NOT use green-up / red-down. On a security
dashboard those carry the wrong meaning — a rising civilian casualty count is
not "good news in green". Series that are escalating use a hot tone, easing
ones a cool tone, and the UI labels them "rising"/"falling" rather than
implying a verdict.
"""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict

import plotly.graph_objects as go

MONO = "IBM Plex Mono, ui-monospace, monospace"
SERIF = "Newsreader, Georgia, serif"
SANS = "IBM Plex Sans, Helvetica Neue, Arial, sans-serif"

# Country code -> flag file stem in web/flags/. Mostly lowercase ISO 3166-1
# alpha-2, with the mismatches that actually bite: Eurostat writes Greece as
# EL and the UK as UK, and Kosovo's XK is a user-assigned code (no official
# alpha-2 exists, which is also why it has no emoji flag — part of why these
# are bundled PNGs rather than emoji).
FLAG_ALIASES = {"EL": "gr", "UK": "gb", "EU": "eu", "EU27_2020": "eu", "EA": "eu",
                 "EA19": "eu", "EA20": "eu"}


# Flags sit in a gutter reserved inside the plot area, in DATA space, just
# left of x=0 where the bars begin.
#
# The two obvious alternatives both fail. Plotly's layout.Image has no pixel
# offset (`xshift` is annotations-only), and a paper-fraction offset cannot
# clear a fixed-width tick label: the gap would scale with panel width, so a
# value tuned for a wide panel overlaps the text on a narrow one. Reserving
# the gutter in data units instead means the flag's position and the axis
# scale together, and it holds at any panel size.
FLAG_GUTTER_FRAC = 0.055   # of the axis maximum

# A horizontal category chart needs vertical room per row or Plotly silently
# drops alternate tick labels — which on the accession chart meant flags for
# ten countries but names for five, i.e. a chart that misleads rather than
# merely looking cramped. Figures therefore declare the height they need and
# the frontend sizes the panel to match, instead of every chart inheriting one
# fixed CSS height.
PX_PER_CATEGORY = 32
CHART_CHROME_PX = 72        # margins, axis, legend


def category_height(rows: int, legend: bool = False) -> int:
    return rows * PX_PER_CATEGORY + CHART_CHROME_PX + (22 if legend else 0)


def _flag_image(src: str, y_value, axis_max: float) -> dict:
    """One flag, anchored to its y category, sitting in the data-space gutter."""
    return dict(source=src, xref="x", yref="y",
                 x=-axis_max * FLAG_GUTTER_FRAC * 0.5, y=y_value,
                 xanchor="center", yanchor="middle",
                 sizex=axis_max * FLAG_GUTTER_FRAC * 0.72, sizey=0.62,
                 sizing="contain", layer="above")


def flag_src(code: str | None) -> str | None:
    """Path to a bundled flag, or None if we don't have one for this code."""
    if not code:
        return None
    code = code.strip()
    stem = FLAG_ALIASES.get(code.upper(), code.lower())
    return f"/flags/{stem}.png?v=2" if len(stem) == 2 else None


THEMES = {
    "dark": {
        "accents": {
            "ukraine": "#e8543f",
            "accession": "#4f9ec4",
            "energy": "#3fa89b",
            "conflict": "#c96f4a",
            "migration": "#4d94c4",
            "cyber": "#9b7cc8",
            "defense": "#7fa05f",
            "elections": "#d4b24c",
        },
        "marker": "#ffa028",     # peak / leader highlight
        "second": "#d9a441",     # second series on a dual axis
        "series": ["#d9a441", "#6ea8ff", "#f08bbd", "#f2f5f9", "#b18cff"],
        "text": "#c5cdd8",
        "dim": "#8b96a6",
        "grid": "#1c232e",
        "hover_bg": "#0d1117",
        "ramp_floor": "#131a24",   # gradient darkens toward the panel ground
        "fill_alpha": 0.10,
    },
    "light": {
        # Mirrors :root[data-theme="light"] in web/style.css. Saturated
        # mid-tones, not darkened versions of the dark palette — darkening is
        # what made the first light attempt look muddy.
        "accents": {
            "ukraine": "#b93a27",
            "accession": "#2079a8",
            "energy": "#177a6d",
            "conflict": "#a8552b",
            "migration": "#2079a8",
            "cyber": "#6d4fa8",
            "defense": "#4f7031",
            "elections": "#8a6d12",
        },
        "marker": "#9a4508",
        "second": "#846010",
        "series": ["#846010", "#1f5fc4", "#b0307a", "#15181c", "#6d3fc0"],
        "text": "#15181c",
        "dim": "#3a3f46",
        "grid": "#ddd7c9",
        "hover_bg": "#f8f5ee",
        # Pales toward the warm panel tone, not toward white: the earlier
        # near-white floor made the smallest bars in a gradient disappear.
        "ramp_floor": "#ded8c9",
        "fill_alpha": 0.14,
    },
}


def _t(theme: str) -> dict:
    return THEMES.get(theme, THEMES["dark"])


def _accent(theme: str, category: str) -> str:
    t = _t(theme)
    return t["accents"].get(category, t["dim"])


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _mix(hex_a: str, hex_b: str, t: float) -> str:
    """Linear blend between two hex colors. t=0 gives a, t=1 gives b."""
    a = hex_a.lstrip("#"); b = hex_b.lstrip("#")
    out = []
    for i in (0, 2, 4):
        ca, cb = int(a[i:i + 2], 16), int(b[i:i + 2], 16)
        out.append(round(ca + (cb - ca) * t))
    return "#%02x%02x%02x" % tuple(out)


def _ramp(theme: str, accent: str, n: int) -> list[str]:
    """A magnitude gradient built from the category accent: the smallest value
    sits near the panel ground, the largest at full accent. Derived rather than
    hand-listed so every category and both themes get a consistent ramp, and so
    adding a category doesn't mean picking ten new hex values.

    This re-encodes magnitude that bar length already shows, which is
    redundant by strict data-viz rules — kept because the reinforcement reads
    well on a sorted bar and costs no interpretive accuracy.
    """
    t = _t(theme)
    floor = _mix(accent, t["ramp_floor"], 0.72)
    if n <= 1:
        return [accent]
    return [_mix(floor, accent, i / (n - 1)) for i in range(n)]


def _layout(theme: str, accent: str, y_title: str | None = None,
             legend: bool = False) -> go.Layout:
    t = _t(theme)
    return go.Layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=MONO, color=t["dim"], size=12),
        margin=dict(l=56, r=14, t=8 if not legend else 30, b=34),
        showlegend=legend,
        # Toolbar is shown on hover (see PLOTLY_CONFIG in web/app.js). Colours
        # set here rather than in CSS so they follow the active theme.
        modebar=dict(bgcolor="rgba(0,0,0,0)", color=t["dim"],
                      activecolor=t["marker"], orientation="h"),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="left", x=0,
                     font=dict(family=MONO, size=12, color=t["dim"]),
                     bgcolor="rgba(0,0,0,0)"),
        hovermode="x unified",
        hoverlabel=dict(bgcolor=t["hover_bg"], bordercolor=accent,
                         font=dict(family=MONO, color=t["text"], size=13)),
        xaxis=dict(gridcolor=t["grid"], zeroline=False, linecolor=t["grid"],
                    tickfont=dict(family=MONO, size=12), showspikes=True,
                    spikecolor=t["dim"], spikethickness=1, spikedash="dot",
                    spikemode="across"),
        yaxis=dict(
            title=dict(text=y_title,
                        font=dict(family=MONO, size=12, color=t["dim"])) if y_title else None,
            gridcolor=t["grid"], zeroline=False, linecolor=t["grid"],
            tickfont=dict(family=MONO, size=12),
            # Plain numbers in hover labels (56,580, not 5.658e+4).
            hoverformat=",.4~r"),
    )


def _empty(fig: go.Figure, theme: str, msg: str = "No data yet") -> go.Figure:
    fig.add_annotation(text=msg, showarrow=False,
                        font=dict(family=MONO, color=_t(theme)["dim"], size=11),
                        xref="paper", yref="paper", x=0.5, y=0.5)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return fig


def _series(rows, aggregate: bool):
    if aggregate:
        totals = defaultdict(float)
        for r in rows:
            totals[r["period_start"]] += float(r["value"])
        pts = sorted(totals.items())
    else:
        pts = sorted(((r["period_start"], float(r["value"])) for r in rows),
                      key=lambda p: p[0])
    return [p[0] for p in pts], [p[1] for p in pts]


def timeseries_figure(rows, *, category: str, y_title: str | None = None,
                       aggregate: bool = False, fill: bool = True,
                       zero_baseline: bool = True, annual_end: bool = False,
                       theme: str = "dark") -> go.Figure:
    """annual_end=True for year-end stocks (one point per 31 December): the
    x axis becomes categorical "End-2022" labels with a dot on every point, so
    four annual readings are not dressed up as a continuous monthly line.

    zero_baseline=False for stock series that sit on a high floor (e.g.
    4.5 million people under temporary protection). Anchoring those to zero
    flattens the entire signal into a solid block; letting the axis breathe
    is what makes month-to-month movement visible at all."""
    t = _t(theme)
    accent = _accent(theme, category)
    fig = go.Figure(layout=_layout(theme, accent, y_title))
    x, y = _series(rows, aggregate)
    if not x:
        return _empty(fig, theme)

    if not zero_baseline:
        lo, hi = min(y), max(y)
        pad = (hi - lo) * 0.25 or (hi * 0.02 or 1)
        fig.update_yaxes(range=[lo - pad, hi + pad])
        fill = False

    # Monthly series (every point on the 1st, about a month apart) hover and
    # label as "Aug 2026", not "Aug 1, 2026", which read as a single day.
    monthly = False
    if not annual_end and len(x) >= 3:
        try:
            ds = [dt.date.fromisoformat(str(v)[:10]) for v in x]
            gaps = sorted((b - a).days for a, b in zip(ds, ds[1:]))
            monthly = all(d.day == 1 for d in ds) and 27 <= gaps[len(gaps) // 2] <= 32
        except ValueError:
            pass
    xfmt = "%{x|%b %Y}: " if monthly else ""
    if annual_end:
        x = [f"End-{str(v)[:4]}" for v in x]
        fig.update_xaxes(type="category")
    # ",.4~r" keeps four significant figures without scientific notation
    # (56,580, not 5.658e+4).
    fig.add_trace(go.Scatter(
        x=x, y=y, mode="lines+markers" if annual_end else "lines",
        marker=dict(color=accent, size=7) if annual_end else None,
        line=dict(color=accent, width=1.6),
        fill="tozeroy" if fill else None,
        fillcolor=_rgba(accent, t["fill_alpha"]),
        hovertemplate=xfmt + "%{y:,.4~r}<extra></extra>", name=""))

    peak = max(range(len(y)), key=lambda i: y[i])
    fig.add_trace(go.Scatter(
        x=[x[peak]], y=[y[peak]], mode="markers",
        marker=dict(color=t["marker"], size=6,
                     line=dict(color=t["hover_bg"], width=1.5)),
        hovertemplate="peak " + xfmt + "%{y:,.4~r}<extra></extra>", name=""))

    if monthly:
        # Mark and name the latest month, so the line's end is not read as the
        # nearest axis tick (an August point sits just past the "Jul" label).
        fig.add_trace(go.Scatter(
            x=[x[-1]], y=[y[-1]], mode="markers", hoverinfo="skip", showlegend=False,
            marker=dict(color=accent, size=7, line=dict(color=t["hover_bg"], width=1.5))))
        fig.add_annotation(
            x=x[-1], y=y[-1], xref="x", yref="y", showarrow=False,
            text=dt.date.fromisoformat(str(x[-1])[:10]).strftime("%b %Y"),
            xanchor="right", yanchor="bottom", xshift=-4, yshift=6,
            font=dict(family=MONO, size=11, color=t["text"]))
    return fig


def multiseries_figure(series_map, *, category: str, y_title: str | None = None,
                        kind: str = "lines", auto_secondary: bool = True,
                        y_decimals: int = 0, refs=None,
                        theme: str = "dark") -> go.Figure:
    """Several named series — e.g. civilians killed vs injured.

    auto_secondary: when one series runs an order of magnitude above another
    (injured is roughly 6x killed), a shared axis flattens the smaller one onto
    the floor and hides its trend completely. In that case the second series
    moves to a right-hand axis so both stay readable, and each axis is titled
    with its series name — dual-axis charts are easy to misread otherwise.
    """
    t = _t(theme)
    accent = _accent(theme, category)
    fig = go.Figure(layout=_layout(theme, accent, y_title, legend=True))
    palette = [accent, t["second"], t["dim"]]
    # With more than three lines every one needs its own colour, and the later
    # ones are dashed too so colour is not the only way to tell them apart.
    if len(series_map) > len(palette):
        palette = [accent, *t["series"]]

    prepared = []
    for label, rows in series_map.items():
        x, y = _series(rows, aggregate=True)
        if x:
            prepared.append((label, x, y))
    if not prepared:
        return _empty(fig, theme)

    use_secondary = False
    if auto_secondary and kind == "lines" and len(prepared) == 2:
        peaks = [max(p[2]) for p in prepared]
        if min(peaks) > 0 and max(peaks) / min(peaks) >= 4:
            use_secondary = True

    for i, (label, x, y) in enumerate(prepared):
        color = palette[i % len(palette)]
        secondary = use_secondary and i == 1
        if kind == "bars":
            fig.add_trace(go.Bar(x=x, y=y, name=label, marker=dict(color=color),
                                  hovertemplate=f"{label}: %{{y:,.{y_decimals}f}}<extra></extra>"))
        else:
            fig.add_trace(go.Scatter(
                x=x, y=y, mode="lines+markers", name=label,
                line=dict(color=color, width=1.6, dash="solid" if i < 3 else "dash"),
                marker=dict(size=4),
                yaxis="y2" if secondary else "y",
                hovertemplate=f"{label}: %{{y:,.{y_decimals}f}}<extra></extra>"))

    if use_secondary:
        left, right = prepared[0][0], prepared[1][0]
        fig.update_layout(
            yaxis=dict(title=dict(text=left,
                                    font=dict(family=MONO, size=12, color=palette[0])),
                        gridcolor=t["grid"], zeroline=False, linecolor=t["grid"],
                        tickfont=dict(family=MONO, size=12, color=palette[0])),
            yaxis2=dict(tickmode="auto", title=dict(text=right,
                                     font=dict(family=MONO, size=12, color=palette[1])),
                         overlaying="y", side="right", showgrid=False, zeroline=False,
                         tickfont=dict(family=MONO, size=12, color=palette[1])),
            margin=dict(l=56, r=56, t=30, b=34))
    if kind == "bars":
        fig.update_layout(barmode="stack", bargap=0.25)
    _add_refs(fig, theme, refs, vertical=False)
    return fig


# Labels of vertical reference lines each get their own row, or two nearby
# marks (2% and 3.5%) print over each other on a phone.
REF_LABEL_PX = 16


def _add_refs(fig, theme, refs, *, vertical: bool) -> None:
    """Dotted reference lines, e.g. NATO's 2% and 3.5% of GDP marks. vertical=True
    for horizontal bar charts (value on x), False for time series (value on y)."""
    t = _t(theme)
    for i, (value, label) in enumerate(refs or []):
        line = dict(color=t["marker"], width=1, dash="dot")
        if vertical:
            fig.add_shape(type="line", x0=value, x1=value, y0=0, y1=1, yref="paper",
                          line=line, layer="above")
            fig.add_annotation(x=value, y=1, yref="paper", text=label, showarrow=False,
                               xanchor="center", yanchor="bottom",
                               yshift=1 + REF_LABEL_PX * i,
                               font=dict(family=MONO, size=12, color=t["marker"]))
        else:
            fig.add_shape(type="line", y0=value, y1=value, x0=0, x1=1, xref="paper",
                          line=line, layer="above")
            fig.add_annotation(y=value, x=1, xref="paper", text=label, showarrow=False,
                               xanchor="right", yanchor="bottom",
                               font=dict(family=MONO, size=12, color=t["marker"]))


# How stale a country's last value may be, relative to the newest report from
# any country, before a latest_only bar chart leaves it out.
STOCK_MAX_AGE_DAYS = 120


def is_country_code(code: str) -> bool:
    """True for a two-letter country code (ISO 3166, plus Eurostat's EL/UK).
    Aggregates such as EU27_2020, EA20 or EFTA are longer, so they fail."""
    return len(code) == 2 and code.isalpha()


def country_bar_figure(rows, *, category: str, top_n: int = 10,
                        y_title: str | None = None, latest_only: bool = False,
                        theme: str = "dark", show_flags: bool = True,
                        labels_by_country=None, refs=None,
                        decimals: int = 0) -> go.Figure:
    """Top N countries. `latest_only` matters: summing a STOCK series (people
    currently holding a status) across months double-counts the same people
    every month and produces a meaningless total. For stocks, pass
    latest_only=True to chart the most recent period instead."""
    t = _t(theme)
    # Only real countries get a bar. Sources such as Eurostat return aggregate
    # geographies (EU27_2020, EA20...) in the same response as the member
    # states; left in, the EU total becomes the tallest "country" and pushes a
    # real one out of the top N.
    rows = [r for r in rows if r.get("country") and is_country_code(r["country"])]

    totals = defaultdict(float)
    if latest_only:
        # Each country's OWN most recent value, not the single newest period
        # overall. Reporting is staggered — one state can be two months ahead
        # of the rest — so "rows from the newest period" would chart only the
        # handful of early reporters. Values older than STOCK_MAX_AGE_DAYS
        # behind the newest are dropped rather than shown as if current.
        # The API hands rows over with ISO date strings; compare dates.
        def _d(v):
            return dt.date.fromisoformat(v[:10]) if isinstance(v, str) else v
        rows = [{**r, "period_start": _d(r["period_start"])} for r in rows]
        newest_overall = max((r["period_start"] for r in rows), default=None)
        latest = {}
        for r in rows:
            c = r["country"]
            if c not in latest or r["period_start"] > latest[c]["period_start"]:
                latest[c] = r
        for c, r in latest.items():
            if (newest_overall - r["period_start"]).days <= STOCK_MAX_AGE_DAYS:
                totals[c] = float(r["value"])
    else:
        for r in rows:
            totals[r["country"]] += float(r["value"])

    accent = _accent(theme, category)
    fig = go.Figure(layout=_layout(theme, accent, y_title))
    if not totals:
        return _empty(fig, theme, "No country breakdown yet")

    top = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    top.reverse()
    vals = [v for _, v in top]
    bar_codes = [c for c, _ in top]
    colors = _ramp(theme, accent, len(vals))
    colors[-1] = t["marker"]   # leader highlighted, so no legend is needed

    bar_labels = [(labels_by_country or {}).get(c, c) for c in bar_codes]
    fig.add_trace(go.Bar(x=vals, y=bar_labels, orientation="h",
                          marker=dict(color=colors),
                          hovertemplate="%{y}  %{x:,." + str(decimals) + "f}<extra></extra>"))
    axis_max = max([*vals, *[v for v, _ in (refs or [])]]) * 1.02
    fig._edp_min_height = category_height(len(bar_codes))
    # The base layout draws a dotted spike line across the x axis, which suits
    # the time series. On a horizontal bar chart it snaps to the end of
    # whichever bar is hovered, so it looks like a draggable cursor that
    # cannot move left of that bar. Off here. The unit label also moves from
    # the y axis (country names) to the x axis, where the values actually are.
    fig.update_layout(margin=dict(l=140 if labels_by_country else 52,
                                   r=12, t=8 + REF_LABEL_PX * len(refs or []),
                                   b=56 if y_title else 34),
                       hovermode="closest")
    fig.update_xaxes(showspikes=False,
                      title=dict(text=y_title,
                                 font=dict(family=MONO, size=12, color=t["dim"]))
                      if y_title else None)
    fig.update_yaxes(title=None, showspikes=False)
    if show_flags:
        fig.update_xaxes(range=[-axis_max * FLAG_GUTTER_FRAC, axis_max])
        fig.update_layout(images=[
            _flag_image(flag_src(code), label, axis_max)
            for code, label in zip(bar_codes, bar_labels) if flag_src(code)
        ])
    _add_refs(fig, theme, refs, vertical=True)
    return fig


def stacked_progress_figure(series_map, *, category: str, labels_by_country=None,
                             total: float | None = None, y_title: str | None = None,
                             theme: str = "dark", show_flags: bool = True,
                             rank_first_only: bool = False,
                             band_colors: list | None = None) -> go.Figure:
    """Horizontal stacked bars showing progress toward a fixed total — built
    for accession, where each candidate has 33 chapters in one of three states.

    series_map is ordered: {'closed': rows, 'opened': rows, 'remaining': rows}.
    Countries are sorted by the FIRST series (the most-completed state), so the
    frontrunners sit at the top and the ordering carries meaning rather than
    being alphabetical.

    The 'remaining' band is drawn in the grid colour so it reads as empty space
    rather than as a third competing value.
    """
    t = _t(theme)
    accent = _accent(theme, category)
    fig = go.Figure(layout=_layout(theme, accent, y_title, legend=True))

    per_country = {}
    for name, rows in series_map.items():
        for r in rows:
            c = r.get("country")
            if c:
                per_country.setdefault(c, {})[name] = float(r["value"])
    if not per_country:
        return _empty(fig, theme)

    names = list(series_map.keys())
    # Rank by actual progress, weighting closed chapters above merely-opened
    # ones. The obvious tiebreaker — total across all bands — is useless here
    # because every row sums to the same fixed total (33), so it left countries
    # with real progress interleaved with countries that have none.
    def progress(vals: dict) -> float:
        if rank_first_only:
            return vals.get(names[0], 0)
        score = 0.0
        for i, n in enumerate(names):
            if i == 0:
                score += vals.get(n, 0) * 2      # closed
            elif i == 1:
                score += vals.get(n, 0)          # opened, not closed
        return score

    order = sorted(per_country.items(), key=lambda kv: progress(kv[1]))
    codes = [c for c, _ in order]
    labels = [(labels_by_country or {}).get(c, c) for c in codes]

    # Completed state at full accent, in-progress mid-tone, remainder as void.
    fills = {names[0]: accent}
    if len(names) > 1:
        fills[names[1]] = _mix(accent, t["ramp_floor"], 0.45)
    if len(names) > 2:
        fills[names[2]] = t["grid"]
    if band_colors:
        # Caller names a colour per band ("accent" / "marker" / "mid" / "void"),
        # for charts where no band is "remaining" — e.g. in favour / mixed /
        # opposed / not rated, where the third band is data, not empty space.
        palette = {"accent": accent, "mid": _mix(accent, t["ramp_floor"], 0.45),
                   "marker": t["marker"], "void": t["grid"], "dim": t["dim"]}
        fills = {n: palette.get(c, t["dim"]) for n, c in zip(names, band_colors)}

    for name in names:
        fig.add_trace(go.Bar(
            x=[per_country[c].get(name, 0) for c in codes],
            y=labels, orientation="h", name=name,
            marker=dict(color=fills.get(name, t["dim"]),
                         line=dict(width=0)),
            hovertemplate=f"%{{y}} — {name}: %{{x:.1f}}<extra></extra>" if band_colors
            else f"%{{y}} — {name}: %{{x:.0f}}<extra></extra>"))

    # Flags anchored to each y category, sitting just left of the labels.
    # Anchored by category value rather than pixel offset, so they stay put
    # when the chart is resized or the sort order changes.
    axis_max = float(total) if total else max(
        sum(v.values()) for v in per_country.values())
    if show_flags:
        fig.update_layout(images=[
            _flag_image(flag_src(code), label, axis_max)
            for code, label in zip(codes, labels) if flag_src(code)
        ])

    fig._edp_min_height = category_height(len(codes), legend=True)
    fig.update_layout(barmode="stack", bargap=0.28,
                       margin=dict(l=176, r=14, t=30, b=34),
                       legend=dict(orientation="h", yanchor="bottom", y=1.0,
                                    xanchor="left", x=0, traceorder="normal",
                                    font=dict(family=MONO, size=12, color=t["dim"]),
                                    bgcolor="rgba(0,0,0,0)"))
    if total:
        left = -axis_max * FLAG_GUTTER_FRAC if show_flags else 0
        fig.update_xaxes(range=[left, total])
    return fig


def scatter_figure(points, *, category: str, x_title: str, y_title: str,
                    theme: str = "dark", x_decimals: int = 0, y_decimals: int = 1,
                    y_refs=None) -> go.Figure:
    """One labelled dot per country. points: [{'code','label','x','y','note'}].
    Dots are labelled with the two-letter code (a flag per dot would be
    unreadable at this size); hover gives the full name and the election year
    in 'note'. A scatter shows association, not cause, and says so in its
    caveat rather than drawing a trend line that implies one."""
    t = _t(theme)
    accent = _accent(theme, category)
    fig = go.Figure(layout=_layout(theme, accent, y_title, legend=False))
    if not points:
        return _empty(fig, theme)
    fig.add_trace(go.Scatter(
        x=[p["x"] for p in points], y=[p["y"] for p in points],
        mode="markers+text", text=[p["code"] for p in points],
        textposition="top center",
        textfont=dict(family=MONO, size=11, color=t["dim"]),
        marker=dict(size=9, color=_rgba(accent, 0.85), line=dict(width=1, color=t["text"])),
        customdata=[[p["label"], p.get("note", "")] for p in points],
        hovertemplate=("%{customdata[0]}<br>" + x_title + ": %{x:." + str(x_decimals)
                       + "f}<br>" + y_title + ": %{y:." + str(y_decimals)
                       + "f}<br>%{customdata[1]}<extra></extra>")))
    fig.update_xaxes(title=dict(text=x_title, font=dict(family=MONO, size=12, color=t["dim"])),
                     range=[0, 100], ticksuffix="%", gridcolor=t["grid"])
    fig.update_yaxes(rangemode="tozero", ticksuffix="%", gridcolor=t["grid"])
    fig.update_layout(margin=dict(l=56, r=14, t=14, b=50), hovermode="closest")
    _add_refs(fig, theme, y_refs, vertical=False)
    fig._edp_min_height = 360
    return fig


def sparkline_figure(rows, *, category: str, aggregate: bool = False,
                      theme: str = "dark") -> go.Figure:
    """Tiny chrome-free line for the stat strip — no axes, no grid, no hover."""
    t = _t(theme)
    accent = _accent(theme, category)
    x, y = _series(rows, aggregate)
    fig = go.Figure(layout=go.Layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=0, r=0, t=0, b=0), showlegend=False,
        xaxis=dict(visible=False), yaxis=dict(visible=False), hovermode=False))
    if x:
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines",
                                  line=dict(color=accent, width=1.4),
                                  fill="tozeroy",
                                  fillcolor=_rgba(accent, t["fill_alpha"] + 0.04)))
    return fig


# ---------------------------------------------------------------- gas map ---
_GEO_CACHE: dict = {}
SAT_VERSION = "20261216b"  # bump when web/gasmap-sat.jpg is re-rendered


def _geo() -> dict:
    """Pre-projected country outlines (Natural Earth, public domain), built once
    from api/data/gasmap_geo.json. Coordinates are pixels in a W x H frame, so
    the map is drawn as plain Plotly shapes: the 'basic' Plotly bundle has no
    geo map type, and a map this small does not need one."""
    if not _GEO_CACHE:
        import json as _json
        import os as _os
        path = _os.path.join(_os.path.dirname(__file__), "data", "gasmap_geo.json")
        with open(path, encoding="utf-8") as f:
            _GEO_CACHE.update(_json.load(f))
    return _GEO_CACHE


def gasmap_figure(readings, *, category: str, theme: str = "dark",
                  compact: bool = False) -> go.Figure:
    """Schematic Southern Gas Corridor map with live ENTSOG border readings.

    Country outlines are real. The pipelines are drawn through their real anchor
    points (Sangachal, the Georgia and Türkiye crossings, Kipoi, Thessaloniki,
    Fier, Melendugno) with straight legs between them, so the path between
    anchors is approximate. Only the three EU border points carry data;
    everything else on the line is context.

    readings: [{'key','label','flow','cap','date',...}] with 'flow' in GWh/d
    or None when there is no reading (drawn as a hollow grey ring, never as zero).

    compact=True is the phone layout: no text on the map itself (it would collide
    at ~350 px wide), larger touch dots, and the readings move to the cards the
    page draws beneath the map from the same numbers."""
    geo = _geo()
    accent = _accent(theme, category)
    W, H = geo["W"], geo["H"]
    P = geo["proj"]
    # Satellite-style basemap (web/gasmap-sat.jpg): NASA Blue Marble imagery with
    # Natural Earth relief shading and depth-graded seas, rendered once in the
    # same conic projection and W x H frame as gasmap_geo.json. It is the same
    # picture in both themes, so text and lines use one palette that reads on it.
    # Snow-relief basemap (web/gasmap-sat.jpg): white shaded land, deep blue
    # seas with a pale coastline, after the clean explainer maps this view
    # follows. Same picture in both themes, so one palette that reads on it.
    pal = {"sea": "#ffffff", "border": "rgba(70,86,112,0.6)", "ctx": "#0e9aa7", "ctx_case": "#ffffff",
           "halo": "#ffffff", "name": "#1b2f5a", "sea_t": "#ffffff", "oil": "#d9731a",
           "gold": "#1747b5", "case": "#ffffff"}
    shadow = "0px 0px 3px #ffffff, 0px 0px 2px #ffffff"
    sea_shadow = "0px 1px 3px rgba(4,30,80,0.9)"

    fig = go.Figure(layout=_layout(theme, accent))
    fig.update_layout(images=[dict(source=f"/gasmap-sat.jpg?v={SAT_VERSION}", xref="x", yref="y",
                                   x=0, y=0, sizex=W, sizey=H, xanchor="left", yanchor="top",
                                   sizing="stretch", layer="below")])
    # Country borders are baked into the image (drawn from geo["mesh"]), since a
    # shape on the "below" layer would sit under the picture.
    accent = pal["gold"]

    # Routes are lon/lat waypoints read off published pipeline maps, projected
    # when the map was built; simplified, not surveyed.
    RT = geo["routes"]
    scp, tanap, tap = RT["scp"], RT["tanap"], RT["tap"]
    turkstream, bluestream, greenstream = RT["turkstream"], RT["bluestream"], RT["greenstream"]
    transmed, igb, btc = RT["transmed"], RT["igb"], RT["btc"]
    full = scp + tanap[1:] + tap[1:]

    def line(pts, **kw):
        fig.add_trace(go.Scatter(x=[p[0] for p in pts], y=[p[1] for p in pts], mode="lines",
                                 hoverinfo="skip", showlegend=False, **kw))

    # Context pipelines: no live data, drawn thin and grey (gas) or amber dashed
    # (oil) so they read as background to the teal corridor.
    for pts in (turkstream, bluestream, greenstream, transmed, igb):
        line(pts, line=dict(color=pal["ctx_case"], width=5))
        line(pts, line=dict(color=pal["ctx"], width=2.4, dash="dash"))
    line(btc, line=dict(color=pal["halo"], width=4.5))
    line(btc, line=dict(color=pal["oil"], width=2.5, dash="dash"))
    line(full, line=dict(color=_rgba(accent, 0.10), width=22))
    line(full, line=dict(color=_rgba(accent, 0.22), width=13))
    line(full, line=dict(color=pal["case"], width=8.5))
    line(scp, line=dict(color=accent, width=5))
    line(tanap, line=dict(color=accent, width=5))
    line(tap, line=dict(color=accent, width=3.5))
    # Thin light dashes along the corridor in the direction of flow; the page
    # animates them (still for reduced-motion visitors). Phones get them too.
    fig.add_trace(go.Scatter(x=[q[0] for q in full], y=[q[1] for q in full], mode="lines",
                             line=dict(color="#ffffff", width=1.6), opacity=0.95,
                             hoverinfo="skip", showlegend=False, meta="flowanim"))
    if not compact:
        # Hover targets: invisible points every few pixels along each line,
        # each carrying that pipeline's facts. Figures are rounded, from the
        # operators' published specifications.
        def hit(pts, html):
            hx, hy = [], []
            for a, b in zip(pts[:-1], pts[1:]):
                n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) // 6))
                for k in range(n):
                    hx.append(a[0] + (b[0] - a[0]) * k / n); hy.append(a[1] + (b[1] - a[1]) * k / n)
            hx.append(pts[-1][0]); hy.append(pts[-1][1])
            fig.add_trace(go.Scatter(x=hx, y=hy, mode="markers", showlegend=False,
                                     marker=dict(size=12, color="rgba(0,0,0,0)"),
                                     hovertemplate=html + "<extra></extra>"))
        foot = "<br><i>Rounded, from the operator's published figures.</i>"
        hit(scp, "<b>South Caucasus Pipeline (SCP)</b><br>Azerbaijan to the Georgia–Türkiye border"
                 "<br>About 690 km · about 25 bcm a year<br>Gas since 2006" + foot)
        hit(tanap, "<b>TANAP</b><br>Across Türkiye to the Greek border<br>About 1,850 km · 16 bcm a year"
                   "<br>Gas since 2018" + foot)
        hit(tap, "<b>Trans Adriatic Pipeline (TAP)</b><br>Greece, Albania, under the Adriatic to Italy"
                 "<br>About 880 km · about 10 bcm a year, plus 1.2 from its 2026 expansion"
                 "<br>Gas since 2020" + foot)
        hit(turkstream, "<b>TurkStream</b><br>Russia to Türkiye under the Black Sea<br>About 930 km offshore"
                        " · two strings, 31.5 bcm a year<br>One string serves Türkiye, the other Europe"
                        " via Strandzha<br>Gas since 2020" + foot)
        hit(bluestream, "<b>Blue Stream</b><br>Russia to Türkiye, landing at Samsun<br>About 1,200 km"
                        " · 16 bcm a year<br>Gas since 2003" + foot)
        hit(transmed, "<b>Transmed</b><br>Algeria through Tunisia to Sicily and mainland Italy"
                      "<br>About 2,500 km · about 32 bcm a year<br>Gas since 1983" + foot)
        hit(greenstream, "<b>Greenstream</b><br>Libya to Sicily<br>About 520 km · about 8 bcm a year"
                         "<br>Gas since 2004" + foot)
        hit(igb, "<b>Interconnector Greece–Bulgaria (IGB)</b><br>About 180 km · 3 bcm a year"
                 "<br>Gas since 2022" + foot)
        hit(btc, "<b>Baku–Tbilisi–Ceyhan (oil)</b><br>To Türkiye's Mediterranean coast<br>About 1,770 km"
                 " · about 1.2 million barrels a day<br>Oil since 2006" + foot)

    # Anchor points without data: small hollow dots.
    anchors = ["Sangachal", "Posof", "Eskisehir", "Thess", "Fier"]
    fig.add_trace(go.Scatter(
        x=[P[a][0] for a in anchors], y=[P[a][1] for a in anchors], mode="markers",
        marker=dict(size=8, color=pal["sea"], line=dict(width=2, color=accent)),
        hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=[P["Anapa"][0]], y=[P["Anapa"][1]], mode="markers",
                             marker=dict(size=8, color=pal["sea"], line=dict(width=2, color=pal["ctx"])),
                             hoverinfo="skip", showlegend=False))

    # The three border points with live data.
    where = {"kipoi": "Kipoi", "strandzha": "Strandzha", "melendugno": "Melendugno"}
    text_pos = {"kipoi": "bottom center", "strandzha": "top right", "melendugno": "bottom left"}
    xs, ys, cols, hover, labels, tpos, has_l = [], [], [], [], [], [], []
    card = {"bg": "#1c2940", "text": "#ffffff", "muted": "#b8c4d8", "gauge": "#7fb0ff"}
    for r in readings:
        a = where[r["key"]]
        xs.append(P[a][0]); ys.append(P[a][1])
        has = r.get("flow") is not None
        cols.append(pal["gold"] if has else "#8a94a3")
        has_l.append(has)
        if has:
            nums = f"<b>{r['flow']:,.0f}</b> GWh/d"
            if r.get("cap"):
                nums += f"<br>{r['flow'] / r['cap'] * 100:.0f}% in use"
            if r.get("cap") and not compact:
                # Ten-step gauge of how full the pipe is at this point today.
                k = max(0, min(10, round(r["flow"] / r["cap"] * 10)))
                nums += (f"<br><span style='color:{card['gauge']}'>" + "\u2588" * k + "</span>"
                         f"<span style='color:{card['muted']};opacity:0.35'>" + "\u2588" * (10 - k) + "</span>")
        else:
            nums = f"<span style='color:{card['muted']}'>No telemetry</span>"
        name, _, code = r["label"].partition(" \u00b7 ")
        labels.append(f"<b>{name}</b> <span style='color:{card['muted']}'>{code}</span><br>" + nums)
        tpos.append(text_pos[r["key"]])
        if has:
            cap = (f"<br>Capacity: {r['cap']:.0f} GWh/d" +
                   (f" ({r['flow'] / r['cap'] * 100:.0f}% in use)" if r.get("cap") else "")
                   if r.get("cap") else "")
            hover.append(f"<b>{r['label']}</b><br>Flow: {r['flow']:.0f} GWh/d{cap}"
                         f"<br>Gas day: {r['date']}")
        else:
            hover.append(f"<b>{r['label']}</b><br>No telemetry for the latest gas day")
    live = [i for i, c in enumerate(cols) if c == pal["gold"]]
    if live:
        # Soft halo under the points with today's data; the page pulses it
        # (and leaves it still for visitors who ask for reduced motion).
        fig.add_trace(go.Scatter(x=[xs[i] for i in live], y=[ys[i] for i in live], mode="markers",
                                 marker=dict(size=26 if compact else 34, color=_rgba(pal["gold"], 0.35),
                                             line=dict(width=0)),
                                 hoverinfo="skip", showlegend=False, meta="pulse"))
    # Live points are solid blue; points without telemetry are a hollow grey
    # ring, so a missing reading never looks like a reading of zero.
    fig.add_trace(go.Scatter(
        x=xs, y=ys, mode="markers", meta="readings",
        marker=dict(size=18 if compact else 15,
                    color=[c if h else "rgba(255,255,255,0.9)" for c, h in zip(cols, has_l)],
                    line=dict(width=[2.5 if h else 3 for h in has_l],
                              color=[pal["sea"] if h else "#7a8597" for h in has_l])),
        hovertemplate="%{customdata}<extra></extra>", customdata=hover, showlegend=False))
    if not compact:
        place = {"bottom center": dict(xanchor="center", yanchor="top", xshift=0, yshift=-21),
                 "top right": dict(xanchor="left", yanchor="bottom", xshift=10, yshift=10),
                 "bottom left": dict(xanchor="right", yanchor="top", xshift=-6, yshift=-16)}
        fig.update_layout(annotations=[dict(
            x=x, y=y, text=lab,
            showarrow=False,
            align="left", borderpad=5,
            bgcolor=_rgba(card["bg"], 0.96),
            bordercolor=pal["gold"] if h else "#7a8597", borderwidth=1.5,
            font=dict(family=MONO, size=11, color=card["text"]), **place[tp])
            for x, y, lab, tp, h in zip(xs, ys, labels, tpos, has_l)])

    # Flow direction: small arrowheads along each route, pointing the way the
    # gas (or oil) travels. Placed by distance along the line, clear of markers.
    def arrows(pts, color, every, first, width=2.0, size=1.1, skip=()):
        segs = list(zip(pts[:-1], pts[1:]))
        total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segs)
        d = first
        while d < total:
            run = d
            for a, b in segs:
                ln = math.hypot(b[0] - a[0], b[1] - a[1])
                if run <= ln:
                    ux, uy = (b[0] - a[0]) / ln, (b[1] - a[1]) / ln
                    px, py = a[0] + ux * run, a[1] + uy * run
                    if all(math.hypot(px - q[0], py - q[1]) > 24 for q in skip):
                        fig.add_annotation(x=px + ux * 5, y=py + uy * 5, ax=-ux * 14, ay=-uy * 14,
                                           axref="pixel", ayref="pixel", xref="x", yref="y",
                                           showarrow=True, text="", arrowhead=2, arrowsize=size,
                                           arrowwidth=width, arrowcolor=color)
                    break
                run -= ln
            d += every

    if not compact:
        keep_clear = [P[k] for k in ("Sangachal", "Posof", "Eskisehir", "Thess", "Fier",
                                     "Kipoi", "Melendugno", "Strandzha", "Anapa")]
        sx, sy = P["Strandzha"]
        keep_clear += [(sx + 40, sy - 30), (sx + 80, sy - 30), (sx + 110, sy - 50)]  # Strandzha card
        arrows(full, pal["sea"], 105, 70, width=2.2, size=1.25, skip=keep_clear)
        # Supply direction on the cross-basin lines: Russia to Türkiye under
        # the Black Sea, North Africa to Italy across the Mediterranean.
        plen = lambda pts: sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts[:-1], pts[1:]))
        for pts, fracs in ((turkstream, (.25, .7)), (bluestream, (.3, .65)), (greenstream, (.3, .75)),
                           (transmed, (.55, .85)), (igb, (.85,))):
            for fr_ in fracs:
                arrows(pts, pal["ctx"], 10_000, fr_ * plen(pts), width=2.4, size=1.3, skip=keep_clear)
        arrows(btc, pal["oil"], 10_000, 160, width=2.0, size=1.0, skip=keep_clear)

    def txt(items, size, color, meta=None, visible=True, family=MONO, weight="bold", style="normal",
            shade=None, phone=False):
        if not items or (compact and not phone):
            return
        fig.add_trace(go.Scatter(
            x=[i[1] for i in items], y=[i[2] for i in items], mode="text",
            text=[i[0] for i in items],
            textfont=dict(family=family, size=size, color=color, shadow=shade or shadow,
                          weight=weight, style=style),
            hoverinfo="skip", showlegend=False, meta=meta, visible=visible))

    def leaders(rows, meta, visible):
        # Countries too small to hold even a code get it just offshore, joined
        # by a thin leader line to a dot inside the country.
        if not rows or compact:
            return
        lx, ly = [], []
        for x0, y0, x1, y1 in rows:
            lx += [x0, x1, None]; ly += [y0, y1, None]
        fig.add_trace(go.Scatter(x=lx, y=ly, mode="lines", hoverinfo="skip", showlegend=False,
                                 line=dict(color=pal["name"], width=1.2), meta=meta, visible=visible))
        fig.add_trace(go.Scatter(x=[r[2] for r in rows], y=[r[3] for r in rows], mode="markers",
                                 hoverinfo="skip", showlegend=False, meta=meta, visible=visible,
                                 marker=dict(size=4, color=pal["name"])))

    # Country names sit at the point furthest from every border (computed when
    # the map was built, kept clear of the pipelines and captions), so none
    # touches an outline. Two sets: short names and ISO codes for the full
    # view, and full names for the zoomed-in view (the page swaps them when the
    # visible span drops below views.detail_span).
    # Italy's base label moves right of the locator inset that covers its spot.
    # Country names are spelled out in both views, in a clean sans. The full
    # view keeps the short labels' positions (kept clear of the lines and
    # captions when the map was built); small countries get a smaller size.
    fix = {"TURKEY": "TÜRKIYE", "CYP": "CYPRUS"}
    full_names = {k: fix.get(v[0], v[0]) for k, v in geo["dlabels"].items()}
    small = {"Slovenia", "Croatia", "Bosnia and Herz.", "Montenegro", "Kosovo", "Albania",
             "Macedonia", "Moldova", "Armenia", "Azerbaijan", "Cyprus", "Switzerland", "Slovakia"}
    moved = {"Iraq": (872, 331), "Kazakhstan": (1006, 98), "Bosnia and Herz.": (322, 128), "Macedonia": (386, 214)}
    big_l, small_l = [], []
    for k, (n, x, y) in geo["labels"].items():
        if not compact and k == "Switzerland":
            continue     # under the locator inset
        if not compact and k == "Italy":
            x += 16      # clear of the locator inset that covers its spot
        x, y = moved.get(k, (x, y))
        (small_l if k in small else big_l).append((full_names.get(k, n), x, y))
    txt(big_l, 10, pal["name"], meta="base", family=SANS, weight=600)
    txt(small_l, 8, pal["name"], meta="base", family=SANS, weight=600)
    leaders(geo.get("leaders"), "base", True)
    dbig = [(fix.get(v[0], v[0]), v[1], v[2]) for k, v in geo["dlabels"].items() if k not in small]
    dsmall = [(fix.get(v[0], v[0]), v[1], v[2]) for k, v in geo["dlabels"].items() if k in small]
    txt(dbig, 10, pal["name"], meta="detail", visible=False, family=SANS, weight=600)
    txt(dsmall, 9, pal["name"], meta="detail", visible=False, family=SANS, weight=600)
    leaders(geo.get("dleaders"), "detail", False)
    seas = geo["seas"]
    txt([("Black Sea", *seas["Black"]), ("Caspian<br>Sea", seas["Caspian"][0] - 22, seas["Caspian"][1] - 6),
         ("Mediterranean Sea", seas["Med"][0] + 50, seas["Med"][1]), ("Adriatic<br>Sea", *seas["Adriatic"])], 13, pal["sea_t"], shade=sea_shadow,
        family=SERIF, weight="normal", style="italic")
    # The Sea of Azov, behind Crimea (about 36.6°E, 46.1°N in this projection).
    txt([("Sea of<br>Azov", 686, 90)], 9, pal["sea_t"], shade=sea_shadow,
        family=SERIF, weight="normal", style="italic")
    if compact:
        # The phone map is about a third of the desktop size, so it names only
        # the larger countries along the route and the three main seas.
        keep = {"Italy", "Greece", "Bulgaria", "Romania", "Turkey", "Ukraine", "Russia",
                "Georgia", "Iran", "Algeria", "Syria"}
        nudge = {"Bulgaria": (-6, -16), "Algeria": (22, 0), "Italy": (10, 0)}
        txt([(full_names.get(k, v[0]), v[1] + nudge.get(k, (0, 0))[0], v[2] + nudge.get(k, (0, 0))[1])
             for k, v in geo["labels"].items() if k in keep],
            8, pal["name"], family=SANS, weight=600, phone=True)
        txt([("Black Sea", *seas["Black"]), ("Caspian", seas["Caspian"][0] - 22, seas["Caspian"][1]),
             ("Mediterranean", seas["Med"][0] + 50, seas["Med"][1])], 9, pal["sea_t"],
            shade=sea_shadow, family=SERIF, weight="normal", style="italic", phone=True)
    ds = geo["dseas"]
    txt([("Aegean Sea", *ds["Aegean"]), ("Ionian Sea", *ds["Ionian"])], 13, pal["sea_t"], shade=sea_shadow,
        meta="detail", visible=False, family=SERIF, weight="normal", style="italic")
    tx = geo["txt"]
    if not compact:
        # Pipeline name boxes with what each line is, in the style of the
        # explainer maps this view follows. Years are first gas/oil.
        def box(x, y, text, border, color=pal["name"], to=None):
            # (x, y) is where the box sits; `to` is the point on the line it
            # names, joined by a thin leader.
            kw = dict(showarrow=False)
            if to:
                kw = dict(showarrow=True, ax=x, ay=y, axref="x", ayref="y", arrowcolor=border,
                          arrowwidth=1.1, arrowhead=0, standoff=2)
                x, y = to
            fig.add_annotation(x=x, y=y, xref="x", yref="y", text=text, align="center",
                               bgcolor=_rgba(pal["halo"], 0.94), bordercolor=border,
                               borderwidth=1, borderpad=3,
                               font=dict(family=MONO, size=9, color=color), **kw)
        mid = lambda pts, f=0.5: pts[min(len(pts) - 1, int(len(pts) * f))]
        ctxb = pal["ctx"]
        box(745, 112, "<b>TurkStream</b> · since 2020", ctxb, to=mid(turkstream, .35))
        box(752, 196, "<b>Blue Stream</b> · since 2003", ctxb, to=mid(bluestream, .45))
        box(285, 352, "<b>Greenstream</b> · Libya–Italy, 2004", ctxb, to=mid(greenstream, .6))
        box(105, 292, "<b>Transmed</b> · Algeria–Italy, 1983", ctxb, to=mid(transmed, .7))
        box(985, 296, "<b>BTC oil</b> · since 2006", pal["oil"], color=pal["oil"], to=mid(btc, .45))
        box(896, 162, "<b>SCP</b> · since 2006", accent, color=accent, to=mid(scp, .4))
        box(705, 318, "<b>TANAP</b> · since 2018", accent, color=accent, to=mid(tanap, .3))
        box(322, 302, "<b>TAP</b> · since 2020", accent, color=accent, to=mid(tap, .7))
        txt([("IGB", *tx["IGB"])], 9, pal["ctx"])
        # Sangachal: the corridor's start, a terminal rather than a border point.
        sx, sy = P["Sangachal"]
        fig.add_trace(go.Scatter(x=[sx], y=[sy], mode="markers", hoverinfo="skip", showlegend=False,
                                 marker=dict(size=26, color=_rgba(accent, 0.25), line=dict(width=0))))
        fig.add_trace(go.Scatter(x=[sx], y=[sy], mode="markers", hoverinfo="skip", showlegend=False,
                                 marker=dict(size=13, color=accent, line=dict(width=2.5, color=pal["halo"]))))
        fig.add_annotation(x=sx, y=sy, xref="x", yref="y", ax=-40, ay=46, showarrow=True,
                           arrowcolor=accent, arrowwidth=1.4, arrowhead=0,
                           text="<b>Sangachal terminal</b><br>Corridor origin",
                           bgcolor=_rgba(pal["halo"], 0.9), bordercolor=accent, borderwidth=1.5,
                           borderpad=3, font=dict(family=MONO, size=9, color=accent))

        # Key and summary, bottom right, in one box. Plain-text widths are
        # padded so the symbol, label and definition columns line up in the
        # monospaced font.
        dates = sorted(r["date"] for r in readings if r.get("flow") is not None and r.get("date"))
        snap = f"gas day {dates[-1]}" if dates else "no telemetry"
        def sym(glyph, color):
            return f'<span style="color:{color}">{glyph}</span>'
        rows = [(sym("━━━", accent), "Southern Gas Corridor", "Route", "Azerbaijan to Italy"),
                (sym("╍╍╍", pal["ctx"]), "Other gas pipeline", "Pipes", "SCP, TANAP, TAP"),
                (sym("╍╍╍", pal["oil"]), "Oil pipeline", "Data", "ENTSOG, daily"),
                (sym(" ● ", accent), "Live border reading", "Snapshot", snap),
                (sym(" ○ ", "#7a8597"), "No telemetry", "", "")]
        key = "<br>".join(f"{g} {lab.ljust(22)} <b>{k.ljust(9)}</b>{v}" for g, lab, k, v in rows)
        fig.add_annotation(x=W - 8, y=H - 8, xref="x", yref="y", xanchor="right", yanchor="bottom",
                           showarrow=False, align="left", text=key,
                           bgcolor=_rgba(pal["halo"], 0.96), bordercolor="#9db1d1",
                           borderwidth=1, borderpad=7,
                           font=dict(family=MONO, size=9, color=pal["name"]))

        # Scale bar and north arrow, bottom left. The conic projection keeps
        # scale true along about 39°N and 44.5°N; elsewhere on this map it is
        # within a few per cent, so the bar is a guide, not a ruler.
        px_km = geo["scale_px_per_km"]
        bx, by = 22, H - 18
        for km in (0, 500, 1000):
            fig.add_annotation(x=bx + km * px_km, y=by - 9, xref="x", yref="y", showarrow=False,
                               text=f"{km:,}" + (" km" if km == 1000 else ""), yanchor="bottom",
                               bgcolor=_rgba(pal["halo"], 0.92), borderpad=1.5,
                               font=dict(family=MONO, size=10, color=pal["name"]))
        fig.add_trace(go.Scatter(x=[bx, bx + 1000 * px_km], y=[by, by], mode="lines",
                                 hoverinfo="skip", showlegend=False,
                                 line=dict(color=_rgba(pal["halo"], 0.9), width=5)))
        fig.add_trace(go.Scatter(x=[bx, bx + 1000 * px_km], y=[by, by], mode="lines+markers",
                                 hoverinfo="skip", showlegend=False,
                                 line=dict(color=pal["name"], width=2),
                                 marker=dict(symbol="line-ns", size=8, color=pal["name"],
                                             line=dict(width=2, color=pal["name"]))))
        fig.add_annotation(x=0.012, y=0.20, xref="paper", yref="paper", ax=0, ay=26, showarrow=True,
                           arrowhead=2, arrowsize=1.4, arrowwidth=2, arrowcolor=pal["name"],
                           text="<b>N</b>", yanchor="bottom", bgcolor=_rgba(pal["halo"], 0.92),
                           borderpad=1, font=dict(family=MONO, size=11, color=pal["name"]))

        # Locator: where this view sits in Europe. Fixed to the frame, so it
        # stays put while the map is panned or zoomed.
        ins = geo["inset"]
        iw = 0.14; ih = iw * (W / H) / ins["aspect"]
        ix0, iy1 = 0.008, 0.985
        fig.add_layout_image(dict(source=f"/gasmap-inset.jpg?v={SAT_VERSION}", xref="paper",
                                  yref="paper", x=ix0, y=iy1, sizex=iw, sizey=ih, xanchor="left",
                                  yanchor="top", sizing="stretch", layer="above"))
        fr = ins["frame"]
        path = "M" + "L".join(f"{ix0 + u * iw:.4f},{iy1 - v * ih:.4f}" for u, v in fr) + "Z"
        fig.add_shape(type="path", path=path, xref="paper", yref="paper",
                      line=dict(color=accent, width=1.2), fillcolor=_rgba(accent, 0.10))
        fig.add_shape(type="rect", xref="paper", yref="paper", x0=ix0, x1=ix0 + iw,
                      y0=iy1 - ih, y1=iy1, line=dict(color=pal["name"], width=1),
                      fillcolor="rgba(0,0,0,0)")
        fig.add_annotation(x=ix0 + 0.006, y=iy1 - 0.012, xref="paper", yref="paper", showarrow=False,
                           xanchor="left", yanchor="top", text="<b>EUROPE</b>",
                           bgcolor=_rgba(pal["halo"], 0.9), borderpad=1,
                           font=dict(family=MONO, size=9, color=pal["name"]))

    # The map can be panned and zoomed (not on the phone layout, which is a
    # fixed picture): the axes may not leave the drawn area, and the aspect is
    # locked so countries never stretch.
    zoomable = not compact
    fig.update_xaxes(range=[0, W], visible=False, fixedrange=not zoomable, showgrid=False,
                     zeroline=False, showspikes=False, minallowed=0, maxallowed=W)
    fig.update_yaxes(range=[H, 0], visible=False, fixedrange=not zoomable, showgrid=False,
                     zeroline=False, scaleanchor="x", scaleratio=1, minallowed=0, maxallowed=H)
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0), hovermode="closest",
                      dragmode="pan" if zoomable else False)
    fig._edp_min_height = 150 if compact else 430
    fig._edp_views = None if compact else {
        **geo["views"],
        # A sharper copy of the basemap, loaded only once the map is zoomed in.
        "hires": dict(source=f"/gasmap-sat-hi.jpg?v={SAT_VERSION}", xref="x", yref="y", x=0, y=0,
                      sizex=W, sizey=H, xanchor="left", yanchor="top", sizing="stretch",
                      layer="below")}
    return fig
