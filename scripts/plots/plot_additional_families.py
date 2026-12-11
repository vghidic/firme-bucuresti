"""Generate Romanian charts for WEB_UU, WEB_ONG, and specialist reports."""

from __future__ import annotations

import argparse
import logging
import math
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import FuncFormatter

from .plot_family_support import (
    RegisteredTable,
    connect,
    discover_tables,
    fetch_registered_rows,
    normalize_cui_year,
    normalize_numeric_columns,
    save_figure,
    source_captions_for_tables,
)


PLOT_STYLE = "seaborn-v0_8-whitegrid"
MONEY_FORMATTER = FuncFormatter(lambda value, _: f"{value:,.0f}")


def load_web_uu(
    connection,
) -> tuple[pd.DataFrame, list[str]]:
    tables = discover_tables(connection, ("web_uu%",))
    if not tables:
        raise RuntimeError("Nu există tabele WEB_UU active cu rânduri importate.")
    fields = {
        "caen": ("caen",),
        "revenue": ("cifra_de_afaceri_neta",),
        "profit": ("profit_net", "profitul_net"),
        "loss": ("pierdere_neta", "pierdere_net"),
    }
    data = fetch_registered_rows(connection, tables, fields)
    data = normalize_cui_year(data, "WEB_UU")
    data = normalize_numeric_columns(data, ("revenue", "profit", "loss"), "WEB_UU")
    data["net_result"] = (data["profit"] - data["loss"]).where(
        data["profit"].notna() & data["loss"].notna()
    )
    return data, source_captions_for_tables(connection, tables)


def plot_web_uu(data: pd.DataFrame, output_dir: Path, sources: list[str]) -> None:
    annual_counts = data.groupby("year")["cui"].nunique().sort_index()
    figure, axis = plt.subplots(figsize=(11, 5))
    axis.bar(annual_counts.index, annual_counts.values, color="#4472C4")
    axis.set(
        title="CUI-uri raportate anual în familia WEB_UU",
        xlabel="Anul raportării",
        ylabel="Număr de CUI-uri distincte",
    )
    axis.set_xticks(annual_counts.index)
    axis.tick_params(axis="x", rotation=45)
    axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    save_figure(figure, output_dir / "web_uu_annual_coverage.png", sources)

    figure, axes = plt.subplots(2, 1, figsize=(11, 9), sharex=True)
    for axis, column, label, color in (
        (axes[0], "revenue", "Cifră de afaceri netă", "#4472C4"),
        (axes[1], "net_result", "Profit net minus pierdere netă", "#ED7D31"),
    ):
        summary = data.groupby("year")[column].quantile([0.1, 0.5, 0.9]).unstack()
        summary = summary.dropna(subset=[0.5])
        if summary.empty:
            axis.text(
                0.5,
                0.5,
                "Nu există valori numerice disponibile",
                ha="center",
                va="center",
                transform=axis.transAxes,
            )
            axis.set_title(label)
            continue
        axis.plot(summary.index, summary[0.5], marker="o", color=color, label="Mediană")
        axis.fill_between(
            summary.index,
            summary[0.1],
            summary[0.9],
            color=color,
            alpha=0.18,
            label="Percentilele 10–90",
        )
        axis.set_title(label)
        axis.set_yscale("symlog", linthresh=1_000)
        axis.yaxis.set_major_formatter(MONEY_FORMATTER)
        axis.set_ylabel("Valoare (RON)")
        axis.legend()
    axes[-1].set_xlabel("Anul raportării")
    axes[-1].set_xticks(annual_counts.index)
    axes[-1].tick_params(axis="x", rotation=45)
    figure.suptitle("Distribuția anuală a indicatorilor WEB_UU")
    save_figure(figure, output_dir / "web_uu_financial_distributions.png", sources)

    known = data.dropna(subset=["net_result"]).copy()
    if known.empty:
        raise RuntimeError(
            "WEB_UU nu are rânduri cu profitul și pierderea netă cunoscute simultan."
        )
    known["category"] = "Echilibru"
    known.loc[known["net_result"] > 0, "category"] = "Profit net"
    known.loc[known["net_result"] < 0, "category"] = "Pierdere netă"
    categories = ["Profit net", "Echilibru", "Pierdere netă"]
    counts = (
        known.groupby(["year", "category"])["cui"]
        .nunique()
        .unstack(fill_value=0)
        .reindex(columns=categories, fill_value=0)
    )
    shares = counts.div(counts.sum(axis=1), axis=0).mul(100)
    figure, axis = plt.subplots(figsize=(11, 5))
    axis.stackplot(
        shares.index,
        *(shares[category].to_numpy() for category in categories),
        labels=categories,
        colors=["#70AD47", "#A5A5A5", "#C0504D"],
        alpha=0.9,
    )
    axis.set(
        title="Ponderea profitului, echilibrului și pierderii în WEB_UU",
        xlabel="Anul raportării",
        ylabel="Ponderea CUI-urilor cu rezultat cunoscut (%)",
        ylim=(0, 100),
    )
    axis.set_xticks(shares.index)
    axis.tick_params(axis="x", rotation=45)
    axis.legend(loc="upper left")
    save_figure(figure, output_dir / "web_uu_profit_loss_shares.png", sources)


