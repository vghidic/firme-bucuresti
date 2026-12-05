"""Helpers shared by the additional PostgreSQL plotting scripts."""

from __future__ import annotations

import json
import logging
import os
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import matplotlib.pyplot as plt
import pandas as pd
import psycopg
from psycopg import sql


@dataclass(frozen=True)
class RegisteredTable:
    name: str
    columns: frozenset[str]


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ.get("POSTGRES_DB", "firme"),
        user=os.environ.get("POSTGRES_USER", "firme"),
        password=os.environ.get("POSTGRES_PASSWORD", "change-me"),
    )


def discover_tables(
    connection: psycopg.Connection,
    patterns: tuple[str, ...],
    *,
    require_imported_rows: bool = True,
) -> list[RegisteredTable]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT t.table_name, t.columns_json, p.table_name IS NOT NULL "
            "FROM dataset_tables t "
            "LEFT JOIN information_schema.tables p "
            "ON p.table_schema = 'public' AND p.table_name = t.table_name "
            "WHERE t.table_name LIKE ANY(%s) ORDER BY t.table_name",
            (list(patterns),),
        )
        metadata = cursor.fetchall()

        imported_tables: set[str] = set()
        if require_imported_rows:
            cursor.execute(
                "SELECT DISTINCT table_name FROM dataset_imports "
                "WHERE rows_inserted > 0 AND table_name LIKE ANY(%s)",
                (list(patterns),),
            )
            imported_tables = {row[0] for row in cursor.fetchall()}

    tables: list[RegisteredTable] = []
    stale_tables: list[str] = []
    for table_name, columns_json, exists in metadata:
        if not exists:
            stale_tables.append(table_name)
            continue
        if require_imported_rows and table_name not in imported_tables:
            continue
        columns = (
            json.loads(columns_json)
            if isinstance(columns_json, str)
            else columns_json
        )
        if not isinstance(columns, list):
            raise TypeError(
                f"Coloanele înregistrate pentru {table_name} nu sunt o listă JSON."
            )
        tables.append(
            RegisteredTable(table_name, frozenset(str(column) for column in columns))
        )

    if stale_tables:
        logging.warning(
            "Intrări dataset_tables fără tabel fizic, ignorate: %s",
            ", ".join(stale_tables),
        )
    return tables


def source_captions_for_tables(
    connection: psycopg.Connection,
    tables: list[RegisteredTable],
    *,
    include_table_name: bool = False,
) -> list[str]:
    table_names = [table.name for table in tables]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_name, year, source_path FROM dataset_imports "
            "WHERE table_name = ANY(%s) AND rows_inserted > 0 "
            "ORDER BY year NULLS FIRST, source_path",
            (table_names,),
        )
        imports = cursor.fetchall()

    captions: list[str] = []
    for table_name, year, source_path in imports:
        filename = str(source_path).replace("\\", "/").rsplit("/", 1)[-1]
        if include_table_name:
            prefix = f"{table_name} "
        else:
            prefix = ""
        year_label = f"{year}: " if year is not None else ""
        caption = f"{prefix}{year_label}{filename}"
        if caption not in captions:
            captions.append(caption)
    if not captions:
        raise RuntimeError(
            "Nu există fișiere-sursă cu rânduri importate pentru tabelele selectate."
        )
    return captions


