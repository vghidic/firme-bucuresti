"""Profilurile bilanțurilor semnalate de modelul de anomalii al echipei."""
from __future__ import annotations

from pathlib import Path
import pandas as pd

from .data_loader import normalize_cui
from .company_profile import print_profile, format_value
from .peer_comparison import print_comparison
from src.model.train_model import ROOT

RULES = {
    "regula_circulante_mai_mici_decat_componente": "Componentele activelor circulante depasesc totalul (toleranta modelului).",
    "regula_profit_si_pierdere": "Profit net si pierdere neta strict pozitive simultan.",
    "regula_rezultat_incoerent": "Venituri - cheltuieli difera de rezultatul brut cu peste 1.000 lei.",
    "regula_numerar_negativ": "Casa si conturi la banci au valoare negativa.",
}


def read_anomalies(path: Path | None = None) -> pd.DataFrame:
    if path is None:
        candidates = sorted((ROOT / "reports" / "model").glob("anomalii_[0-9][0-9][0-9][0-9].csv"))
        if not candidates:
            raise FileNotFoundError("Nu exista raport de anomalii in reports/model. "
                                    "Genereaza-l cu scriptul existent train_model.py.")
        path = candidates[-1]
    table = pd.read_csv(path, dtype={"cui": str, "caen": str}, encoding="utf-8-sig")
    required = {"cui", "an", "familie", "scor_anomalie", "nr_reguli_incalcate"}
    if not required.issubset(table.columns):
        raise ValueError(f"Raport incomplet: {path}")
    table["cui"] = table["cui"].str.strip().str.upper().str.removeprefix("RO").str.strip()
    table["scor_anomalie"] = pd.to_numeric(table["scor_anomalie"], errors="coerce")
    table["an"] = pd.to_numeric(table["an"], errors="raise").astype(int)
    return table.sort_values("scor_anomalie", ascending=False)


def list_anomalies(top: int = 5) -> pd.DataFrame:
    table = read_anomalies()
    selected = table.groupby(["an", "familie"], sort=False).head(top)
    print("\n=== TOP ANOMALII DIN RAPORTUL EXISTENT ===")
    print(selected[["cui", "an", "familie", "scor_anomalie", "nr_reguli_incalcate"]].to_string(index=False))
    return selected


def explain_anomaly(cui: str) -> dict:
    cui = normalize_cui(cui)
    table = read_anomalies()
    rows = table.loc[table["cui"].eq(cui)]
    if rows.empty:
        print("CUI-ul nu apare in raportul de anomalii selectat. "
              "Raportul include doar cele mai atipice bilanturi; absenta nu demonstreaza normalitatea.")
        profile = print_profile(cui)
        return {"anomalie": None, "profil": profile}
    row = rows.iloc[0]
    year = int(row["an"])
    same_family = table.loc[table["an"].eq(year) & table["familie"].eq(row["familie"])]
    rank = 1 + int((same_family["scor_anomalie"] > row["scor_anomalie"]).sum())
    print(f"\n=== ANOMALIE | CUI {cui} | {year} | {row['familie']} ===")
    print(f"Scor Isolation Forest: {row['scor_anomalie']:.6f} (mai mare = mai atipic)")
    print(f"Pozitie in raportul familiei: {rank}/{len(same_family)}")
    print("Reguli contabile semnalate:", row["nr_reguli_incalcate"])
    for key, explanation in RULES.items():
        if key in row and str(row[key]).strip().lower() in {"true", "1", "1.0"}:
            print("  -", explanation)
    if row["nr_reguli_incalcate"] == 0:
        print("Nicio regula contabila nu a fost semnalata; scorul statistic poate fi totusi ridicat.")
    for key in ("forma_juridica", "sector", "caen", "cifra_afaceri", "rezultat_net",
                "datorii", "capitaluri", "salariati"):
        if key in row:
            print(f"  {key}: {format_value(row[key])}")
    profile = print_profile(cui, as_of=year)
    comparison = None
    try:
        comparison = print_comparison(cui, year)
        outside = []
        for stat in comparison["statistici"]:
            if stat["n_valid"] < 10 or pd.isna(stat["firma"]):
                continue
            if stat["firma"] < stat["q1"]:
                outside.append(f"{stat['label']}: sub Q1")
            elif stat["firma"] > stat["q3"]:
                outside.append(f"{stat['label']}: peste Q3")
        if outside:
            print("Abateri descriptive fata de grupul CAEN (nu cauze atribuite algoritmului):")
            for item in outside:
                print("  -", item)
    except ValueError as exc:
        print("Comparatie CAEN indisponibila:", exc)
    print("Regulile si comparatia ofera context descriptiv. Nu explica exact contributia fiecarui "
          "indicator la scorul Isolation Forest. O anomalie statistica nu implica automat frauda.")
    return {"anomalie": row, "profil": profile, "comparatie": comparison}
