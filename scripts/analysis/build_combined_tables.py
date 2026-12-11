"""Build reproducible CUI timelines and nearby-year family comparisons."""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Iterable

import psycopg
from psycopg import sql

from ..plots.plot_family_support import RegisteredTable, connect, discover_tables
from .family_support import logical_family


ANALYSIS_SCHEMA = "analysis"
DEFAULT_MAX_YEAR_GAP = 2
YEAR_PATTERN = r"^[0-9]{4}$"
NUMBER_PATTERN = r"^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?$"

RAW_METRIC_COLUMNS = (
    "revenue",
    "profit",
    "loss",
    "direct_result",
    "income_total",
    "expense_total",
    "surplus",
    "deficit",
    "income_nonprofit",
    "expense_nonprofit",
    "income_special",
    "expense_special",
    "income_economic",
    "expense_economic",
)
DERIVED_METRIC_COLUMNS = ("profit_minus_loss", "surplus_minus_deficit")
TIMELINE_METRIC_COLUMNS = RAW_METRIC_COLUMNS + DERIVED_METRIC_COLUMNS
CORRELATION_METRICS = ("revenue", "profit_minus_loss")

FIELD_CANDIDATES = {
    "revenue": ("cifra_de_afaceri_neta",),
    "profit": ("profit_net", "profitul_net"),
    "loss": ("pierdere_neta", "pierdere_net"),
}
DIRECT_RESULT_CANDIDATES = (
    "profit_sau_pierdere_din_operatiuni_continue_dupa_impozitare",
    "profit_sau_pierdere_aferent_exerci_iului",
    "profit_sau_pierdere_aferent_exercitiului",
    "profit_sau_pierdere_aferent_a_exercitiului",
)
ONG_FIELD_PREFIXES = {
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
    "expense_economic": (
        "cheltuieli_privind_activitatile_economice_la_31_12",
    ),
}
OWNED_TABLES = (
    "family_metric_correlations",
    "family_pair_summary",
    "family_near_year_pairs",
    "cui_family_presence",
    "family_timeline",
    "build_metadata",
)


def _first_column(
    columns: frozenset[str], candidates: Iterable[str]
) -> str | None:
    return next((name for name in candidates if name in columns), None)


def _prefixed_column(
    columns: frozenset[str], prefix: str, table_name: str
) -> str | None:
    matches = sorted(column for column in columns if column.startswith(prefix))
    exact_matches = [
        column
        for column in matches
        if column == prefix
        or (
            column.startswith(prefix + "_")
            and column[len(prefix) + 1 :].isdigit()
            and len(column[len(prefix) + 1 :]) == 4
        )
    ]
    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise RuntimeError(
            f"Coloane ambigue pentru {prefix} în {table_name}: "
            f"{', '.join(matches)}"
        )
    return None


def _metric_columns(table: RegisteredTable) -> dict[str, str]:
    selected = {
        metric: column
        for metric, candidates in FIELD_CANDIDATES.items()
        if (column := _first_column(table.columns, candidates)) is not None
    }

    if not {"profit", "loss"}.issubset(selected):
        family = logical_family(table.name)
        if family == "web_inst_de_credit":
            direct_candidates = DIRECT_RESULT_CANDIDATES[:1]
        else:
            direct_candidates = DIRECT_RESULT_CANDIDATES[1:]
        direct_matches = [
            column for column in direct_candidates if column in table.columns
        ]
        if len(direct_matches) > 1:
            logging.warning(
                f"Rezultat direct ambiguu în {table.name}: "
                f"{', '.join(direct_matches)}; câmpul nu va fi normalizat."
            )
        elif direct_matches:
            selected["direct_result"] = direct_matches[0]

    for metric, prefixes in ONG_FIELD_PREFIXES.items():
        column = next(
            (
                match
                for prefix in prefixes
                if (match := _prefixed_column(table.columns, prefix, table.name))
                is not None
            ),
            None,
        )
        if column:
            selected[metric] = column
    return selected


def _table_column(name: str) -> sql.Composable:
    return sql.SQL("t.{}").format(sql.Identifier(name))


def _raw_value_expression(column: str) -> sql.Composable:
    return sql.SQL("NULLIF(btrim({}::text), '')").format(_table_column(column))


def _numeric_expression(column: str | None) -> sql.Composable:
    if column is None:
        return sql.SQL("NULL::numeric")
    raw_value = _raw_value_expression(column)
    return sql.SQL(
        "CASE WHEN {} ~ {} THEN {}::numeric ELSE NULL::numeric END"
    ).format(raw_value, sql.Literal(NUMBER_PATTERN), raw_value)


