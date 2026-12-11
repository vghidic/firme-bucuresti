"""Summarize CUI membership overlap across PostgreSQL reporting families."""

from __future__ import annotations

import argparse
import itertools
import logging
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
import psycopg
from matplotlib.ticker import FuncFormatter, PercentFormatter
from psycopg import sql

from ..plots.plot_family_support import (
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
COMPARABLE_FAMILIES = ("web_bl_bs_sl", "web_uu")
COMPARISON_FIELDS = {
    "revenue": ("cifra_de_afaceri_neta",),
    "profit": ("profit_net", "profitul_net"),
    "loss": ("pierdere_neta", "pierdere_neta_2", "pierdere_net"),
}


def logical_family(table_name: str) -> str:
    family = re.sub(r"_[0-9a-f]{8}$", "", table_name)
    if family.endswith("_an"):
        family = family[:-3]
    if family == "web_instit_de_credit":
        return "web_inst_de_credit"
    return family


def _family_rows_query(tables: list[RegisteredTable]) -> sql.Composable:
    selects: list[sql.Composable] = []
    for table in tables:
        if "cui" not in table.columns:
            logging.warning(
                "Tabelul %s nu conține CUI și nu poate intra în analiza de suprapunere.",
                table.name,
            )
            continue
        year_expression = (
            sql.SQL(
                "CASE WHEN btrim({}) ~ '^[0-9][0-9][0-9][0-9]$' "
                "THEN btrim({}::text) ELSE NULL END"
            ).format(sql.Identifier("year"), sql.Identifier("year"))
            if "year" in table.columns
            else sql.SQL("NULL::text")
        )
        selects.append(
            sql.SQL(
                "SELECT {}::text AS family, btrim({}::text) AS cui, "
                "{} AS year FROM {} WHERE {} IS NOT NULL "
                "AND btrim({}::text) <> ''"
            ).format(
                sql.Literal(logical_family(table.name)),
                sql.Identifier("cui"),
                year_expression,
                sql.Identifier(table.name),
                sql.Identifier("cui"),
                sql.Identifier("cui"),
            )
        )
    if not selects:
        raise RuntimeError("Nu au fost găsite tabele cu o coloană CUI utilizabilă.")
    return sql.SQL(" UNION ALL ").join(selects)


def create_overlap_tables(
    connection: psycopg.Connection, tables: list[RegisteredTable]
) -> None:
    rows_query = _family_rows_query(tables)
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "CREATE TEMP TABLE family_rows ON COMMIT DROP AS {}"
            ).format(rows_query)
        )
        cursor.execute(
            "CREATE TEMP TABLE family_cui ON COMMIT DROP AS "
            "SELECT DISTINCT family, cui FROM family_rows"
        )
        cursor.execute(
            "CREATE TEMP TABLE family_cui_year ON COMMIT DROP AS "
            "SELECT DISTINCT family, cui, year FROM family_rows WHERE year IS NOT NULL"
        )
        cursor.execute("CREATE INDEX ON family_cui (cui, family)")
        cursor.execute("CREATE INDEX ON family_cui_year (cui, year, family)")


def query_frame(
    connection: psycopg.Connection,
    statement: str,
    parameters: tuple[object, ...] = (),
    columns: tuple[str, ...] = (),
) -> pd.DataFrame:
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)
        return pd.DataFrame.from_records(cursor.fetchall(), columns=columns)


def read_family_counts(connection: psycopg.Connection) -> pd.DataFrame:
    cui_counts = query_frame(
        connection,
        "SELECT family, count(*) FROM family_cui GROUP BY family ORDER BY family",
        columns=("familie", "cui_distincte"),
    )
    key_counts = query_frame(
        connection,
        "SELECT family, count(*) FROM family_cui_year "
        "GROUP BY family ORDER BY family",
        columns=("familie", "chei_cui_an_distincte"),
    )
    counts = cui_counts.merge(key_counts, on="familie", how="left")
    counts["chei_cui_an_distincte"] = (
        counts["chei_cui_an_distincte"].fillna(0).astype("int64")
    )
    return counts


