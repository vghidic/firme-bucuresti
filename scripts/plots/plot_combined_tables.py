"""Generate Romanian charts from the persisted combined-analysis tables."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import psycopg
from matplotlib.colors import LogNorm
from matplotlib.ticker import FuncFormatter

from .plot_family_support import connect, save_figure


PLOT_STYLE = "seaborn-v0_8-whitegrid"
DEFAULT_OUTPUT_DIR = Path("plots") / "combined"
PAIR_FAMILIES = ("web_bl_bs_sl", "web_uu")
PAIR_METRICS = (
    ("revenue", "Cifră de afaceri netă"),
    ("profit_minus_loss", "Profit net minus pierdere netă"),
)
FAMILY_LABELS = {
    "webasig": "Asigurări (WEBASIG)",
    "web_bl_bs_sl": "WEB_BL_BS_SL",
    "web_brok": "Brokeri (WEB_BROK)",
    "webbrok": "Brokeri (WEBBROK)",
    "web_ifn": "IFN",
    "web_inst_de_credit": "Instituții de credit",
    "web_ip_ieme": "IP/IEME",
    "web_ir": "WEB_IR",
    "web_ong": "WEB_ONG",
    "web_pensii": "Pensii",
    "web_uu": "WEB_UU",
    "web_vm": "WEB_VM",
    "web_vs": "WEB_VS",
}
YEAR_GAP_LABELS = {
    0: "Același an",
    1: "Un an diferență",
    2: "Doi ani diferență",
}
YEAR_GAP_COLORS = {0: "#70AD47", 1: "#4472C4", 2: "#ED7D31"}


def _family_label(family: str) -> str:
    return FAMILY_LABELS.get(family, family)


def _year_gap_color(gap: int) -> str:
    if gap in YEAR_GAP_COLORS:
        return YEAR_GAP_COLORS[gap]
    return plt.get_cmap("tab10")(gap % 10)


def _set_symlog_ticks(axis: plt.Axes, direction: str, linthresh: float) -> None:
    limits = axis.get_xlim() if direction == "x" else axis.get_ylim()
    max_abs = max(abs(float(limits[0])), abs(float(limits[1])))
    if max_abs < linthresh:
        return
    max_exponent = int(np.floor(np.log10(max_abs)))
    min_exponent = int(np.ceil(np.log10(linthresh)))
    positive = {linthresh}
    exponents = list(range(min_exponent, max_exponent + 1, 3))
    if not exponents:
        exponents = [max_exponent]
    elif max_exponent - exponents[-1] >= 2:
        exponents.append(max_exponent)
    positive.update(10.0**exponent for exponent in exponents)
    positive_ticks = sorted(positive)
    ticks = [-value for value in reversed(positive_ticks)] + [0.0] + positive_ticks
    if direction == "x":
        axis.set_xticks(ticks)
    else:
        axis.set_yticks(ticks)


def _format_compact_tick(value: float, _: float) -> str:
    if value == 0:
        return "0"
    mantissa, exponent = f"{value:.0e}".split("e")
    return f"{mantissa}e{int(exponent)}"


def _fetch_frame(
    connection: psycopg.Connection,
    statement: str,
    parameters: tuple[object, ...] = (),
) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)
        columns = [description.name for description in cursor.description]
        while rows := cursor.fetchmany(50_000):
            frames.append(pd.DataFrame.from_records(rows, columns=columns))
    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)


def _check_analysis_tables(connection: psycopg.Connection) -> None:
    required_tables = (
        "analysis.family_timeline",
        "analysis.cui_family_presence",
        "analysis.family_near_year_pairs",
        "analysis.family_pair_summary",
        "analysis.family_metric_correlations",
        "analysis.build_metadata",
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT name, to_regclass(name) IS NOT NULL "
            "FROM unnest(%s::text[]) AS required(name)",
            (list(required_tables),),
        )
        missing = [name for name, exists in cursor.fetchall() if not exists]
    if missing:
        raise RuntimeError(
            "Lipsesc tabelele combinate necesare: "
            f"{', '.join(missing)}. Rulați mai întâi "
            "`uv run python -m scripts.analysis.build_combined_tables`."
        )


def _max_year_gap(connection: psycopg.Connection) -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT max_year_gap FROM analysis.build_metadata LIMIT 1")
        row = cursor.fetchone()
    if row is None:
        raise RuntimeError(
            "analysis.build_metadata nu conține configurația generatorului."
        )
    return int(row[0])


def _timeline_sources(
    connection: psycopg.Connection,
    families: tuple[str, ...] | None = None,
) -> list[str]:
    statement = (
        "SELECT DISTINCT family, year, source_table, filename "
        "FROM analysis.family_timeline "
        "CROSS JOIN LATERAL unnest(source_files) AS files(filename)"
    )
    parameters: tuple[object, ...] = ()
    if families:
        statement += " WHERE family = ANY(%s)"
        parameters = (list(families),)
    statement += " ORDER BY family, year, source_table, filename"
    sources = _fetch_frame(connection, statement, parameters)
    return [
        f"{family} {int(year)} ({table}): {filename}"
        for family, year, table, filename in sources.itertuples(
            index=False, name=None
        )
    ]


def _pair_sources(
    connection: psycopg.Connection,
    *,
    family_pair: tuple[str, str] | None = None,
    require_common_metrics: bool = False,
) -> list[str]:
    conditions = ["TRUE"]
    parameters: tuple[object, ...] = ()
    if family_pair is not None:
        conditions = ["family_a = %s", "family_b = %s"]
        parameters = family_pair
    if require_common_metrics:
        conditions.append(
            "((revenue_a IS NOT NULL AND revenue_b IS NOT NULL) OR "
            "(profit_minus_loss_a IS NOT NULL "
            "AND profit_minus_loss_b IS NOT NULL))"
        )
    where_clause = " AND ".join(conditions)
    statement = (
        "WITH pair_sources AS ("
        " SELECT family_a AS family, year_a AS year, "
        "source_table_a AS source_table, source_files_a AS source_files "
        "FROM analysis.family_near_year_pairs WHERE "
        + where_clause
        + " UNION ALL "
        " SELECT family_b AS family, year_b AS year, "
        "source_table_b AS source_table, source_files_b AS source_files "
        "FROM analysis.family_near_year_pairs WHERE "
        + where_clause
        + ") SELECT DISTINCT family, year, source_table, filename "
        "FROM pair_sources "
        "CROSS JOIN LATERAL unnest(source_files) AS files(filename) "
        "ORDER BY family, year, source_table, filename"
    )
    if family_pair is not None:
        parameters = family_pair + family_pair
    elif require_common_metrics:
        parameters = ()
    sources = _fetch_frame(connection, statement, parameters)
    return [
        f"{family} {int(year)} ({table}): {filename}"
        for family, year, table, filename in sources.itertuples(
            index=False, name=None
        )
    ]


def plot_family_coverage(
    connection: psycopg.Connection, output_dir: Path
) -> None:
    data = _fetch_frame(
        connection,
        "SELECT family, count(*)::bigint AS distinct_cuis "
        "FROM analysis.cui_family_presence GROUP BY family "
        "ORDER BY distinct_cuis",
    )
    if data.empty:
        raise RuntimeError("Nu există date de acoperire în analysis.cui_family_presence.")

    labels = [_family_label(str(family)) for family in data["family"]]
    figure, axis = plt.subplots(figsize=(11, max(6, 0.42 * len(data) + 2)))
    positions = np.arange(len(data))
    values = data["distinct_cuis"].to_numpy(dtype=float)
    axis.hlines(positions, 1, values, color="#4472C4", linewidth=2)
    axis.scatter(values, positions, color="#4472C4", s=32, zorder=3)
    axis.set_xscale("log")
    axis.set_xlim(left=1)
    axis.set(
        title="CUI-uri distincte în fiecare familie de raportare",
        xlabel="Număr de CUI-uri distincte (scară logaritmică)",
        ylabel="Familie de raportare",
    )
    axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    axis.set_yticks(positions, labels=labels)
    axis.invert_yaxis()
    axis.set_xlim(1, max(float(values.max()) * 2, 2))
    for position, value in enumerate(values):
        axis.text(value * 1.05, position, f"{value:,.0f}", va="center", fontsize=8)
    save_figure(
        figure,
        output_dir / "family_cui_coverage.png",
        _timeline_sources(connection),
    )


def plot_annual_family_coverage(
    connection: psycopg.Connection, output_dir: Path
) -> None:
    data = _fetch_frame(
        connection,
        "SELECT family, year, count(DISTINCT cui)::bigint AS distinct_cuis "
        "FROM analysis.family_timeline GROUP BY family, year "
        "ORDER BY family, year",
    )
    if data.empty:
        raise RuntimeError("Nu există raportări anuale în analysis.family_timeline.")

    matrix = data.pivot(
        index="family", columns="year", values="distinct_cuis"
    ).fillna(0)
    matrix = matrix.reindex(sorted(matrix.index), axis=0)
    years = [int(year) for year in matrix.columns]
    values = matrix.to_numpy(dtype=float)
    positive = values[values > 0]
    color_max = max(float(positive.max()), float(positive.min()) * 1.01)
    figure, axis = plt.subplots(
        figsize=(max(11, 0.7 * len(years) + 4), max(6, 0.43 * len(matrix) + 2))
    )
    image = axis.imshow(
        np.ma.masked_where(values == 0, values),
        aspect="auto",
        interpolation="nearest",
        cmap="YlGnBu",
        norm=LogNorm(vmin=float(positive.min()), vmax=color_max),
    )
    axis.set_xticks(np.arange(len(years)), labels=years)
    axis.set_yticks(
        np.arange(len(matrix)),
        labels=[_family_label(str(family)) for family in matrix.index],
    )
    axis.set(
        title="Acoperirea anuală în familiile de raportare",
        xlabel="Anul raportării",
        ylabel="Familie de raportare",
    )
    axis.tick_params(axis="x", rotation=45)
    colorbar = figure.colorbar(image, ax=axis, pad=0.02)
    colorbar.set_label("CUI-uri distincte (scară logaritmică)")
    save_figure(
        figure,
        output_dir / "family_annual_coverage.png",
        _timeline_sources(connection),
    )


def plot_near_year_pair_counts(
    connection: psycopg.Connection, output_dir: Path, max_year_gap: int, top_n: int = 20
) -> None:
    overall = _fetch_frame(
        connection,
        "SELECT family_a, family_b, count(*)::bigint AS pair_count, "
        "count(DISTINCT cui)::bigint AS distinct_cuis "
        "FROM analysis.family_near_year_pairs GROUP BY family_a, family_b",
    )
    if overall.empty:
        raise RuntimeError("Nu există perechi de raportări apropiate pentru grafic.")

    overall["family_pair"] = overall.apply(
        lambda row: (
            f"{_family_label(str(row['family_a']))} + "
            f"{_family_label(str(row['family_b']))}"
        ),
        axis=1,
    )
    overall = overall.sort_values("pair_count").tail(top_n).reset_index(drop=True)
    log_counts = np.log10(overall["pair_count"].to_numpy(dtype=float) + 1)
    max_log = float(log_counts.max())
    figure, axis = plt.subplots(
        figsize=(13, max(7, 0.43 * len(overall) + 2))
    )
    positions = np.arange(len(overall))
    axis.barh(positions, log_counts, color="#4472C4")
    labels = [
        f"{_family_label(str(row.family_a))} + {_family_label(str(row.family_b))}"
        for row in overall.itertuples(index=False)
    ]
    axis.set_yticks(positions, labels=labels)
    axis.invert_yaxis()
    axis.set(
        title=(
            f"Top {len(overall)} perechi de familii cu rapoarte la cel mult "
            f"{max_year_gap} ani diferență"
        ),
        xlabel="Număr de perechi CUI/an (axa log10)",
        ylabel="Pereche de familii",
    )
    tick_values = [
        10**power
        for power in range(int(np.floor(np.log10(float(overall["pair_count"].max())))) + 1)
    ]
    axis.set_xticks(
        np.log10(np.asarray(tick_values, dtype=float) + 1),
        labels=[f"{value:,.0f}" for value in tick_values],
    )
    axis.set_xlim(0, max_log * 1.35)
    for position, row in enumerate(overall.itertuples(index=False)):
        axis.text(
            log_counts[position] + max_log * 0.015,
            position,
            f"{int(row.pair_count):,} perechi · {int(row.distinct_cuis):,} CUI-uri",
            va="center",
            fontsize=7,
        )
    save_figure(
        figure,
        output_dir / "family_near_year_pair_counts.png",
        _pair_sources(connection),
    )

    by_gap = _fetch_frame(
        connection,
        "SELECT family_a, family_b, year_gap, observation_pair_count "
        "FROM analysis.family_pair_summary",
    )
    selected_pairs = set(
        zip(overall["family_a"].astype(str), overall["family_b"].astype(str))
    )
    by_gap = by_gap.loc[
        by_gap.apply(
            lambda row: (str(row["family_a"]), str(row["family_b"]))
            in selected_pairs,
            axis=1,
        )
    ].copy()
    by_gap["family_pair"] = by_gap.apply(
        lambda row: (
            f"{_family_label(str(row['family_a']))} + "
            f"{_family_label(str(row['family_b']))}"
        ),
        axis=1,
    )
    gap_counts = by_gap.pivot(
        index="family_pair",
        columns="year_gap",
        values="observation_pair_count",
    ).fillna(0)
    gap_counts = gap_counts.reindex(
        index=labels,
        columns=list(range(max_year_gap + 1)),
        fill_value=0,
    )
    gap_totals = gap_counts.sum(axis=1).replace(0, np.nan)
    gap_shares = gap_counts.div(gap_totals, axis=0).fillna(0).mul(100)
    figure, axis = plt.subplots(
        figsize=(13, max(7, 0.43 * len(gap_shares) + 2))
    )
    positions = np.arange(len(gap_shares))
    left = np.zeros(len(gap_shares))
    for gap in range(max_year_gap + 1):
        shares = gap_shares[gap].to_numpy(dtype=float)
        axis.barh(
            positions,
            shares,
            left=left,
            label=YEAR_GAP_LABELS.get(gap, f"{gap} ani diferență"),
            color=_year_gap_color(gap),
        )
        left += shares
    gap_labels = [
        f"{label} · {int(row.pair_count):,} perechi / "
        f"{int(row.distinct_cuis):,} CUI-uri"
        for label, row in zip(labels, overall.itertuples(index=False))
    ]
    axis.set_yticks(positions, labels=gap_labels)
    axis.invert_yaxis()
    axis.set(
        title=(
            "Structura perechilor după diferența dintre ani "
            f"(prag maxim: {max_year_gap} ani)"
        ),
        xlabel="Ponderea perechilor din familia respectivă (%)",
        ylabel="Pereche de familii",
        xlim=(0, 100),
    )
    axis.legend(
        title="Diferența dintre ani",
        loc="upper center",
        bbox_to_anchor=(0.5, -0.12),
        ncol=max_year_gap + 1,
    )
    save_figure(
        figure,
        output_dir / "family_near_year_pair_gap_distribution.png",
        _pair_sources(connection),
    )


def plot_metric_correlations(
    connection: psycopg.Connection, output_dir: Path, max_year_gap: int
) -> None:
    data = _fetch_frame(
        connection,
        "SELECT family_a, family_b, metric, comparable_pair_count, "
        "distinct_cui_count, pair_weighted_pearson, cui_mean_pearson "
        "FROM analysis.family_metric_correlations "
        "ORDER BY distinct_cui_count DESC, family_a, family_b, metric",
    )
    if data.empty:
        raise RuntimeError(
            "Nu există corelații numerice pentru indicatorii mapați."
        )
    data = data.dropna(
        subset=["pair_weighted_pearson", "cui_mean_pearson"], how="all"
    )
    if data.empty:
        raise RuntimeError(
            "Coeficienții Pearson nu pot fi calculați pentru perechile existente."
        )

    metric_labels = dict(PAIR_METRICS)
    data["label"] = data.apply(
        lambda row: (
            f"{_family_label(str(row['family_a']))} + "
            f"{_family_label(str(row['family_b']))} · "
            f"{metric_labels.get(str(row['metric']), str(row['metric']))} "
            f"(n={int(row['distinct_cui_count']):,} CUI-uri)"
        ),
        axis=1,
    )
    data = data.iloc[::-1].reset_index(drop=True)
    positions = np.arange(len(data), dtype=float)
    figure, axis = plt.subplots(
        figsize=(14, max(8, 0.38 * len(data) + 2))
    )
    plot_series = (
        ("pair_weighted_pearson", "Ponderată pe perechi", "#ED7D31", -0.13, "o"),
        ("cui_mean_pearson", "După media per CUI", "#4472C4", 0.13, "D"),
    )
    for column, label, color, offset, marker in plot_series:
        values = pd.to_numeric(data[column], errors="coerce")
        known = values.notna()
        axis.scatter(
            values[known],
            positions[known] + offset,
            label=label,
            color=color,
            marker=marker,
            s=35,
            zorder=3,
        )
    axis.axvline(0, color="black", linewidth=0.8)
    axis.set_yticks(positions, labels=data["label"])
    axis.set_xlim(-1.05, 1.05)
    axis.set(
        title=(
            "Asocierea dintre indicatori în perechi de ani apropiați "
            f"(cel mult {max_year_gap} ani diferență)"
        ),
        xlabel="Coeficientul Pearson descriptiv",
        ylabel="Familii și indicator (n = CUI-uri distincte)",
    )
    axis.grid(axis="x", alpha=0.35)
    axis.legend(loc="lower right")
    save_figure(
        figure,
        output_dir / "family_metric_correlations.png",
        _pair_sources(connection, require_common_metrics=True),
    )


def _plot_metric_pair(
    axis: plt.Axes,
    data: pd.DataFrame,
    metric: str,
    label: str,
) -> None:
    left_column = f"{metric}_a"
    right_column = f"{metric}_b"
    valid = data.dropna(subset=[left_column, right_column])
    if valid.empty:
        axis.text(
            0.5,
            0.5,
            "Nu există perechi cu valori numerice pe ambele părți",
            ha="center",
            va="center",
            transform=axis.transAxes,
        )
        axis.set_title(label)
        return

    values_a = pd.to_numeric(valid[left_column], errors="coerce")
    values_b = pd.to_numeric(valid[right_column], errors="coerce")
    valid = valid.assign(_value_a=values_a, _value_b=values_b).dropna(
        subset=["_value_a", "_value_b"]
    )
    for gap in sorted(valid["year_gap"].unique()):
        gap_data = valid.loc[valid["year_gap"] == gap]
        axis.scatter(
            gap_data["_value_a"],
            gap_data["_value_b"],
            s=5,
            alpha=0.18,
            rasterized=True,
            color=YEAR_GAP_COLORS.get(int(gap), "#7F7F7F"),
            label=YEAR_GAP_LABELS.get(int(gap), f"{int(gap)} ani"),
        )

    minimum = float(min(valid["_value_a"].min(), valid["_value_b"].min()))
    maximum = float(max(valid["_value_a"].max(), valid["_value_b"].max()))
    if minimum == maximum:
        padding = max(abs(minimum) * 0.05, 1)
        minimum -= padding
        maximum += padding
    axis.plot(
        [minimum, maximum],
        [minimum, maximum],
        linestyle="--",
        linewidth=0.8,
        color="#555555",
        label="Valori egale",
    )
    axis.set_xscale("symlog", linthresh=1_000)
    axis.set_yscale("symlog", linthresh=1_000)
    _set_symlog_ticks(axis, "x", 1_000)
    _set_symlog_ticks(axis, "y", 1_000)
    axis.xaxis.set_major_formatter(FuncFormatter(_format_compact_tick))
    axis.yaxis.set_major_formatter(FuncFormatter(_format_compact_tick))
    axis.set(
        title=(
            f"{label}\n{len(valid):,} perechi · "
            f"{valid['cui'].nunique():,} CUI-uri distincte"
        ),
        xlabel=f"WEB_BL_BS_SL (RON)",
        ylabel="WEB_UU (RON)",
    )
    axis.legend(loc="best", fontsize=8)


def plot_core_family_relationships(
    connection: psycopg.Connection, output_dir: Path, max_year_gap: int
) -> None:
    data = _fetch_frame(
        connection,
        "SELECT cui, year_gap, revenue_a, revenue_b, "
        "profit_minus_loss_a, profit_minus_loss_b "
        "FROM analysis.family_near_year_pairs "
        "WHERE family_a = %s AND family_b = %s",
        PAIR_FAMILIES,
    )
    if data.empty:
        raise RuntimeError(
            "Nu există perechi temporale între WEB_BL_BS_SL și WEB_UU."
        )

    figure, axes = plt.subplots(1, 2, figsize=(14, 6))
    for axis, (metric, label) in zip(axes, PAIR_METRICS):
        _plot_metric_pair(axis, data, metric, label)
    figure.suptitle(
        "Valori WEB_BL_BS_SL și WEB_UU pentru același CUI "
        f"(raportări la cel mult {max_year_gap} ani diferență)"
    )
    save_figure(
        figure,
        output_dir / "web_bl_bs_sl_web_uu_near_year_values.png",
        _pair_sources(
            connection,
            family_pair=PAIR_FAMILIES,
            require_common_metrics=True,
        ),
    )


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "encoding", "").lower() != "utf-8":
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Generează grafice din tabelele PostgreSQL din schema analysis."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directorul de ieșire (implicit: plots/combined).",
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plt.style.use(PLOT_STYLE)

    with connect() as connection:
        _check_analysis_tables(connection)
        max_year_gap = _max_year_gap(connection)
        plot_family_coverage(connection, args.output_dir)
        plot_annual_family_coverage(connection, args.output_dir)
        plot_near_year_pair_counts(connection, args.output_dir, max_year_gap)
        plot_metric_correlations(connection, args.output_dir, max_year_gap)
        plot_core_family_relationships(connection, args.output_dir, max_year_gap)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
