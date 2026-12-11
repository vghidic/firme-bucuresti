"""Generează grafice de sinteză din tabelele de bilanț PostgreSQL."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import textwrap
from pathlib import Path
from typing import Iterable

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
import psycopg
from matplotlib.ticker import FuncFormatter
from psycopg import sql


BALANCE_SHEET_TABLE_PREFIX = "web_bl_bs_sl"
FINANCIAL_COLUMNS = {
    "caen": ("caen",),
    "revenue": ("cifra_de_afaceri_neta",),
    "profit": ("profit_net", "profitul_net"),
    "loss": ("pierdere_neta",),
}
DATA_COLUMNS = ["cui", "year", "caen", "revenue", "profit", "loss"]
PLOT_STYLE = "seaborn-v0_8-whitegrid"


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ.get("POSTGRES_DB", "firme"),
        user=os.environ.get("POSTGRES_USER", "firme"),
        password=os.environ.get("POSTGRES_PASSWORD", "change-me"),
    )


def _column_expression(
    columns: set[str], candidates: tuple[str, ...], alias: str
) -> sql.Composable:
    column = next((name for name in candidates if name in columns), None)
    if column is None:
        return sql.SQL("NULL::text AS {}").format(sql.Identifier(alias))
    return sql.SQL("{} AS {}").format(sql.Identifier(column), sql.Identifier(alias))


def load_balance_sheet_data(
    connection: psycopg.Connection,
) -> tuple[pd.DataFrame, dict[int, list[str]]]:
    """Încarcă doar familia WEB_BL_BS_SL, nu toate formularele financiare."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_name, columns_json FROM dataset_tables "
            "WHERE table_name LIKE %s ORDER BY table_name",
            (f"{BALANCE_SHEET_TABLE_PREFIX}%",),
        )
        registered_tables = cursor.fetchall()

    queries: list[sql.Composable] = []
    selected_tables: list[str] = []
    for table_name, table_columns in registered_tables:
        columns = set(table_columns)
        if not {"cui", "year"}.issubset(columns):
            continue

        expressions = [
            sql.SQL("{} AS {}").format(sql.Identifier("cui"), sql.Identifier("cui")),
            sql.SQL("{} AS {}").format(sql.Identifier("year"), sql.Identifier("year")),
        ]
        expressions.extend(
            _column_expression(columns, FINANCIAL_COLUMNS[name], name)
            for name in FINANCIAL_COLUMNS
        )
        queries.append(
            sql.SQL("SELECT {} FROM {}").format(
                sql.SQL(", ").join(expressions), sql.Identifier(table_name)
            )
        )
        selected_tables.append(table_name)

    if not queries:
        raise RuntimeError(
            "Nu au fost găsite în dataset_tables tabele web_bl_bs_sl înregistrate "
            "cu coloanele cui și year."
        )

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT year, source_path FROM dataset_imports "
            "WHERE table_name = ANY(%s) AND rows_inserted > 0 AND year IS NOT NULL "
            "ORDER BY year, source_path",
            (selected_tables,),
        )
        import_sources = cursor.fetchall()

    source_files_by_year: dict[int, list[str]] = {}
    for year, source_path in import_sources:
        filename = str(source_path).replace("\\", "/").rsplit("/", 1)[-1]
        filenames = source_files_by_year.setdefault(int(year), [])
        if filename not in filenames:
            filenames.append(filename)
    if not source_files_by_year:
        raise RuntimeError(
            "Nu au fost găsite nume de fișiere-sursă în dataset_imports "
            "pentru tabelele selectate."
        )

    print(f"Tabele de bilanț utilizate: {', '.join(selected_tables)}")
    statement = sql.SQL(" UNION ALL ").join(queries)
    frames: list[pd.DataFrame] = []
    with connection.cursor(name="plot_balance_sheet_rows") as cursor:
        cursor.execute(statement)
        while rows := cursor.fetchmany(50_000):
            frames.append(pd.DataFrame.from_records(rows, columns=DATA_COLUMNS))

    if not frames:
        raise RuntimeError("Tabelele de bilanț înregistrate nu conțin rânduri.")
    data = normalize_data(pd.concat(frames, ignore_index=True))
    return data, source_files_by_year