def read_membership_pairs(
    connection: psycopg.Connection, family_counts: pd.DataFrame
) -> pd.DataFrame:
    intersections = query_frame(
        connection,
        "SELECT a.family, b.family, count(*) "
        "FROM family_cui a JOIN family_cui b "
        "ON a.cui = b.cui AND a.family < b.family "
        "GROUP BY a.family, b.family",
        columns=("familie_a", "familie_b", "cui_comune"),
    )
    count_by_family = dict(
        zip(family_counts["familie"], family_counts["cui_distincte"])
    )
    shared = {
        (row.familie_a, row.familie_b): int(row.cui_comune)
        for row in intersections.itertuples(index=False)
    }
    rows: list[dict[str, object]] = []
    for family_a, family_b in itertools.combinations(
        sorted(count_by_family), 2
    ):
        count_a = int(count_by_family[family_a])
        count_b = int(count_by_family[family_b])
        common = shared.get((family_a, family_b), 0)
        union = count_a + count_b - common
        rows.append(
            {
                "familie_a": family_a,
                "familie_b": family_b,
                "cui_in_familia_a": count_a,
                "cui_in_familia_b": count_b,
                "cui_comune": common,
                "cui_in_reuniune": union,
                "jaccard": common / union if union else 0.0,
                "pondere_comuna_din_a": common / count_a if count_a else 0.0,
                "pondere_comuna_din_b": common / count_b if count_b else 0.0,
            }
        )
    pairs = pd.DataFrame(rows)

    exact = query_frame(
        connection,
        "SELECT a.family, b.family, count(*) "
        "FROM family_cui_year a JOIN family_cui_year b "
        "ON a.cui = b.cui AND a.year = b.year AND a.family < b.family "
        "GROUP BY a.family, b.family",
        columns=("familie_a", "familie_b", "cui_an_comune"),
    )
    exact_counts = {
        (row.familie_a, row.familie_b): int(row.cui_an_comune)
        for row in exact.itertuples(index=False)
    }
    pairs["cui_an_comun"] = [
        exact_counts.get((row.familie_a, row.familie_b), 0)
        for row in pairs.itertuples(index=False)
    ]
    return pairs


def read_membership_combinations(connection: psycopg.Connection) -> pd.DataFrame:
    return query_frame(
        connection,
        """
        SELECT families, count(*), cardinality(string_to_array(families, ' + '))
        FROM (
            SELECT cui, string_agg(family, ' + ' ORDER BY family) AS families
            FROM family_cui
            GROUP BY cui
        ) memberships
        GROUP BY families
        ORDER BY count(*) DESC, families
        """,
        columns=("combinatie_familii", "numar_cui", "numar_familii"),
    )


def write_cui_overlap_details(
    connection: psycopg.Connection, output_dir: Path
) -> None:
    membership_rows = query_frame(
        connection,
        """
        SELECT cui, families, family_count
        FROM (
            SELECT cui,
                   string_agg(family, ' + ' ORDER BY family) AS families,
                   count(*) AS family_count
            FROM family_cui
            GROUP BY cui
        ) memberships
        WHERE family_count > 1
        ORDER BY cui
        """,
        columns=("cui", "familii", "numar_familii"),
    )
    membership_path = output_dir / "cui_multi_family_memberships.csv"
    membership_rows.to_csv(membership_path, index=False)
    print(f"Fișier salvat: {membership_path}")

    exact_rows = query_frame(
        connection,
        """
        SELECT cui, year, families, family_count
        FROM (
            SELECT cui, year,
                   string_agg(family, ' + ' ORDER BY family) AS families,
                   count(*) AS family_count
            FROM family_cui_year
            GROUP BY cui, year
        ) memberships
        WHERE family_count > 1
        ORDER BY year, cui
        """,
        columns=("cui", "an", "familii", "numar_familii"),
    )
    exact_path = output_dir / "cui_year_multi_family_overlaps.csv"
    exact_rows.to_csv(exact_path, index=False)
    print(f"Fișier salvat: {exact_path}")


def load_comparable_family(
    connection: psycopg.Connection, pattern: str, label: str
) -> tuple[pd.DataFrame, list[RegisteredTable]]:
    tables = discover_tables(connection, (pattern,))
    if not tables:
        raise RuntimeError(f"Nu există tabele active pentru comparația {label}.")
    data = fetch_registered_rows(connection, tables, COMPARISON_FIELDS)
    data = normalize_cui_year(data, label)
    data = normalize_numeric_columns(
        data, ("revenue", "profit", "loss"), label
    )
    data["net_result"] = (data["profit"] - data["loss"]).where(
        data["profit"].notna() & data["loss"].notna()
    )
    return data, tables