ONG_PREFIXES = {
    "income_total": ("venituri_totale_la_31_12",),
    "expense_total": ("cheltuieli_totale_la_31_12",),
    "surplus": ("excedent_profit_la_31_12",),
    "deficit": ("deficit_pierdere_la_31_12",),
    "income_nonprofit": (
        "venituri_din_activitatile_fara_scop_patrimonial_la_31_12",
    ),
    "expense_nonprofit": (
        "cheltuieli_privind_activitatile_fara_scop_patrimonial_la_31_12",
    ),
    "income_special": (
        "venituri_din_activitatile_cu_destinatie_speciala_la_31_12",
    ),
    "expense_special": (
        "cheltuieli_privind_activitatile_cu_destinatie_speciala_la_31_12",
    ),
    "income_economic": ("venituri_din_activitatile_economice_la_31_12",),
    "expense_economic": ("cheltuieli_privind_activitatile_economice_la_31_12",),
}

ONG_ACTIVITY_LABELS = {
    "nonprofit": "Activități fără scop patrimonial",
    "special": "Activități cu destinație specială",
    "economic": "Activități economice",
}


def choose_prefixed_column(
    columns: frozenset[str], prefixes: tuple[str, ...], table_name: str
) -> tuple[str, ...]:
    for prefix in prefixes:
        matches = sorted(column for column in columns if column.startswith(prefix))
        if len(matches) == 1:
            return (matches[0],)
        if len(matches) > 1:
            exact_year_matches = [
                column
                for column in matches
                if re.fullmatch(re.escape(prefix) + r"(?:_\d{4})?", column)
            ]
            if len(exact_year_matches) == 1:
                return (exact_year_matches[0],)
            raise RuntimeError(
                f"Coloane ambigue pentru {prefix} în {table_name}: "
                f"{', '.join(matches)}"
            )
    return ()


def load_web_ong(
    connection,
) -> tuple[pd.DataFrame, list[str]]:
    tables = discover_tables(connection, ("web_ong%",))
    if not tables:
        raise RuntimeError("Nu există tabele WEB_ONG active cu rânduri importate.")

    fields = {name: () for name in ONG_PREFIXES}
    fields_by_table: dict[str, dict[str, tuple[str, ...]]] = {}
    for table in tables:
        fields_by_table[table.name] = {
            name: choose_prefixed_column(
                table.columns, prefixes, table.name
            )
            for name, prefixes in ONG_PREFIXES.items()
        }
        selected = [
            f"{name}={columns[0]}"
            for name, columns in fields_by_table[table.name].items()
            if columns
        ]
        if not {"income_total", "expense_total"}.issubset(
            fields_by_table[table.name]
        ):
            raise RuntimeError(f"Lipsește structura de venituri/cheltuieli din {table.name}.")
        if not fields_by_table[table.name]["income_total"] or not fields_by_table[
            table.name
        ]["expense_total"]:
            raise RuntimeError(
                f"{table.name} nu are coloane identificabile pentru venituri și "
                "cheltuieli totale realizate."
            )
        print(f"Coloane WEB_ONG selectate din {table.name}: {', '.join(selected)}")

    data = fetch_registered_rows(
        connection, tables, fields, fields_by_table=fields_by_table
    )
    data = normalize_cui_year(data, "WEB_ONG")
    numeric_columns = tuple(ONG_PREFIXES)
    data = normalize_numeric_columns(data, numeric_columns, "WEB_ONG")

    has_surplus = data["surplus"].notna()
    has_deficit = data["deficit"].notna()
    valid_outcome = (
        (has_surplus | has_deficit)
        & ~data["_surplus_invalid"]
        & ~data["_deficit_invalid"]
    )
    data["net_result"] = (
        data["surplus"].fillna(0) - data["deficit"].fillna(0)
    ).where(valid_outcome)
    return data, source_captions_for_tables(connection, tables)