def _json_object(fields: dict[str, sql.Composable]) -> sql.Composable:
    if not fields:
        return sql.SQL("'{}'::jsonb")
    arguments: list[sql.Composable] = []
    for key, value in fields.items():
        arguments.extend((sql.Literal(key), value))
    return sql.SQL("jsonb_strip_nulls(jsonb_build_object({}))").format(
        sql.SQL(", ").join(arguments)
    )


def _year_expression() -> sql.Composable:
    year_text = sql.SQL("btrim({}::text)").format(_table_column("year"))
    return sql.SQL("CASE WHEN {} ~ {} THEN {}::integer END").format(
        year_text, sql.Literal(YEAR_PATTERN), year_text
    )


def _table_select(table: RegisteredTable) -> sql.Composable | None:
    if not {"cui", "year"}.issubset(table.columns):
        logging.warning(
            "Tabelul %s nu conține ambele coloane cui/year și va fi ignorat.",
            table.name,
        )
        return None

    year_expression = _year_expression()
    cui_expression = sql.SQL("NULLIF(btrim({}::text), '')").format(
        _table_column("cui")
    )
    selected = _metric_columns(table)
    numeric_fields = [
        sql.SQL("{} AS {}").format(
            _numeric_expression(selected.get(metric)),
            sql.Identifier(metric),
        )
        for metric in RAW_METRIC_COLUMNS
    ]
    raw_fields = {
        metric: _raw_value_expression(column)
        for metric, column in selected.items()
    }
    source_fields = {
        metric: sql.Literal(column) for metric, column in selected.items()
    }
    source_files = sql.SQL("COALESCE(imports.source_files, ARRAY[]::text[])")
    return sql.SQL(
        "SELECT {}::text AS family, {} AS cui, {} AS year, "
        "{}::text AS source_table, {} AS source_files, {}, {}, {} "
        "FROM {} AS t "
        "LEFT JOIN source_files AS imports "
        "ON imports.table_name = {} AND imports.year = {} "
        "WHERE {} IS NOT NULL AND {} IS NOT NULL"
    ).format(
        sql.Literal(logical_family(table.name)),
        cui_expression,
        year_expression,
        sql.Literal(table.name),
        source_files,
        sql.SQL(", ").join(numeric_fields),
        sql.SQL("{} AS raw_values").format(_json_object(raw_fields)),
        sql.SQL("{} AS source_columns").format(_json_object(source_fields)),
        sql.Identifier(table.name),
        sql.Literal(table.name),
        year_expression,
        cui_expression,
        year_expression,
    )


def _create_staging_table(
    connection: psycopg.Connection, tables: list[RegisteredTable]
) -> list[str]:
    selected_tables: list[str] = []
    selects: list[sql.Composable] = []
    for table in tables:
        query = _table_select(table)
        if query is not None:
            selected_tables.append(table.name)
            selects.append(query)
    if not selects:
        raise RuntimeError("Nu există tabele active cu coloanele CUI și an.")

    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TEMP TABLE combined_timeline_stage ON COMMIT DROP AS "
            "WITH source_files AS ("
            " SELECT table_name, year, "
            "array_agg(DISTINCT regexp_replace("
            "replace(source_path, chr(92), '/'), '^.*/', '') "
            "ORDER BY regexp_replace(replace(source_path, chr(92), '/'), "
            "'^.*/', '')) AS source_files "
            "FROM dataset_imports WHERE rows_inserted > 0 "
            "GROUP BY table_name, year"
            ") "
            + sql.SQL(" UNION ALL ").join(selects).as_string(connection)
        )
        cursor.execute(
            "SELECT family, cui, year, count(*) FROM combined_timeline_stage "
            "GROUP BY family, cui, year HAVING count(*) > 1 "
            "ORDER BY family, cui, year LIMIT 10"
        )
        duplicates = cursor.fetchall()
        if duplicates:
            raise ValueError(
                "Familiile conțin mai multe rânduri pentru aceeași cheie "
                f"(familie, CUI, an); exemple: {duplicates}. "
                "Nu se pot construi perechi fără agregare ambiguă."
            )
    return selected_tables


def _drop_owned_tables(connection: psycopg.Connection) -> None:
    with connection.cursor() as cursor:
        for table_name in OWNED_TABLES:
            cursor.execute(
                sql.SQL("DROP TABLE IF EXISTS {}").format(
                    sql.Identifier(ANALYSIS_SCHEMA, table_name)
                )
            )