def compare_core_values(
    connection: psycopg.Connection,
    pairwise: pd.DataFrame,
    all_tables: list[RegisteredTable],
    output_dir: Path,
) -> None:
    family_pair = set(COMPARABLE_FAMILIES)
    pair_match = pairwise.loc[
        pairwise.apply(
            lambda row: {row["familie_a"], row["familie_b"]} == family_pair,
            axis=1,
        )
    ]
    shared_keys = int(pair_match["cui_an_comun"].iloc[0]) if not pair_match.empty else 0
    comparison_sources: list[str] = []
    comparison_rows: list[dict[str, object]] = []
    comparison_frames: dict[str, pd.DataFrame] = {}

    if shared_keys:
        balance_data, balance_tables = load_comparable_family(
            connection, "web_bl_bs_sl%", "WEB_BL_BS_SL"
        )
        uu_data, uu_tables = load_comparable_family(
            connection, "web_uu%", "WEB_UU"
        )
        comparison_sources = source_captions_for_tables(
            connection, balance_tables + uu_tables, include_table_name=True
        )
        joined = balance_data.merge(
            uu_data,
            on=["cui", "year"],
            how="inner",
            suffixes=("_web_bl_bs_sl", "_web_uu"),
            validate="one_to_one",
        )
        for metric, label in (
            ("revenue", "Cifră de afaceri netă"),
            ("net_result", "Profit net minus pierdere netă"),
        ):
            left = joined[f"{metric}_web_bl_bs_sl"]
            right = joined[f"{metric}_web_uu"]
            comparable = pd.DataFrame({"left": left, "right": right}).dropna()
            differences = (comparable["left"] - comparable["right"]).abs()
            comparison_rows.append(
                {
                    "familie_a": "web_bl_bs_sl",
                    "familie_b": "web_uu",
                    "indicator": label,
                    "cui_an_comune": len(joined),
                    "perechi_de_valori_comparabile": len(comparable),
                    "valori_exact_egale": int(
                        comparable["left"].eq(comparable["right"]).sum()
                    ),
                    "diferenta_absoluta_mediana_ron": (
                        float(differences.median()) if not differences.empty else None
                    ),
                    "diferenta_absoluta_medie_ron": (
                        float(differences.mean()) if not differences.empty else None
                    ),
                }
            )
            comparison_frames[metric] = comparable
    else:
        selected_tables = [
            table
            for table in all_tables
            if logical_family(table.name) in family_pair
        ]
        if not selected_tables:
            selected_tables = [
                table
                for table in discover_tables(
                    connection, ("web_bl_bs_sl%", "web_uu%")
                )
            ]
        comparison_sources = source_captions_for_tables(
            connection, selected_tables, include_table_name=True
        )
        for metric, label in (
            ("revenue", "Cifră de afaceri netă"),
            ("net_result", "Profit net minus pierdere netă"),
        ):
            comparison_rows.append(
                {
                    "familie_a": "web_bl_bs_sl",
                    "familie_b": "web_uu",
                    "indicator": label,
                    "cui_an_comune": 0,
                    "perechi_de_valori_comparabile": 0,
                    "valori_exact_egale": 0,
                    "diferenta_absoluta_mediana_ron": None,
                    "diferenta_absoluta_medie_ron": None,
                }
            )
            comparison_frames[metric] = pd.DataFrame(columns=["left", "right"])

    comparison = pd.DataFrame(comparison_rows)
    csv_path = output_dir / "web_bl_bs_sl_vs_web_uu_value_comparisons.csv"
    comparison.to_csv(csv_path, index=False)
    print(f"Fișier salvat: {csv_path}")

    figure, axes = plt.subplots(1, 2, figsize=(12, 5))
    for axis, metric, label in zip(
        axes,
        ("revenue", "net_result"),
        ("Cifră de afaceri netă", "Profit net minus pierdere netă"),
    ):
        values = comparison_frames[metric]
        if values.empty:
            axis.text(
                0.5,
                0.5,
                "Nu există valori pentru CUI/an comun",
                ha="center",
                va="center",
                transform=axis.transAxes,
            )
        else:
            axis.scatter(values["left"], values["right"], alpha=0.35, s=12)
            axis.set_xscale("symlog", linthresh=1_000)
            axis.set_yscale("symlog", linthresh=1_000)
            axis.xaxis.set_major_formatter(
                FuncFormatter(lambda value, _: f"{value:,.0f}")
            )
            axis.yaxis.set_major_formatter(
                FuncFormatter(lambda value, _: f"{value:,.0f}")
            )
        axis.set_title(label)
        axis.set_xlabel("WEB_BL_BS_SL (RON)")
        axis.set_ylabel("WEB_UU (RON)")
    figure.suptitle("Valori financiare pentru CUI/an comun în familii comparabile")
    save_figure(
        figure,
        output_dir / "web_bl_bs_sl_vs_web_uu_value_comparisons.png",
        comparison_sources,
    )


def plot_pairwise_jaccard(
    pairs: pd.DataFrame, output_dir: Path, sources: list[str]
) -> None:
    families = sorted(set(pairs["familie_a"]) | set(pairs["familie_b"]))
    matrix = pd.DataFrame(0.0, index=families, columns=families)
    for row in pairs.itertuples(index=False):
        matrix.loc[row.familie_a, row.familie_b] = row.jaccard
        matrix.loc[row.familie_b, row.familie_a] = row.jaccard
    for family in families:
        matrix.loc[family, family] = 1.0
    figure, axis = plt.subplots(
        figsize=(max(9, 0.65 * len(families)), max(8, 0.62 * len(families)))
    )
    image = axis.imshow(matrix.to_numpy(), cmap="YlGnBu", vmin=0, vmax=1)
    axis.set_xticks(range(len(families)), labels=families, rotation=90)
    axis.set_yticks(range(len(families)), labels=families)
    axis.set_title("Suprapunerea CUI-urilor între familii (indice Jaccard)")
    figure.colorbar(image, ax=axis, format=PercentFormatter(1.0), label="Jaccard")
    save_figure(figure, output_dir / "family_cui_overlap_jaccard.png", sources)