def plot_web_ong_totals(data: pd.DataFrame, output_dir: Path, sources: list[str]) -> None:
    figure, axis = plt.subplots(figsize=(11, 6))
    plotted = False
    for column, label, color in (
        ("income_total", "Venituri totale", "#4472C4"),
        ("expense_total", "Cheltuieli totale", "#ED7D31"),
    ):
        summary = data.groupby("year")[column].median().dropna()
        if summary.empty:
            continue
        axis.plot(summary.index, summary.values, marker="o", label=label, color=color)
        plotted = True
    if not plotted:
        raise RuntimeError("WEB_ONG nu are valori numerice pentru totalurile anuale.")
    axis.set(
        title="Venituri și cheltuieli totale mediane în WEB_ONG",
        xlabel="Anul raportării",
        ylabel="Mediană per CUI (RON)",
    )
    axis.set_yscale("symlog", linthresh=1_000)
    axis.yaxis.set_major_formatter(MONEY_FORMATTER)
    axis.set_xticks(sorted(data["year"].unique()))
    axis.tick_params(axis="x", rotation=45)
    axis.legend()
    save_figure(figure, output_dir / "web_ong_total_income_expense.png", sources)


def plot_web_ong_activities(
    data: pd.DataFrame, output_dir: Path, sources: list[str]
) -> None:
    figure, axes = plt.subplots(3, 1, figsize=(11, 11), sharex=True)
    for axis, (key, label) in zip(axes, ONG_ACTIVITY_LABELS.items()):
        income_column = f"income_{key}"
        expense_column = f"expense_{key}"
        plotted = False
        for column, series_label, color in (
            (income_column, "Venituri", "#4472C4"),
            (expense_column, "Cheltuieli", "#ED7D31"),
        ):
            summary = data.groupby("year")[column].median().dropna()
            if summary.empty:
                continue
            axis.plot(
                summary.index,
                summary.values,
                marker="o",
                color=color,
                label=series_label,
            )
            plotted = True
        axis.set_title(label)
        axis.set_yscale("symlog", linthresh=1_000)
        axis.yaxis.set_major_formatter(MONEY_FORMATTER)
        axis.set_ylabel("Mediană (RON)")
        if plotted:
            axis.legend()
        else:
            axis.text(
                0.5,
                0.5,
                "Câmpurile realizate nu sunt disponibile",
                ha="center",
                va="center",
                transform=axis.transAxes,
            )
    axes[-1].set_xlabel("Anul raportării")
    axes[-1].set_xticks(sorted(data["year"].unique()))
    axes[-1].tick_params(axis="x", rotation=45)
    figure.suptitle("Venituri și cheltuieli mediane pe tip de activitate (WEB_ONG)")
    save_figure(figure, output_dir / "web_ong_activity_income_expense.png", sources)