def _create_timeline(connection: psycopg.Connection) -> None:
    timeline = sql.Identifier(ANALYSIS_SCHEMA, "family_timeline")
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "CREATE TABLE {} AS SELECT "
                "family, cui, year, source_table, source_files, "
                "revenue, profit, loss, "
                "CASE WHEN profit IS NOT NULL AND loss IS NOT NULL "
                "THEN profit - loss END AS profit_minus_loss, "
                "direct_result, income_total, expense_total, surplus, deficit, "
                "CASE WHEN (surplus IS NOT NULL OR deficit IS NOT NULL) "
                "AND NOT (raw_values ? 'surplus' AND surplus IS NULL) "
                "AND NOT (raw_values ? 'deficit' AND deficit IS NULL) "
                "THEN COALESCE(surplus, 0) - COALESCE(deficit, 0) END "
                "AS surplus_minus_deficit, "
                "income_nonprofit, expense_nonprofit, income_special, "
                "expense_special, income_economic, expense_economic, "
                "raw_values, source_columns "
                "FROM combined_timeline_stage"
            ).format(timeline)
        )
        cursor.execute(
            sql.SQL(
                "ALTER TABLE {} ADD CONSTRAINT family_timeline_pkey "
                "PRIMARY KEY (cui, family, year)"
            ).format(timeline)
        )
        cursor.execute(
            sql.SQL(
                "CREATE INDEX family_timeline_family_year_idx "
                "ON {} (family, year)"
            ).format(timeline)
        )
        cursor.execute(
            sql.SQL(
                "CREATE INDEX family_timeline_cui_year_idx ON {} (cui, year)"
            ).format(timeline)
        )


def _create_presence_table(connection: psycopg.Connection) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "CREATE TABLE {} AS SELECT timeline.cui, timeline.family, "
                "min(timeline.year) AS first_year, "
                "max(timeline.year) AS last_year, "
                "count(DISTINCT timeline.year)::integer AS reporting_year_count, "
                "array_agg(DISTINCT timeline.year ORDER BY timeline.year) "
                "AS reporting_years, "
                "array_agg(DISTINCT timeline.source_table ORDER BY timeline.source_table) "
                "AS source_tables, "
                "COALESCE(array_agg(DISTINCT files.filename "
                "ORDER BY files.filename) "
                "FILTER (WHERE files.filename IS NOT NULL), ARRAY[]::text[]) "
                "AS source_files "
                "FROM {} AS timeline "
                "LEFT JOIN LATERAL unnest(timeline.source_files) "
                "AS files(filename) ON TRUE "
                "GROUP BY timeline.cui, timeline.family"
            ).format(
                sql.Identifier(ANALYSIS_SCHEMA, "cui_family_presence"),
                sql.Identifier(ANALYSIS_SCHEMA, "family_timeline"),
            )
        )
        cursor.execute(
            sql.SQL(
                "ALTER TABLE {} ADD CONSTRAINT cui_family_presence_pkey "
                "PRIMARY KEY (cui, family)"
            ).format(sql.Identifier(ANALYSIS_SCHEMA, "cui_family_presence"))
        )


def _create_pair_table(
    connection: psycopg.Connection, max_year_gap: int
) -> None:
    timeline = sql.Identifier(ANALYSIS_SCHEMA, "family_timeline")
    pair_table = sql.Identifier(ANALYSIS_SCHEMA, "family_near_year_pairs")
    selects: list[sql.Composable] = [
        sql.SQL("a.cui"),
        sql.SQL("a.family AS family_a"),
        sql.SQL("a.year AS year_a"),
        sql.SQL("b.family AS family_b"),
        sql.SQL("b.year AS year_b"),
        sql.SQL("abs(a.year - b.year)::integer AS year_gap"),
        sql.SQL("(b.year - a.year)::integer AS year_offset_b_minus_a"),
        sql.SQL("a.source_table AS source_table_a"),
        sql.SQL("b.source_table AS source_table_b"),
        sql.SQL("a.source_files AS source_files_a"),
        sql.SQL("b.source_files AS source_files_b"),
    ]
    for metric in TIMELINE_METRIC_COLUMNS:
        selects.append(sql.SQL("a.{} AS {}").format(
            sql.Identifier(metric), sql.Identifier(f"{metric}_a")
        ))
        selects.append(sql.SQL("b.{} AS {}").format(
            sql.Identifier(metric), sql.Identifier(f"{metric}_b")
        ))
    selects.extend(
        (
            sql.SQL("a.raw_values AS raw_values_a"),
            sql.SQL("b.raw_values AS raw_values_b"),
            sql.SQL("a.source_columns AS source_columns_a"),
            sql.SQL("b.source_columns AS source_columns_b"),
        )
    )
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "CREATE TABLE {} AS SELECT {} FROM {} AS a "
                "JOIN {} AS b ON a.cui = b.cui AND a.family < b.family "
                "AND abs(a.year - b.year) <= %s"
            ).format(
                pair_table,
                sql.SQL(", ").join(selects),
                timeline,
                timeline,
            ),
            (max_year_gap,),
        )
        cursor.execute(
            sql.SQL(
                "ALTER TABLE {} ADD CONSTRAINT family_near_year_pairs_pkey "
                "PRIMARY KEY (cui, family_a, year_a, family_b, year_b)"
            ).format(pair_table)
        )
        cursor.execute(
            sql.SQL(
                "CREATE INDEX family_near_year_pairs_family_idx "
                "ON {} (family_a, family_b, year_gap)"
            ).format(pair_table)
        )
        cursor.execute(
            sql.SQL("CREATE INDEX family_near_year_pairs_cui_idx ON {} (cui)").format(
                pair_table
            )
        )


