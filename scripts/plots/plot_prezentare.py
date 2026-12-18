"""Grafice pentru prezentarea proiectului, in stilul graficelor existente.

Rulare (din radacina proiectului):
    python -m scripts.plots.plot_prezentare

Surse:
    dataset/firme_curate.csv          (src/cleanup/clean_firme.py)
    data.gov.ro_filtered_cui/         (bilanturile WEB_BL_BS_SL si WEB_UU)
    reports/model/metrici.json        (src/model/train_model.py)
    reports/clustere/profil_clustere_2025.csv (src/model/cluster_firme.py)

Graficele se salveaza in plots/prezentare/.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import FuncFormatter


PROJECT_DIR = Path(__file__).resolve().parents[2]
PLOT_STYLE = "seaborn-v0_8-whitegrid"
BLUE, ORANGE, GREEN, GRAY, RED, DARK_GRAY = (
    "#4472C4", "#ED7D31", "#70AD47", "#A5A5A5", "#C0504D", "#7F7F7F"
)
THOUSANDS = FuncFormatter(lambda value, _: f"{value:,.0f}")


def save_figure(figure: plt.Figure, output_path: Path, sources: list[str]) -> None:
    lines = textwrap.wrap(
        "Fișiere sursă: " + "; ".join(sources), width=125, break_long_words=False
    )
    bottom = min(0.25, 0.05 + 0.035 * len(lines))
    figure.tight_layout(rect=(0, bottom, 1, 1))
    figure.text(0.01, 0.01, "\n".join(lines), ha="left", va="bottom", fontsize=7)
    figure.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(figure)
    print(f"Grafic salvat: {output_path}")


def label_bars(
    axis, bars, values, fmt="{:,.0f}", inside_color="white", log=False
) -> None:
    largest = max(values) if len(values) else 0
    for bar, value in zip(bars, values):
        width = bar.get_width()
        inside = width > 0.18 * largest and not log
        if log:
            x = width * 1.15
        else:
            x = width - 0.01 * largest if inside else width + 0.01 * largest
        axis.text(
            x,
            bar.get_y() + bar.get_height() / 2,
            fmt.format(value),
            va="center",
            ha="right" if inside else "left",
            fontsize=9,
            color=inside_color if inside else "black",
        )


# --------------------------------------------------------------------------
# Curatare
# --------------------------------------------------------------------------
TIP_ENTITATE = {
    "firma": "Firmă (societate)",
    "asociatie_fundatie": "Asociație / fundație",
    "sediu_secundar": "Sediu secundar / punct de lucru",
    "asociatie_proprietari": "Asociație de proprietari",
    "cod_fiscal_special": "Cod fiscal special",
    "alta": "Altă entitate",
    "necunoscut": "Negăsit la ANAF",
    "pfa_ii_if": "PFA / II / IF",
}
FORMA_SURSA = {
    "anaf": "Furnizată de ANAF",
    "denumire": "Dedusă din denumire",
    "necunoscut": "Necunoscută",
}


def plot_cleanup(firme: pd.DataFrame, output_dir: Path) -> None:
    figure, axes = plt.subplots(
        1, 2, figsize=(12, 4.6), gridspec_kw={"width_ratios": [1, 1.35]}
    )

    source = firme["forma_juridica_sursa"].map(FORMA_SURSA).value_counts()
    source = source.reindex(list(FORMA_SURSA.values())).dropna()[::-1]
    bars = axes[0].barh(
        source.index, source.values, color=[GRAY, ORANGE, BLUE][-len(source):]
    )
    label_bars(axes[0], bars, source.values)
    axes[0].set(title="Forma juridică după curățare", xlabel="Număr de rânduri")
    axes[0].xaxis.set_major_formatter(THOUSANDS)

    tip = firme["tip_entitate"].map(TIP_ENTITATE).value_counts().sort_values()
    colors = [BLUE if label == TIP_ENTITATE["firma"] else GRAY for label in tip.index]
    bars = axes[1].barh(tip.index, tip.values, color=colors)
    label_bars(axes[1], bars, tip.values, log=True)
    axes[1].set(title="Tipul entității", xlabel="Număr de rânduri")
    axes[1].set_xscale("log")
    axes[1].set_xlim(5, tip.max() * 6)
    axes[1].xaxis.set_major_formatter(THOUSANDS)

    save_figure(
        figure,
        output_dir / "curatare_forma_tip_entitate.png",
        ["dataset/firme_curate.csv (src/cleanup/clean_firme.py)"],
    )


def plot_caen_sections(firme: pd.DataFrame, output_dir: Path) -> None:
    data = firme[firme["eligibil_model"].astype(str).eq("True")]
    labels = data["caen_sectiune"] + " – " + data["caen_sectiune_denumire"]
    counts = labels.value_counts()
    top = counts.nlargest(10)
    rest = int(counts.sum() - top.sum())
    missing = int(labels.isna().sum())
    top = top.sort_values()

    figure, axis = plt.subplots(figsize=(10, 5.2))
    bars = axis.barh(
        [textwrap.shorten(label, 58, placeholder="…") for label in top.index],
        top.values,
        color=BLUE,
    )
    label_bars(axis, bars, top.values)
    axis.set(
        title="Firmele eligibile pentru model, pe secțiuni CAEN (top 10)",
        xlabel="Număr de firme",
    )
    axis.xaxis.set_major_formatter(THOUSANDS)
    axis.text(
        0.99, 0.03,
        f"Alte secțiuni: {rest:,.0f} firme · fără CAEN valid: {missing:,.0f}",
        transform=axis.transAxes, ha="right", fontsize=9, color=DARK_GRAY,
    )
    save_figure(
        figure,
        output_dir / "caen_sectiuni.png",
        ["dataset/firme_curate.csv (coloanele caen_sectiune, eligibil_model)"],
    )


def plot_sectors(firme: pd.DataFrame, output_dir: Path) -> None:
    data = firme[firme["sector"].ne("")]
    active = data["stare_anaf"].isin(
        {"INREGISTRAT", "RELUARE ACTIVITATE", "TRANSFER(SOSIRE)"}
    )
    groups = pd.DataFrame({
        "Înregistrate / active": data[active].groupby("sector").size(),
        "Suspendate / dizolvate": data[
            data["stare_anaf"].isin({
                "SUSPENDARE ACTIVITATE",
                "DIZOLVARE FARA LICHIDARE(FUZIUNE)",
                "DIZOLVARE CU LICHIDARE(INCEPUT LICHIDARE)",
            })
        ].groupby("sector").size(),
        "Radiate / lichidate": data[
            data["stare_anaf"].isin({"RADIERE", "LICHIDAT"})
        ].groupby("sector").size(),
    }).fillna(0)
    groups.index = [f"Sector {value}" for value in groups.index]

    figure, axis = plt.subplots(figsize=(8, 4.8))
    left = pd.Series(0.0, index=groups.index)
    for column, color in zip(groups.columns, [GREEN, GRAY, RED]):
        axis.bar(groups.index, groups[column], bottom=left, label=column, color=color)
        left += groups[column]
    axis.set(
        title="Firme pe sectoare, după starea ANAF",
        ylabel="Număr de firme",
    )
    axis.yaxis.set_major_formatter(THOUSANDS)
    axis.legend(loc="upper right", fontsize=9, frameon=True)
    save_figure(
        figure,
        output_dir / "sectoare_stare.png",
        ["dataset/firme_curate.csv (coloanele sector, stare_anaf)"],
    )


# --------------------------------------------------------------------------
# Bilanturi
# --------------------------------------------------------------------------
def balance_family(path: Path) -> str | None:
    name = path.name.lower()
    if "bl_bs_sl" in name:
        return "WEB_BL_BS_SL (firme mijlocii și mari din 2015)"
    if re.search(r"web_uu", name):
        return "WEB_UU (firme mici și micro din 2015)"
    return None


def folder_year(path: Path) -> int:
    return int(re.search(r"(20\d{2})", path.parent.name).group(1))


def distinct_cuis(path: Path) -> set[str]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        header = [value.strip().lower() for value in next(reader)]
        index = header.index("cui")
        return {row[index].strip() for row in reader if len(row) > index}


def plot_balance_coverage(data_dir: Path, output_dir: Path) -> None:
    cuis: dict[tuple[str, int], set[str]] = {}
    sources: list[str] = []
    for path in sorted(data_dir.rglob("*.csv")):
        family = balance_family(path)
        if family is None:
            continue
        key = (family, folder_year(path))
        cuis.setdefault(key, set()).update(distinct_cuis(path))
        sources.append(path.name)

    counts = pd.Series({key: len(value) for key, value in cuis.items()}).unstack(0)
    counts = counts.reindex(range(counts.index.min(), counts.index.max() + 1))

    figure, axis = plt.subplots(figsize=(12, 4.8))
    bottom = pd.Series(0.0, index=counts.index)
    for column, color in zip(sorted(counts.columns), [BLUE, ORANGE]):
        values = counts[column].fillna(0)
        axis.bar(counts.index, values, bottom=bottom, color=color, label=column)
        bottom += values
    for year in counts.index[bottom.eq(0)]:
        axis.text(
            year, bottom.max() * 0.04, "lipsă", rotation=90,
            ha="center", va="bottom", fontsize=9, color=RED,
        )
    axis.set(
        title="CUI-uri cu bilanț pe an, în cele două familii de raportare",
        xlabel="Anul bilanțului",
        ylabel="CUI-uri distincte",
    )
    axis.set_xticks(counts.index)
    axis.tick_params(axis="x", rotation=45)
    axis.yaxis.set_major_formatter(THOUSANDS)
    axis.legend(loc="upper left", fontsize=9, frameon=True)
    save_figure(
        figure,
        output_dir / "bilanturi_pe_an_familii.png",
        ["data.gov.ro_filtered_cui/ (WEB_BL_BS_SL și WEB_UU, câte un fișier pe an)"],
    )
    print(counts.fillna(0).astype(int).to_string())


# --------------------------------------------------------------------------
# Model si clustere
# --------------------------------------------------------------------------
def plot_model(metrics_path: Path, output_dir: Path) -> None:
    metrics = {item["tinta"]: item for item in json.loads(metrics_path.read_text("utf-8"))}
    groups = [
        ("Profit\nfirme mici (UU)", "tinta_profit", "uu"),
        ("Profit\nfirme mari (BL)", "tinta_profit", "bl"),
        ("Direcția CA\nfirme mici (UU)", "tinta_directie", "uu"),
        ("Direcția CA\nfirme mari (BL)", "tinta_directie", "bl"),
    ]
    model = [metrics[t]["pe_familie"][f]["model_balanced_accuracy"] for _, t, f in groups]
    base = [
        metrics[t]["pe_familie"][f]["persistenta_balanced_accuracy"] for _, t, f in groups
    ]
    chance = [0.5, 0.5, 1 / 3, 1 / 3]

    figure, axis = plt.subplots(figsize=(10, 4.8))
    positions = range(len(groups))
    width = 0.36
    bars_base = axis.bar(
        [p - width / 2 for p in positions], base, width, color=GRAY,
        label="Bază: „ca anul trecut”",
    )
    bars_model = axis.bar(
        [p + width / 2 for p in positions], model, width, color=BLUE,
        label="Model (HistGradientBoosting)",
    )
    for bars in (bars_base, bars_model):
        for bar in bars:
            axis.text(
                bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.01,
                f"{bar.get_height():.2f}", ha="center", fontsize=9,
            )
    for position, value in zip(positions, chance):
        axis.hlines(
            value, position - 0.45, position + 0.45, colors=RED,
            linestyles="dashed", linewidth=1.2,
        )
    axis.plot([], [], color=RED, linestyle="dashed", label="Nivel la întâmplare")
    axis.set(
        title="Acuratețe echilibrată pe anul de test 2025",
        ylabel="Acuratețe echilibrată",
        ylim=(0, 1),
    )
    axis.set_xticks(list(positions), [label for label, _, _ in groups])
    axis.legend(loc="upper right", fontsize=9, frameon=True)
    save_figure(
        figure,
        output_dir / "model_vs_persistenta.png",
        ["reports/model/metrici.json (src/model/train_model.py)"],
    )


CLUSTER_NAMES = {
    -1: "Fără\nactivitate",
    0: "Mici și\nprofitabile",
    1: "Operaționale\nmari",
    2: "Micro\nsupraîndatorate",
    3: "Patrimoniale\n(active mari)",
}


def plot_clusters(profile_path: Path, output_dir: Path) -> None:
    profile = pd.read_csv(profile_path, encoding="utf-8-sig")
    profile = profile.set_index("cluster").loc[[0, 1, 2, 3, -1]]
    labels = [CLUSTER_NAMES[c] for c in profile.index]
    colors = [BLUE, GREEN, ORANGE, DARK_GRAY, GRAY]

    figure, axes = plt.subplots(1, 2, figsize=(12, 4.8))
    bars = axes[0].bar(labels, profile["nr_firme"], color=colors)
    for bar, share in zip(bars, profile["pondere_firme_%"]):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2, bar.get_height() * 1.01,
            f"{bar.get_height():,.0f}\n({share:.0f}%)", ha="center", va="bottom", fontsize=9,
        )
    axes[0].set(title="Firme în fiecare cluster (2025)", ylabel="Număr de firme")
    axes[0].set_ylim(0, profile["nr_firme"].max() * 1.25)
    axes[0].yaxis.set_major_formatter(THOUSANDS)

    bars = axes[1].bar(labels, profile["radiate_dupa_an_%"], color=colors)
    for bar in bars:
        axes[1].text(
            bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.08,
            f"{bar.get_height():.1f}%", ha="center", fontsize=9,
        )
    axes[1].set(
        title="Firme radiate după 2025 (validare externă)",
        ylabel="Procent din cluster (%)",
    )
    axes[1].set_ylim(0, profile["radiate_dupa_an_%"].max() * 1.25)
    for axis in axes:
        axis.tick_params(axis="x", labelsize=9)
    save_figure(
        figure,
        output_dir / "clustere_marime_radiere.png",
        ["reports/clustere/profil_clustere_2025.csv (src/model/cluster_firme.py)"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Graficele pentru prezentare")
    parser.add_argument(
        "--firme", type=Path, default=PROJECT_DIR / "dataset" / "firme_curate.csv"
    )
    parser.add_argument(
        "--bilanturi-dir", type=Path,
        default=PROJECT_DIR / "data.gov.ro_filtered_cui",
    )
    parser.add_argument(
        "--out-dir", type=Path, default=PROJECT_DIR / "plots" / "prezentare"
    )
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    plt.style.use(PLOT_STYLE)

    firme = pd.read_csv(
        args.firme, dtype=str, encoding="utf-8-sig", keep_default_na=False
    ).replace({"caen_sectiune": {"": None}, "caen_sectiune_denumire": {"": None}})
    plot_cleanup(firme, args.out_dir)
    plot_caen_sections(firme, args.out_dir)
    plot_sectors(firme, args.out_dir)
    plot_balance_coverage(args.bilanturi_dir, args.out_dir)
    plot_model(PROJECT_DIR / "reports" / "model" / "metrici.json", args.out_dir)
    plot_clusters(
        PROJECT_DIR / "reports" / "clustere" / "profil_clustere_2025.csv", args.out_dir
    )


if __name__ == "__main__":
    main()