def plot_web_ong_outcomes(
    data: pd.DataFrame, output_dir: Path, sources: list[str]
) -> None:
    known = data.dropna(subset=["net_result"]).copy()
    if known.empty:
        raise RuntimeError("WEB_ONG nu are excedente/deficite numerice utilizabile.")
    known["category"] = "Echilibru"
    known.loc[known["net_result"] > 0, "category"] = "Excedent"
    known.loc[known["net_result"] < 0, "category"] = "Deficit"
    categories = ["Excedent", "Echilibru", "Deficit"]
    counts = (
        known.groupby(["year", "category"])["cui"]
        .nunique()
        .unstack(fill_value=0)
        .reindex(columns=categories, fill_value=0)
    )
    shares = counts.div(counts.sum(axis=1), axis=0).mul(100)
    figure, axis = plt.subplots(figsize=(11, 5))
    axis.stackplot(
        shares.index,
        *(shares[category].to_numpy() for category in categories),
        labels=categories,
        colors=["#70AD47", "#A5A5A5", "#C0504D"],
        alpha=0.9,
    )
    axis.set(
        title="Ponderea excedentului, echilibrului și deficitului în WEB_ONG",
        xlabel="Anul raportării",
        ylabel="Ponderea CUI-urilor cu rezultat cunoscut (%)",
        ylim=(0, 100),
    )
    axis.set_xticks(shares.index)
    axis.tick_params(axis="x", rotation=45)
    axis.legend(loc="upper left")
    save_figure(figure, output_dir / "web_ong_surplus_deficit_shares.png", sources)


SPECIALIST_PATTERNS = (
    "webasig%",
    "webbrok%",
    "web_brok%",
    "web_ifn%",
    "web_inst_de_credit%",
    "web_instit_de_credit%",
    "web_ip_ieme%",
    "web_pensii%",
    "web_vm%",
    "web_vs%",
)

SPECIALIST_LABELS = {
    "webasig": "Asigurări (WEBASIG)",
    "webbrok": "Brokeri (WEBBROK)",
    "web_brok": "Brokeri (WEB_BROK)",
    "web_ifn": "IFN",
    "web_inst_de_credit": "Instituții de credit",
    "web_instit_de_credit": "Instituții de credit",
    "web_ip_ieme": "IP/IEME",
    "web_pensii": "Pensii",
    "web_vm": "WEB_VM",
    "web_vs": "WEB_VS",
}

PROFIT_CANDIDATES = (
    "profit_net",
    "profitul_net",
    "rezultatul_net_profit",
    "rezultatul_net_al_exercitiului_financiar_profit",
)
LOSS_CANDIDATES = (
    "pierdere_neta",
    "pierdere_net",
    "rezultatul_net_pierdere",
    "rezultatul_net_al_exercitiului_financiar_pierdere",
)
DIRECT_RESULT_CANDIDATES = (
    "profit_sau_pierdere_din_operatiuni_continue_dupa_impozitare",
    "profit_sau_pierdere_aferent_exerci_iului",
    "profit_sau_pierdere_aferent_exercitiului",
    "profit_sau_pierdere_aferent_a_exercitiului",
)


def normalize_specialist_family(table_name: str) -> str:
    family = re.sub(r"_[0-9a-f]{8}$", "", table_name)
    if family.endswith("_an"):
        family = family[:-3]
    if family == "web_instit_de_credit":
        return "web_inst_de_credit"
    return family


def _first_column(columns: frozenset[str], candidates: tuple[str, ...]) -> str | None:
    return next((candidate for candidate in candidates if candidate in columns), None)


def _specialist_table_metric(
    table: RegisteredTable, family: str
) -> tuple[str, str, dict[str, tuple[str, ...]]]:
    profit = _first_column(table.columns, PROFIT_CANDIDATES)
    loss = _first_column(table.columns, LOSS_CANDIDATES)
    if profit and loss:
        return (
            "profit_loss",
            "Profit net minus pierdere netă",
            {
                "revenue": ("cifra_de_afaceri_neta",),
                "profit": (profit,),
                "loss": (loss,),
                "direct_result": (),
            },
        )

    if family == "web_inst_de_credit":
        direct = _first_column(table.columns, (DIRECT_RESULT_CANDIDATES[0],))
        if direct:
            return (
                "direct",
                "Rezultat din operațiuni continue după impozitare",
                {
                    "revenue": ("cifra_de_afaceri_neta",),
                    "profit": (),
                    "loss": (),
                    "direct_result": (direct,),
                },
            )

    direct_matches = [
        column
        for column in DIRECT_RESULT_CANDIDATES[1:]
        if column in table.columns
    ]
    if len(direct_matches) == 1:
        direct = direct_matches[0]
        return (
            "direct",
            "Rezultat aferent exercițiului raportat",
            {
                "revenue": ("cifra_de_afaceri_neta",),
                "profit": (),
                "loss": (),
                "direct_result": (direct,),
            },
        )

    return (
        "none",
        "Rezultat numeric neidentificat fără ambiguitate",
        {
            "revenue": ("cifra_de_afaceri_neta",),
            "profit": (),
            "loss": (),
            "direct_result": (),
        },
    )