def plot_membership_combinations(
    combinations: pd.DataFrame, output_dir: Path, sources: list[str]
) -> None:
    multi_family = combinations.loc[combinations["numar_familii"] > 1]
    top = multi_family.head(15).sort_values("numar_cui")
    figure, axis = plt.subplots(figsize=(13, max(6, 0.38 * len(top) + 2)))
    if top.empty:
        axis.text(
            0.5,
            0.5,
            "Nu există CUI-uri comune între familiile de raportare.",
            ha="center",
            va="center",
            transform=axis.transAxes,
        )
        axis.set_axis_off()
    else:
        bars = axis.barh(
            top["combinatie_familii"],
            top["numar_cui"],
            color="#4472C4",
        )
        axis.set_xscale("log")
        axis.set(
            title="Combinațiile multi-familie cele mai frecvente pentru un CUI",
            xlabel="Număr de CUI-uri (scară logaritmică)",
            ylabel="Combinația familiilor de raportare",
        )
        axis.xaxis.set_major_formatter(
            FuncFormatter(lambda value, _: f"{value:,.0f}")
        )
        axis.bar_label(
            bars,
            labels=[f"{int(value):,}" for value in top["numar_cui"]],
            padding=3,
            fontsize=7,
        )
    save_figure(figure, output_dir / "cui_family_membership_combinations.png", sources)


def plot_exact_key_overlaps(
    pairs: pd.DataFrame, output_dir: Path, sources: list[str]
) -> None:
    positive = pairs.loc[pairs["cui_an_comun"] > 0].nlargest(15, "cui_an_comun")
    figure, axis = plt.subplots(figsize=(13, max(5, 0.4 * max(1, len(positive)) + 2)))
    if positive.empty:
        axis.text(
            0.5,
            0.5,
            "Nu au fost găsite perechi CUI/an comune între familiile de raportare.",
            ha="center",
            va="center",
            transform=axis.transAxes,
        )
        axis.set_axis_off()
    else:
        labels = positive["familie_a"] + " ↔ " + positive["familie_b"]
        axis.barh(labels, positive["cui_an_comun"], color="#ED7D31")
        axis.invert_yaxis()
        axis.set(
            title="Cele mai mari suprapuneri exacte de CUI și an",
            xlabel="Număr de perechi CUI/an comune",
            ylabel="Pereche de familii",
        )
        axis.xaxis.set_major_formatter(
            FuncFormatter(lambda value, _: f"{value:,.0f}")
        )
    save_figure(figure, output_dir / "family_cui_year_overlap_counts.png", sources)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "encoding", "").lower() != "utf-8":
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description=(
            "Analizează suprapunerile CUI și CUI/an între familiile de raportare "
            "din PostgreSQL."
        )
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("plots") / "overlap",
        help="Directorul de ieșire (implicit: plots/overlap).",
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plt.style.use(PLOT_STYLE)

    with connect() as connection:
        tables = discover_tables(connection, ("web%",))
        if not tables:
            raise RuntimeError("Nu există familii web active cu rânduri importate.")
        create_overlap_tables(connection, tables)
        family_counts = read_family_counts(connection)
        pairs = read_membership_pairs(connection, family_counts)
        combinations = read_membership_combinations(connection)
        sources = source_captions_for_tables(
            connection, tables
        )

        family_counts.to_csv(args.output_dir / "family_cui_counts.csv", index=False)
        pairs.to_csv(args.output_dir / "family_pairwise_overlaps.csv", index=False)
        combinations.to_csv(
            args.output_dir / "cui_family_membership_combinations.csv", index=False
        )
        write_cui_overlap_details(connection, args.output_dir)
        compare_core_values(connection, pairs, tables, args.output_dir)

    print(f"Fișier salvat: {args.output_dir / 'family_cui_counts.csv'}")
    print(f"Fișier salvat: {args.output_dir / 'family_pairwise_overlaps.csv'}")
    print(
        "Familii analizate: "
        + ", ".join(family_counts["familie"].astype(str).tolist())
    )
    plot_pairwise_jaccard(pairs, args.output_dir, sources)
    plot_membership_combinations(combinations, args.output_dir, sources)
    plot_exact_key_overlaps(pairs, args.output_dir, sources)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
