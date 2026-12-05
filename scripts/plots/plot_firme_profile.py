"""Generate Romanian aggregate charts from the PostgreSQL firme profile table."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import FuncFormatter

from .plot_family_support import connect, save_figure


PROFILE_SOURCE = ["firme.csv (din arhiva dataset/firme.zip; tabelul firme)"]


def load_profile(connection) -> pd.DataFrame:
    columns = (
        "cui",
        "forma_juridica",
        "cod_caen",
        "platitor_tva",
        "tva_incasare",
        "inactiv_fiscal",
        "localitate",
        "data_inregistrare_anaf",
    )
    statement = "SELECT " + ", ".join(f'"{column}"' for column in columns)
    statement += ' FROM "firme" ORDER BY "cui"'
    frames: list[pd.DataFrame] = []
    with connection.cursor(name="plot_firme_profile") as cursor:
        cursor.execute(statement)
        while rows := cursor.fetchmany(50_000):
            frames.append(pd.DataFrame.from_records(rows, columns=columns))
    if not frames:
        raise RuntimeError("Tabelul PostgreSQL firme nu conține profiluri.")
    data = pd.concat(frames, ignore_index=True)
    for column in columns[1:]:
        data[column] = data[column].astype("string").str.strip()
        data[column] = data[column].mask(data[column].eq(""))
    return data


def plot_legal_forms(data: pd.DataFrame, output_dir: Path) -> None:
    values = data["forma_juridica"].fillna("Necunoscut")
    counts = values.value_counts()
    top = counts.nlargest(10)
    remaining = int(counts.sum() - top.sum())
    if remaining:
        top.loc["Alte forme (cumulate)"] = remaining
    top = top.sort_values()

    figure, axis = plt.subplots(figsize=(11, max(5, 0.42 * len(top) + 2)))
    axis.barh(top.index, top.values, color="#4472C4")
    axis.set(
        title="Forme juridice în tabelul de profil al firmelor",
        xlabel="Număr de firme",
        ylabel="Forma juridică",
    )
    axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    save_figure(figure, output_dir / "firme_legal_forms.png", PROFILE_SOURCE)


def plot_tax_status(data: pd.DataFrame, output_dir: Path) -> None:
    fields = (
        ("platitor_tva", "Înregistrată în scopuri de TVA"),
        ("tva_incasare", "TVA la încasare"),
        ("inactiv_fiscal", "Inactivă fiscal"),
    )
    labels = [label for _, label in fields]
    yes_counts: list[int] = []
    no_counts: list[int] = []
    unknown_counts: list[int] = []
    for column, _ in fields:
        values = data[column].str.casefold()
        yes = values.isin({"true", "1", "da", "yes"})
        no = values.isin({"false", "0", "nu", "no"})
        yes_counts.append(int(yes.sum()))
        no_counts.append(int(no.sum()))
        unknown_counts.append(int((~yes & ~no).sum()))

    figure, axis = plt.subplots(figsize=(10, 5))
    axis.barh(labels, yes_counts, label="Da", color="#70AD47")
    axis.barh(
        labels,
        no_counts,
        left=yes_counts,
        label="Nu",
        color="#4472C4",
    )
    known_counts = [yes + no for yes, no in zip(yes_counts, no_counts)]
    axis.barh(
        labels,
        unknown_counts,
        left=known_counts,
        label="Necunoscut",
        color="#A5A5A5",
    )
    axis.set(
        title="Statut TVA și inactivitate fiscală",
        xlabel="Număr de firme",
        ylabel="Indicator de profil",
    )
    axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    axis.legend(loc="lower right")
    save_figure(figure, output_dir / "firme_tax_status.png", PROFILE_SOURCE)


def plot_caen_and_localities(data: pd.DataFrame, output_dir: Path) -> None:
    caen_counts = (
        data.dropna(subset=["cod_caen"])
        .groupby("cod_caen")["cui"]
        .nunique()
        .nlargest(10)
        .sort_values()
    )
    locality_counts = (
        data.dropna(subset=["localitate"])
        .groupby("localitate")["cui"]
        .nunique()
        .nlargest(10)
        .sort_values()
    )
    figure, axes = plt.subplots(1, 2, figsize=(14, max(6, 0.4 * max(len(caen_counts), len(locality_counts)) + 2)))
    axes[0].barh(caen_counts.index, caen_counts.values, color="#4472C4")
    axes[0].set(
        title="Top coduri CAEN",
        xlabel="Număr de CUI-uri distincte",
        ylabel="Cod CAEN",
    )
    axes[1].barh(locality_counts.index, locality_counts.values, color="#ED7D31")
    axes[1].set(
        title="Top localități",
        xlabel="Număr de CUI-uri distincte",
        ylabel="Localitate",
    )
    for axis in axes:
        axis.xaxis.set_major_formatter(
            FuncFormatter(lambda value, _: f"{value:,.0f}")
        )
    save_figure(
        figure,
        output_dir / "firme_caen_localities.png",
        PROFILE_SOURCE,
    )


def plot_registration_years(data: pd.DataFrame, output_dir: Path) -> None:
    registration_years = (
        data["data_inregistrare_anaf"]
        .str.extract(r"^(\d{4})", expand=False)
        .dropna()
        .astype("int64")
    )
    if registration_years.empty:
        raise RuntimeError(
            "Nu există date de înregistrare ANAF din care să poată fi extras anul."
        )
    counts = registration_years.value_counts().sort_index()
    figure, axis = plt.subplots(figsize=(12, 5))
    axis.bar(counts.index, counts.values, color="#70AD47")
    axis.set(
        title="Firme din eșantion după anul înregistrării ANAF",
        xlabel="Anul înregistrării",
        ylabel="Număr de firme",
    )
    axis.set_xticks(counts.index)
    axis.tick_params(axis="x", rotation=45)
    axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    save_figure(
        figure,
        output_dir / "firme_registration_years.png",
        PROFILE_SOURCE,
    )


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "encoding", "").lower() != "utf-8":
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Generează grafice agregate din tabelul PostgreSQL firme."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("plots") / "profile",
        help="Directorul de ieșire (implicit: plots/profile).",
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    with connect() as connection:
        data = load_profile(connection)

    print(
        f"Profiluri încărcate: {len(data):,} CUI-uri distincte; "
        f"{data['data_inregistrare_anaf'].notna().sum():,} cu dată de înregistrare."
    )
    plot_legal_forms(data, args.output_dir)
    plot_tax_status(data, args.output_dir)
    plot_caen_and_localities(data, args.output_dir)
    plot_registration_years(data, args.output_dir)


if __name__ == "__main__":
    main()