def _create_summaries(connection: psycopg.Connection) -> None:
    pair_table = sql.Identifier(ANALYSIS_SCHEMA, "family_near_year_pairs")
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "CREATE TABLE {} AS SELECT family_a, family_b, year_gap, "
                "count(*)::bigint AS observation_pair_count, "
                "count(DISTINCT cui)::bigint AS distinct_cui_count "
                "FROM {} GROUP BY family_a, family_b, year_gap"
            ).format(
                sql.Identifier(ANALYSIS_SCHEMA, "family_pair_summary"),
                pair_table,
            )
        )
        cursor.execute(
            sql.SQL(
                "ALTER TABLE {} ADD CONSTRAINT family_pair_summary_pkey "
                "PRIMARY KEY (family_a, family_b, year_gap)"
            ).format(sql.Identifier(ANALYSIS_SCHEMA, "family_pair_summary"))
        )
        cursor.execute(
            sql.SQL(
                "CREATE TABLE {} AS "
                "WITH metric_values AS ("
                " SELECT family_a, family_b, cui, 'revenue'::text AS metric, "
                "revenue_a::double precision AS value_a, "
                "revenue_b::double precision AS value_b "
                "FROM {} WHERE revenue_a IS NOT NULL AND revenue_b IS NOT NULL "
                "UNION ALL "
                "SELECT family_a, family_b, cui, "
                "'profit_minus_loss'::text AS metric, "
                "profit_minus_loss_a::double precision AS value_a, "
                "profit_minus_loss_b::double precision AS value_b "
                "FROM {} WHERE profit_minus_loss_a IS NOT NULL "
                "AND profit_minus_loss_b IS NOT NULL"
                "), pair_stats AS ("
                " SELECT family_a, family_b, metric, count(*)::bigint "
                "AS comparable_pair_count, count(DISTINCT cui)::bigint "
                "AS distinct_cui_count, corr(value_a, value_b) "
                "AS pair_weighted_pearson "
                "FROM metric_values GROUP BY family_a, family_b, metric"
                "), cui_means AS ("
                " SELECT family_a, family_b, metric, cui, avg(value_a) AS value_a, "
                "avg(value_b) AS value_b FROM metric_values "
                "GROUP BY family_a, family_b, metric, cui"
                "), cui_stats AS ("
                " SELECT family_a, family_b, metric, "
                "corr(value_a, value_b) AS cui_mean_pearson "
                "FROM cui_means GROUP BY family_a, family_b, metric"
                ") SELECT pair_stats.*, cui_stats.cui_mean_pearson "
                "FROM pair_stats JOIN cui_stats USING (family_a, family_b, metric)"
            ).format(
                sql.Identifier(ANALYSIS_SCHEMA, "family_metric_correlations"),
                pair_table,
                pair_table,
            )
        )
        cursor.execute(
            sql.SQL(
                "ALTER TABLE {} ADD CONSTRAINT family_metric_correlations_pkey "
                "PRIMARY KEY (family_a, family_b, metric)"
            ).format(
                sql.Identifier(ANALYSIS_SCHEMA, "family_metric_correlations")
            )
        )


