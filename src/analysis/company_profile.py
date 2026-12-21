"""Profil financiar descriptiv pentru o entitate identificată prin CUI."""
from __future__ import annotations

import math
import pandas as pd

from .data_loader import balances, cuis, normalize_cui, profiles
from src.model.train_model import net_profit


def financial_metrics(rows: pd.DataFrame) -> pd.DataFrame:
    """Indicatori comparabili, fără completarea automată a valorilor lipsă."""
    result = rows.copy()
    result["rezultat_net"] = net_profit(result)
    assets = result["active_imobilizate"] + result["active_circulante"]
    result["active_totale"] = assets
    result["marja_neta_pct"] = (
        100 * result["rezultat_net"] / result["cifra_afaceri"].where(result["cifra_afaceri"] > 0)
    )
    result["indatorare_pct"] = 100 * result["datorii"] / assets.where(assets > 0)
    return result


def annual_change(current, previous):
    """Variație procentuală față de anul calendaristic precedent."""
    if pd.isna(current) or pd.isna(previous) or previous == 0:
        return float("nan")
    return 100 * (current - previous) / abs(previous)


def format_value(value, unit=""):
    if pd.isna(value):
        return "necunoscut"
    if isinstance(value, str):
        return value
    if not math.isfinite(float(value)):
        return "necunoscut"
    return f"{value:,.2f}{unit}"


def get_history(cui: str, as_of: int | None = None) -> pd.DataFrame:
    cui = normalize_cui(cui)
    data = balances()
    rows = data.loc[data["cui"].eq(cui)]
    if as_of is not None:
        rows = rows.loc[rows["an"] <= as_of]
    return financial_metrics(rows.sort_values("an"))


def get_anaf_profile(cui: str) -> dict:
    """Profilul local este opțional. Nu se inventează date ANAF."""
    try:
        table = profiles()
    except (OSError, ValueError, KeyError) as exc:
        print(f"Profilul ANAF nu a putut fi citit: {exc}")
        return {}
    if table is None:
        return {}
    keys = table.index.astype(str).str.strip().str.upper().str.removeprefix("RO").str.strip()
    rows = table.loc[keys == cui]
    return {} if rows.empty else rows.iloc[0].to_dict()


def company_profile(cui: str, as_of: int | None = None) -> dict:
    cui = normalize_cui(cui)
    rows = get_history(cui, as_of)
    result = {
        "cui": cui, "in_lista": cui in cuis(), "anaf": get_anaf_profile(cui),
        "istoric": rows, "ultimul": None, "variatii": {},
    }
    if rows.empty:
        return result
    last = rows.iloc[-1]
    result["ultimul"] = last
    year = int(last["an"])
    previous = rows.loc[rows["an"].eq(year - 1)]
    if not previous.empty:
        for col in ("cifra_afaceri", "rezultat_net", "salariati"):
            result["variatii"][col] = annual_change(last[col], previous.iloc[0][col])
    return result


def print_profile(cui: str, as_of: int | None = None) -> dict:
    profile = company_profile(cui, as_of)
    print(f"\n=== PROFIL FIRMA | CUI {profile['cui']} ===")
    print("In lista initiala:", "DA" if profile["in_lista"] else "NU")
    if profile["anaf"]:
        print("Profil ANAF local (stare la momentul colectarii):")
        for key in ("denumire", "forma_juridica", "stare_inregistrare_anaf",
                    "cod_caen", "sector", "localitate", "adresa", "colectat_la"):
            print(f"  {key}: {format_value(profile['anaf'].get(key, pd.NA))}")
    else:
        print("Profilul ANAF complet nu este disponibil pentru acest CUI.")
    last = profile["ultimul"]
    if last is None:
        print("Nu exista bilanturi BL/UU pentru acest CUI in perioada selectata.")
        return profile
    rows = profile["istoric"]
    year = int(last["an"])
    print(f"Bilanturi disponibile: {len(rows)} | {int(rows['an'].min())}-{year}")
    missing = sorted(set(range(int(rows["an"].min()), year + 1)) - set(rows["an"]))
    print("Ani fara bilant in acest interval:", missing)
    print(f"Ultimul bilant: {year} | CAEN: {format_value(last['caen'])} | Familie: {last['familie']}")
    for col, label, unit in (
        ("cifra_afaceri", "Cifra de afaceri", " lei"),
        ("rezultat_net", "Rezultat net (cu semn)", " lei"),
        ("datorii", "Datorii", " lei"),
        ("active_totale", "Active totale", " lei"),
        ("capitaluri", "Capitaluri proprii", " lei"),
        ("salariati", "Numar mediu de salariati", ""),
        ("marja_neta_pct", "Marja neta", "%"),
        ("indatorare_pct", "Datorii / active", "%"),
    ):
        print(f"  {label}: {format_value(last[col], unit)}")
    if pd.isna(last["profit_net"]) != pd.isna(last["pierdere_neta"]):
        print("Nota: rezultatul net urmeaza conventia proiectului: componenta unica raportata este folosita cu semn.")
    if profile["variatii"]:
        print(f"Variatii fata de {year - 1}:")
        for col, value in profile["variatii"].items():
            print(f"  {col}: {format_value(value, '%')}")
    else:
        print(f"Variatii anuale indisponibile: lipseste bilantul din {year - 1}.")
    if pd.notna(last["rezultat_net"]):
        label = "profit" if last["rezultat_net"] > 0 else "pierdere" if last["rezultat_net"] < 0 else "rezultat zero"
        print(f"Concluzie descriptiva: {label} in ultimul an disponibil.")
    return profile