def normalize_data(data: pd.DataFrame) -> pd.DataFrame:
    normalized = data.copy()
    normalized["cui"] = normalized["cui"].astype("string").str.strip()
    normalized["year"] = pd.to_numeric(normalized["year"], errors="coerce")

    invalid_keys = (
        normalized["cui"].isna()
        | normalized["cui"].eq("")
        | normalized["year"].isna()
    )
    if invalid_keys.any():
        logging.warning(
            "Se ignoră %d rânduri fără CUI sau cu an invalid.",
            int(invalid_keys.sum()),
        )
        normalized = normalized.loc[~invalid_keys].copy()
    normalized["year"] = normalized["year"].astype("int64")

    for column in ("revenue", "profit", "loss"):
        raw_values = normalized[column].astype("string").str.strip()
        raw_values = raw_values.mask(raw_values.eq(""))
        numbers = pd.to_numeric(raw_values, errors="coerce")
        invalid_values = raw_values.notna() & numbers.isna()
        if invalid_values.any():
            logging.warning(
                "Se ignoră %d valori nenumerice în coloana %s.",
                int(invalid_values.sum()),
                column,
            )
        normalized[column] = numbers

    normalized["caen"] = normalized["caen"].astype("string").str.strip()
    normalized["caen"] = normalized["caen"].mask(normalized["caen"].eq(""))

    duplicate_keys = normalized.duplicated(["cui", "year"], keep=False)
    if duplicate_keys.any():
        raise ValueError(
            "Au fost găsite rânduri duplicate pentru aceeași pereche CUI/an "
            f"în tabelele de bilanț ({int(duplicate_keys.sum())} rânduri). "
            "Eliminați duplicatele înainte de generarea graficelor."
        )

    known_profit_loss = normalized["profit"].notna() & normalized["loss"].notna()
    normalized["net_profit"] = (normalized["profit"] - normalized["loss"]).where(
        known_profit_loss
    )
    return normalized


def _source_captions_for_years(
    source_files_by_year: dict[int, list[str]], years: Iterable[int]
) -> list[str]:
    captions = [
        f"{year}: {filename}"
        for year in sorted({int(year) for year in years})
        for filename in source_files_by_year.get(int(year), [])
    ]
    if not captions:
        raise RuntimeError("Nu există fișiere-sursă pentru anii afișați în grafic.")
    return captions


def _save_figure(
    figure: plt.Figure, output_path: Path, source_files: list[str]
) -> None:
    source_text = "Fișiere sursă (an: nume): " + "; ".join(source_files)
    source_lines = textwrap.wrap(source_text, width=125, break_long_words=False)
    bottom_margin = min(0.32, max(0.12, 0.06 + 0.025 * len(source_lines)))
    figure.tight_layout(rect=(0, bottom_margin, 1, 1))
    figure.text(
        0.01,
        0.01,
        "\n".join(source_lines),
        ha="left",
        va="bottom",
        fontsize=7,
    )
    figure.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(figure)
    print(f"Grafic salvat: {output_path}")


def plot_annual_coverage(
    data: pd.DataFrame,
    output_dir: Path,
    source_files_by_year: dict[int, list[str]],
) -> None:
    annual_counts = data.groupby("year")["cui"].nunique().sort_index()
    figure, axis = plt.subplots(figsize=(11, 5))
    years = annual_counts.index.to_numpy()
    axis.bar(years, annual_counts.values, color="#4472C4")
    axis.set(
        title="Firme cu bilanț depus, pe ani",
        xlabel="Anul",
        ylabel="Număr de CUI-uri distincte",
    )
    axis.set_xticks(years)
    axis.tick_params(axis="x", rotation=45)
    axis.yaxis.set_major_formatter(
        FuncFormatter(lambda value, _: f"{value:,.0f}")
    )
    _save_figure(
        figure,
        output_dir / "annual_cui_coverage.png",
        _source_captions_for_years(source_files_by_year, annual_counts.index),
    )