def load_specialist_families(connection):
    tables = discover_tables(connection, SPECIALIST_PATTERNS)
    if not tables:
        raise RuntimeError("Nu există tabele specializate active cu rânduri importate.")
    grouped_tables: dict[str, list[RegisteredTable]] = {}
    for table in tables:
        family = normalize_specialist_family(table.name)
        if family not in SPECIALIST_LABELS:
            logging.warning("Familia specializată %s nu are etichetă configurată.", family)
            continue
        grouped_tables.setdefault(family, []).append(table)

    results: dict[str, pd.DataFrame] = {}
    metric_frames: dict[tuple[str, str], list[pd.DataFrame]] = {}
    all_tables: list[RegisteredTable] = []
    metric_tables: list[RegisteredTable] = []
    for family, family_tables in sorted(grouped_tables.items()):
        fields = {
            "revenue": ("cifra_de_afaceri_neta",),
            "profit": PROFIT_CANDIDATES,
            "loss": LOSS_CANDIDATES,
            "direct_result": DIRECT_RESULT_CANDIDATES,
        }
        family_frames: list[pd.DataFrame] = []
        for table in family_tables:
            mode, metric_label, selected_fields = _specialist_table_metric(
                table, family
            )
            data = fetch_registered_rows(
                connection,
                [table],
                fields,
                fields_by_table={table.name: selected_fields},
            )
            data = normalize_cui_year(data, f"{SPECIALIST_LABELS[family]} ({table.name})")
            data = normalize_numeric_columns(
                data, ("revenue", "profit", "loss", "direct_result"), family
            )
            if mode == "profit_loss":
                data["net_result"] = (data["profit"] - data["loss"]).where(
                    data["profit"].notna() & data["loss"].notna()
                )
                metric_frames.setdefault((family, metric_label), []).append(data)
                metric_tables.append(table)
            elif mode == "direct":
                data["net_result"] = data["direct_result"]
                metric_frames.setdefault((family, metric_label), []).append(data)
                metric_tables.append(table)
            else:
                data["net_result"] = float("nan")
            data["family"] = SPECIALIST_LABELS[family]
            family_frames.append(data)
        family_data = pd.concat(family_frames, ignore_index=True)
        duplicates = family_data.duplicated(["cui", "year"], keep=False)
        if duplicates.any():
            raise ValueError(
                f"{SPECIALIST_LABELS[family]} are {int(duplicates.sum())} rânduri "
                "duplicate CUI/an între variantele de schemă."
            )
        results[family] = family_data
        all_tables.extend(family_tables)
    metric_results = {
        key: pd.concat(frames, ignore_index=True)
        for key, frames in metric_frames.items()
    }
    return results, metric_results, all_tables, metric_tables


def plot_specialist_coverage(
    results: dict[str, pd.DataFrame],
    output_dir: Path,
    sources: list[str],
) -> None:
    figure, axis = plt.subplots(figsize=(12, 7))
    plotted = 0
    for family, data in results.items():
        counts = data.groupby("year")["cui"].nunique().sort_index()
        if counts.empty:
            continue
        axis.plot(
            counts.index,
            counts.values,
            marker="o",
            label=SPECIALIST_LABELS[family],
        )
        plotted += 1
    if not plotted:
        raise RuntimeError("Familiile specializate nu conțin observații CUI/an.")
    axis.set(
        title="Numărul anual de CUI-uri în familiile financiare specializate",
        xlabel="Anul raportării",
        ylabel="Număr de CUI-uri distincte",
    )
    axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    axis.legend(loc="upper left", ncol=2)
    save_figure(figure, output_dir / "specialist_family_coverage.png", sources)