def fetch_registered_rows(
    connection: psycopg.Connection,
    tables: list[RegisteredTable],
    fields: Mapping[str, tuple[str, ...]],
    *,
    fields_by_table: Mapping[str, Mapping[str, tuple[str, ...]]] | None = None,
) -> pd.DataFrame:
    queries: list[sql.Composable] = []
    selected_tables: list[str] = []
    for table in tables:
        if not {"cui", "year"}.issubset(table.columns):
            logging.warning(
                "Tabelul %s nu conține ambele coloane cui/year și este ignorat.",
                table.name,
            )
            continue
        table_fields = fields_by_table.get(table.name, fields) if fields_by_table else fields
        expressions = [
            sql.SQL("{}::text AS {}").format(
                sql.Identifier("cui"), sql.Identifier("cui")
            ),
            sql.SQL("{}::text AS {}").format(
                sql.Identifier("year"), sql.Identifier("year")
            ),
        ]
        expressions.extend(
            column_expression(table.columns, candidates, name)
            for name, candidates in table_fields.items()
        )
        queries.append(
            sql.SQL("SELECT {} FROM {}").format(
                sql.SQL(", ").join(expressions), sql.Identifier(table.name)
            )
        )
        selected_tables.append(table.name)

    if not queries:
        raise RuntimeError("Nu au fost găsite tabele valide cu coloanele cui și year.")

    print(f"Tabele PostgreSQL utilizate: {', '.join(selected_tables)}")
    statement = sql.SQL(" UNION ALL ").join(queries)
    column_names = ["cui", "year", *fields.keys()]
    frames: list[pd.DataFrame] = []
    with connection.cursor(name="plot_family_rows") as cursor:
        cursor.execute(statement)
        while rows := cursor.fetchmany(50_000):
            frames.append(pd.DataFrame.from_records(rows, columns=column_names))
    if not frames:
        raise RuntimeError("Tabelele selectate nu conțin rânduri.")
    return pd.concat(frames, ignore_index=True)


def column_expression(
    columns: frozenset[str], candidates: tuple[str, ...], alias: str
) -> sql.Composable:
    column = next((name for name in candidates if name in columns), None)
    if column is None:
        return sql.SQL("NULL::text AS {}").format(sql.Identifier(alias))
    return sql.SQL("{}::text AS {}").format(
        sql.Identifier(column), sql.Identifier(alias)
    )


def normalize_cui_year(data: pd.DataFrame, description: str) -> pd.DataFrame:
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
            "%s: se ignoră %d rânduri fără CUI sau cu an invalid.",
            description,
            int(invalid_keys.sum()),
        )
        normalized = normalized.loc[~invalid_keys].copy()
    normalized["year"] = normalized["year"].astype("int64")
    duplicates = normalized.duplicated(["cui", "year"], keep=False)
    if duplicates.any():
        raise ValueError(
            f"{description}: există {int(duplicates.sum())} rânduri cu chei "
            "CUI/an duplicate; agregarea ar putea număra aceleași raportări de "
            "mai multe ori."
        )
    return normalized


def normalize_numeric_columns(
    data: pd.DataFrame, columns: tuple[str, ...], description: str
) -> pd.DataFrame:
    normalized = data.copy()
    for column in columns:
        raw_values = normalized[column].astype("string").str.strip()
        raw_values = raw_values.mask(raw_values.eq(""))
        numbers = pd.to_numeric(raw_values, errors="coerce")
        invalid = raw_values.notna() & numbers.isna()
        if invalid.any():
            logging.warning(
                "%s: se ignoră %d valori nenumerice din coloana %s.",
                description,
                int(invalid.sum()),
                column,
            )
        normalized[column] = numbers
        normalized[f"_{column}_invalid"] = invalid
    return normalized


def save_figure(
    figure: plt.Figure, output_path: Path, source_files: list[str]
) -> None:
    if not source_files:
        raise RuntimeError("Nu există nume de fișiere-sursă pentru grafic.")
    source_text = "Fișiere-sursă: " + "; ".join(dict.fromkeys(source_files))
    source_lines = textwrap.wrap(source_text, width=145, break_long_words=False)
    width, current_height = figure.get_size_inches()
    footer_height = max(0.35, 0.12 * len(source_lines))
    height = current_height + footer_height
    figure.set_size_inches(width, height)
    bottom_margin = footer_height / height
    figure.tight_layout(rect=(0, bottom_margin, 1, 1))
    figure.text(
        0.01,
        0.01,
        "\n".join(source_lines),
        ha="left",
        va="bottom",
        fontsize=6.0,
    )
    figure.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(figure)
    print(f"Grafic salvat: {output_path}")
