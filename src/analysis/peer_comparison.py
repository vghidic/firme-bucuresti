"""Comparație cu entități din același CAEN (4 cifre) și an."""
from __future__ import annotations

import re
import pandas as pd

from .company_profile import financial_metrics, format_value, get_history
from .data_loader import balances, normalize_cui


METRICS = {
    "cifra_afaceri": ("Cifra de afaceri", " lei"),
    "rezultat_net": ("Rezultat net", " lei"),
    "marja_neta_pct": ("Marja neta", "%"),
    "datorii": ("Datorii", " lei"),
    "indatorare_pct": ("Datorii / active", "%"),
    "salariati": ("Salariati", ""),
}


def compare_peers(cui: str, year: int | None = None) -> dict:
    cui = normalize_cui(cui)
    rows = get_history(cui, year)
    if year is not None:
        rows = rows.loc[rows["an"].eq(year)]
    if rows.empty:
        raise ValueError("Nu exista bilant pentru acest CUI in anul solicitat.")
    firm = rows.iloc[-1]
    year = int(firm["an"])
    caen = str(firm["caen"])
    if not re.fullmatch(r"[0-9]{4}", caen) or caen == "0000":
        raise ValueError("Firma nu are cod CAEN valid in bilantul selectat.")
    data = balances()
    peers = financial_metrics(data.loc[
        data["an"].eq(year) & data["caen"].eq(caen) & ~data["cui"].eq(cui)
    ])
    stats = []
    for col, (label, unit) in METRICS.items():
        valid = peers[col].dropna()
        valid = valid[~valid.isin([float("inf"), float("-inf")])]
        value = firm[col]
        count = len(valid)
        quantiles = valid.quantile([.25, .5, .75]) if count else pd.Series(index=[.25, .5, .75], dtype=float)
        percentile = (
            100 * ((valid < value).sum() + .5 * (valid == value).sum()) / count
            if count and pd.notna(value) else float("nan")
        )
        stats.append({"indicator": col, "label": label, "unit": unit, "firma": value,
                      "n_valid": count, "q1": quantiles.loc[.25], "mediana": quantiles.loc[.5],
                      "q3": quantiles.loc[.75], "percentila": percentile})
    return {"cui": cui, "an": year, "caen": caen, "n_peers": len(peers), "statistici": stats}


def print_comparison(cui: str, year: int | None = None) -> dict:
    result = compare_peers(cui, year)
    print(f"\n=== COMPARATIE CAEN {result['caen']} | {result['an']} | CUI {result['cui']} ===")
    print(f"Alte firme cu acelasi CAEN si an (BL + UU): {result['n_peers']}")
    if result["n_peers"] < 10:
        print("Atentie: grup de referinta mic; comparatia este orientativa.")
    for stat in result["statistici"]:
        unit = stat["unit"]
        print(f"  {stat['label']}: firma={format_value(stat['firma'], unit)} | "
              f"mediana={format_value(stat['mediana'], unit)} | "
              f"Q1-Q3={format_value(stat['q1'], unit)} .. {format_value(stat['q3'], unit)} | "
              f"percentila={format_value(stat['percentila'])} | n={stat['n_valid']}")
    print("Percentila indica pozitia relativa in grup, nu un calificativ financiar.")
    return result