def plot_specialist_results(
    results: dict[tuple[str, str], pd.DataFrame],
    output_dir: Path,
    sources: list[str],
) -> None:
    columns = 2
    if not results:
        raise RuntimeError("Nicio familie specializată nu are un indicator de rezultat clar.")
    rows = math.ceil(len(results) / columns)
    figure, axes = plt.subplots(rows, columns, figsize=(14, 3.4 * rows), squeeze=False)
    summary_rows: list[dict[str, object]] = []
    for axis, ((family, metric_label), data) in zip(axes.flat, results.items()):
        known = data.dropna(subset=["net_result"])
        if known.empty:
            axis.text(
                0.5,
                0.5,
                "Nu există un rezultat numeric comun\nîn variantele de schemă",
                ha="center",
                va="center",
                transform=axis.transAxes,
            )
            axis.set_title(f"{SPECIALIST_LABELS[family]}\n{metric_label}")
            continue
        annual = known.groupby("year")["net_result"].agg(["median", "count"])
        axis.plot(annual.index, annual["median"], marker="o", color="#4472C4")
        for year, values in annual.iterrows():
            axis.annotate(
                f"n={int(values['count'])}",
                (year, values["median"]),
                textcoords="offset points",
                xytext=(0, 5),
                ha="center",
                fontsize=7,
            )
        axis.axhline(0, color="black", linewidth=0.7)
        axis.set_yscale("symlog", linthresh=1_000)
        axis.yaxis.set_major_formatter(MONEY_FORMATTER)
        axis.set_title(f"{SPECIALIST_LABELS[family]}\n{metric_label}")
        axis.set_xlabel("Anul")
        axis.set_ylabel("Mediană (RON)")
        axis.set_xticks(annual.index)
        axis.tick_params(axis="x", rotation=45)
        for year, values in annual.iterrows():
            summary_rows.append(
                {
                    "familie": SPECIALIST_LABELS[family],
                    "an": int(year),
                    "cui_cu_rezultat_cunoscut": int(values["count"]),
                    "rezultat_median_ron": float(values["median"]),
                    "definitie_indicator": metric_label,
                }
            )
    for axis in axes.flat[len(results) :]:
        axis.remove()
    figure.suptitle("Rezultatul median anual în familii financiare specializate")
    save_figure(figure, output_dir / "specialist_family_median_results.png", sources)
    if summary_rows:
        output_path = output_dir / "specialist_family_median_results.csv"
        pd.DataFrame(summary_rows).to_csv(output_path, index=False)
        print(f"Fișier salvat: {output_path}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "encoding", "").lower() != "utf-8":
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description=(
            "Generează grafice pentru WEB_UU, WEB_ONG și familii financiare "
            "specializate din PostgreSQL."
        )
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("plots") / "additional",
        help="Directorul de ieșire (implicit: plots/additional).",
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plt.style.use(PLOT_STYLE)

    with connect() as connection:
        web_uu, web_uu_sources = load_web_uu(connection)
        web_ong, web_ong_sources = load_web_ong(connection)
        (
            specialist_results,
            specialist_metrics,
            specialist_tables,
            specialist_metric_tables,
        ) = load_specialist_families(connection)
        specialist_coverage_sources = source_captions_for_tables(
            connection, specialist_tables
        )
        specialist_result_sources = source_captions_for_tables(
            connection, specialist_metric_tables
        )

    plot_web_uu(web_uu, args.output_dir, web_uu_sources)
    plot_web_ong_totals(web_ong, args.output_dir, web_ong_sources)
    plot_web_ong_activities(web_ong, args.output_dir, web_ong_sources)
    plot_web_ong_outcomes(web_ong, args.output_dir, web_ong_sources)
    plot_specialist_coverage(
        specialist_results, args.output_dir, specialist_coverage_sources
    )
    plot_specialist_results(
        specialist_metrics, args.output_dir, specialist_result_sources
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