def plot_financial_distributions(
    data: pd.DataFrame,
    output_dir: Path,
    source_files_by_year: dict[int, list[str]],
) -> None:
    figure, axes = plt.subplots(2, 1, figsize=(11, 9), sharex=True)
    series = (
        ("revenue", "Cifră de afaceri netă", "#4472C4"),
        ("net_profit", "Profit net / pierdere netă", "#ED7D31"),
    )
    for axis, (column, title, color) in zip(axes, series):
        summary = data.groupby("year")[column].quantile([0.1, 0.5, 0.9]).unstack()
        summary = summary.dropna(subset=[0.5])
        years = summary.index.to_numpy()
        axis.plot(years, summary[0.5], marker="o", color=color, label="Mediană")
        axis.fill_between(
            years,
            summary[0.1],
            summary[0.9],
            color=color,
            alpha=0.18,
            label="Percentilele 10–90",
        )
        axis.set_ylabel("RON")
        axis.set_title(title)
        axis.set_yscale("symlog", linthresh=1_000)
        axis.yaxis.set_major_formatter(
            FuncFormatter(lambda value, _: f"{value:,.0f}")
        )
        axis.legend()
    axes[-1].set_xlabel("Anul")
    axes[-1].set_xticks(sorted(data["year"].unique()))
    axes[-1].tick_params(axis="x", rotation=45)
    figure.suptitle("Distribuția anuală a indicatorilor financiari (scară symlog)")
    financial_years = data.loc[
        data[["revenue", "net_profit"]].notna().any(axis=1), "year"
    ].unique()
    _save_figure(
        figure,
        output_dir / "annual_financial_distributions.png",
        _source_captions_for_years(source_files_by_year, financial_years),
    )


def plot_profit_loss_share(
    data: pd.DataFrame,
    output_dir: Path,
    source_files_by_year: dict[int, list[str]],
) -> None:
    known = data.dropna(subset=["net_profit"]).copy()
    if known.empty:
        raise RuntimeError(
            "Nu există rânduri cu valori cunoscute atât pentru profitul net, "
            "cât și pentru pierderea netă."
        )

    known["result"] = "Echilibru"
    known.loc[known["net_profit"] > 0, "result"] = "Profit net"
    known.loc[known["net_profit"] < 0, "result"] = "Pierdere netă"
    counts = known.groupby(["year", "result"])["cui"].nunique().unstack(fill_value=0)
    categories = ["Profit net", "Echilibru", "Pierdere netă"]
    counts = counts.reindex(columns=categories, fill_value=0)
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
        title="Rezultatul net pentru bilanțurile cu date cunoscute",
        xlabel="Anul",
        ylabel="Ponderea bilanțurilor CUI-an (%)",
        ylim=(0, 100),
    )
    axis.legend(loc="upper left")
    axis.set_xticks(shares.index)
    axis.tick_params(axis="x", rotation=45)
    _save_figure(
        figure,
        output_dir / "profit_loss_share_by_year.png",
        _source_captions_for_years(source_files_by_year, known["year"].unique()),
    )


def plot_caen_ranking(
    data: pd.DataFrame,
    output_dir: Path,
    source_files_by_year: dict[int, list[str]],
) -> None:
    categorized = data.dropna(subset=["caen"]).copy()
    categorized = categorized.loc[~categorized["caen"].isin(["0", ""])]
    if categorized.empty:
        raise RuntimeError("Nu există rânduri de bilanț cu un cod CAEN utilizabil.")

    company_counts = categorized.groupby("caen")["cui"].nunique().nlargest(10).sort_values()
    revenue_medians = (
        categorized.dropna(subset=["revenue"])
        .groupby("caen")["revenue"]
        .median()
        .nlargest(10)
        .sort_values()
    )
    figure, axes = plt.subplots(1, 2, figsize=(14, 7))
    company_positions = range(len(company_counts))
    axes[0].barh(company_positions, company_counts.values, color="#4472C4")
    axes[0].set_yticks(company_positions, labels=company_counts.index)
    axes[0].set(
        title="Top coduri CAEN după numărul de CUI-uri",
        xlabel="Număr de CUI-uri distincte",
        ylabel="Cod CAEN",
    )
    revenue_positions = range(len(revenue_medians))
    axes[1].barh(revenue_positions, revenue_medians.values, color="#ED7D31")
    axes[1].set_yticks(revenue_positions, labels=revenue_medians.index)
    axes[1].set(
        title="Top coduri CAEN după cifra de afaceri mediană",
        xlabel="Cifră de afaceri netă mediană (RON)",
        ylabel="Cod CAEN",
    )
    axes[1].xaxis.set_major_formatter(
        FuncFormatter(lambda value, _: f"{value:,.0f}")
    )
    _save_figure(
        figure,
        output_dir / "caen_ranking.png",
        _source_captions_for_years(source_files_by_year, categorized["year"].unique()),
    )