def _write_metadata(
    connection: psycopg.Connection,
    max_year_gap: int,
    source_tables: list[str],
) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "CREATE TABLE {} AS SELECT "
                "CURRENT_TIMESTAMP AS generated_at, %s::integer AS max_year_gap, "
                "%s::text[] AS source_tables, "
                "(SELECT count(*) FROM {})::bigint AS timeline_rows, "
                "(SELECT count(*) FROM {})::bigint AS pair_rows"
            ).format(
                sql.Identifier(ANALYSIS_SCHEMA, "build_metadata"),
                sql.Identifier(ANALYSIS_SCHEMA, "family_timeline"),
                sql.Identifier(ANALYSIS_SCHEMA, "family_near_year_pairs"),
            ),
            (max_year_gap, source_tables),
        )


def _report_parse_issues(connection: psycopg.Connection) -> None:
    timeline = sql.Identifier(ANALYSIS_SCHEMA, "family_timeline")
    with connection.cursor() as cursor:
        for metric in RAW_METRIC_COLUMNS:
            cursor.execute(
                sql.SQL(
                    "SELECT family, count(*) FROM {} "
                    "WHERE raw_values ? %s AND raw_values->>%s <> '' "
                    "AND {} IS NULL GROUP BY family ORDER BY family"
                ).format(timeline, sql.Identifier(metric)),
                (metric, metric),
            )
            for family, count in cursor.fetchall():
                logging.warning(
                    "%s: %d valori nenumerice în câmpul sursă %s; "
                    "textul original este păstrat în raw_values.",
                    family,
                    count,
                    metric,
                )


def _print_summaries(connection: psycopg.Connection) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                "SELECT family, count(*)::bigint, count(DISTINCT cui)::bigint "
                "FROM {} GROUP BY family ORDER BY family"
            ).format(sql.Identifier(ANALYSIS_SCHEMA, "family_timeline"))
        )
        print("Timeline rows by family (family, observations, distinct CUIs):")
        for row in cursor.fetchall():
            print(row)

        cursor.execute(
            sql.SQL(
                "SELECT family_a, family_b, year_gap, observation_pair_count, "
                "distinct_cui_count FROM {} "
                "ORDER BY observation_pair_count DESC, family_a, family_b, year_gap"
            ).format(sql.Identifier(ANALYSIS_SCHEMA, "family_pair_summary"))
        )
        print(
            "Nearby-year pairs by family and gap "
            "(family_a, family_b, gap, pairs, distinct CUIs):"
        )
        for row in cursor.fetchall():
            print(row)

        cursor.execute(
            sql.SQL(
                "SELECT family_a, family_b, metric, comparable_pair_count, "
                "distinct_cui_count, pair_weighted_pearson, cui_mean_pearson "
                "FROM {} ORDER BY family_a, family_b, metric"
            ).format(
                sql.Identifier(ANALYSIS_SCHEMA, "family_metric_correlations")
            )
        )
        print(
            "Descriptive metric correlations "
            "(family_a, family_b, metric, pairs, CUIs, pair-weighted r, CUI-mean r):"
        )
        for row in cursor.fetchall():
            print(row)


def build_combined_tables(max_year_gap: int) -> None:
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
                    sql.Identifier(ANALYSIS_SCHEMA)
                )
            )
        tables = discover_tables(connection, ("web%",))
        if not tables:
            raise RuntimeError("Nu există tabele web active cu rânduri importate.")
        source_tables = _create_staging_table(connection, tables)
        _drop_owned_tables(connection)
        _create_timeline(connection)
        _create_presence_table(connection)
        _create_pair_table(connection, max_year_gap)
        _create_summaries(connection)
        _write_metadata(connection, max_year_gap, source_tables)
        _report_parse_issues(connection)
        _print_summaries(connection)

    print(
        "Tabelele din schema PostgreSQL analysis au fost regenerate "
        f"(diferență maximă între ani: {max_year_gap})."
    )


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "encoding", "").lower() != "utf-8":
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description=(
            "Generează tabele PostgreSQL cu cronologia CUI/familie și toate "
            "perechile de raportări între familii din intervalul de ani ales."
        )
    )
    parser.add_argument(
        "--max-year-gap",
        type=int,
        default=DEFAULT_MAX_YEAR_GAP,
        help=(
            "Diferența maximă absolută în ani pentru perechile "
            f"(implicit: {DEFAULT_MAX_YEAR_GAP})."
        ),
    )
    args = parser.parse_args()
    if args.max_year_gap < 0:
        parser.error("--max-year-gap trebuie să fie zero sau pozitiv.")
    build_combined_tables(args.max_year_gap)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