def plot_cui_year_coverage(
    data: pd.DataFrame,
    output_dir: Path,
    source_files_by_year: dict[int, list[str]],
) -> None:
    years_per_cui = data.groupby("cui")["year"].nunique()
    distribution = years_per_cui.value_counts().sort_index()

    figure, axis = plt.subplots(figsize=(11, 5))
    axis.bar(distribution.index, distribution.values, color="#70AD47")
    axis.set(
        title="Numărul de ani cu bilanț disponibil pentru fiecare CUI",
        xlabel="Ani cu bilanț",
        ylabel="Număr de CUI-uri",
    )
    axis.yaxis.set_major_formatter(
        FuncFormatter(lambda value, _: f"{value:,.0f}")
    )
    _save_figure(
        figure,
        output_dir / "cui_year_coverage.png",
        _source_captions_for_years(source_files_by_year, data["year"].unique()),
    )

    year_listing = (
        data.groupby("cui")["year"]
        .agg(lambda values: ";".join(str(year) for year in sorted(values)))
        .rename("ani_disponibili")
        .to_frame()
    )
    year_listing["numar_ani"] = years_per_cui
    output_path = output_dir / "cui_year_coverage.csv"
    year_listing.to_csv(output_path, index_label="cui")
    print(f"Fișier salvat: {output_path}")


def plot_company_history(
    data: pd.DataFrame,
    cui: str,
    output_dir: Path,
    source_files_by_year: dict[int, list[str]],
) -> None:
    company = data.loc[data["cui"] == cui].sort_values("year")
    if company.empty:
        raise ValueError(f"Nu a fost găsit un istoric de bilanț pentru CUI-ul {cui}.")

    figure, axes = plt.subplots(2, 1, figsize=(10, 8), sharex=True)
    axes[0].plot(company["year"], company["revenue"], marker="o", color="#4472C4")
    axes[0].set(
        title=f"Evoluția financiară a CUI {cui}",
        ylabel="Cifră de afaceri netă (RON)",
    )
    axes[1].plot(
        company["year"],
        company["net_profit"],
        marker="o",
        color="#ED7D31",
    )
    axes[1].axhline(0, color="black", linewidth=0.8)
    axes[1].set(xlabel="Anul", ylabel="Profit net / pierdere netă (RON)")
    for axis in axes:
        axis.set_yscale("symlog", linthresh=1_000)
        axis.yaxis.set_major_formatter(
            FuncFormatter(lambda value, _: f"{value:,.0f}")
        )
    axes[-1].set_xticks(company["year"])
    _save_figure(
        figure,
        output_dir / f"cui_{cui}_financial_history.png",
        _source_captions_for_years(source_files_by_year, company["year"]),
    )
    print(f"CUI-ul {cui} are date pentru anii: {', '.join(map(str, company['year']))}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "encoding", "").lower() != "utf-8":
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Generează grafice pentru datele de bilanț din PostgreSQL."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("plots") / "web_bl_bs",
        help=(
            "Directorul pentru grafice și lista CUI/an "
            "(implicit: plots/web_bl_bs)."
        ),
    )
    parser.add_argument(
        "--cui",
        help="Generează și graficul evoluției financiare pentru un CUI.",
    )
    args = parser.parse_args()

    if args.cui is not None:
        args.cui = args.cui.strip()
        if not re.fullmatch(r"\d+", args.cui):
            parser.error("--cui trebuie să fie un CUI numeric.")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    plt.style.use(PLOT_STYLE)

    with connect() as connection:
        data, source_files_by_year = load_balance_sheet_data(connection)

    print(
        f"Au fost încărcate {len(data):,} înregistrări CUI/an pentru "
        f"{data['cui'].nunique():,} CUI-uri, din anii "
        f"{data['year'].min()}–{data['year'].max()}."
    )
    plot_annual_coverage(data, args.output_dir, source_files_by_year)
    plot_financial_distributions(data, args.output_dir, source_files_by_year)
    plot_profit_loss_share(data, args.output_dir, source_files_by_year)
    plot_caen_ranking(data, args.output_dir, source_files_by_year)
    plot_cui_year_coverage(data, args.output_dir, source_files_by_year)
    if args.cui is not None:
        plot_company_history(data, args.cui, args.output_dir, source_files_by_year)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
