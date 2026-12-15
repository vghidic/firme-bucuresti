"""Model de predicție a evoluției financiare + detectare de anomalii.

Rulare (din rădăcina proiectului):
    python src/model/train_model.py              # ambele familii (implicit)
    python src/model/train_model.py --familii bl # doar firmele mijlocii/mari

Ce face:
1. Încarcă bilanțurile din data.gov.ro_filtered_cui/ (2009-2025), din două
   familii cu aceleași coloane, și unifică numele coloanelor între ani:
     - `bl` = WEB_BL_BS_SL: până în 2014 toate firmele, din 2015 doar cele
       mijlocii și mari (~7-10 mii/an);
     - `uu` = WEB_UU: din 2015 firmele mici și micro (~67-139 mii/an).
   Scăderea de la ~71 mii (2014) la ~10 mii (2015) în WEB_BL_BS_SL nu e o
   pierdere de date: firmele mici au trecut în WEB_UU.
2. Construiește perechi (firmă, an t): caracteristici din bilanțul t-1 (+ variația
   t-2 -> t-1), familia din t-1 și profilul ANAF (CAEN, sector, formă juridică,
   vechime); ținta vine din bilanțul anului t, indiferent de familie.
3. Antrenează două clasificatoare (HistGradientBoosting) cu împărțire temporală:
     - `profit`   : firma are profit net în anul t (da/nu)
     - `directie` : cifra de afaceri în t față de t-1: scădere / stagnare / creștere
   și le compară cu baze simple (persistența: „ca anul trecut”), în total și
   separat pe familie.
4. Rulează IsolationForest pe ultimul an, separat pe familie, + verificări
   contabile și salvează cele mai atipice bilanțuri din fiecare familie.

Câmpurile ANAF care descriu starea *de azi* (platitor_tva, inactiv_fiscal,
stare_inregistrare_anaf) NU sunt folosite: ar scurge informație din viitor.
Lipsa unui bilanț nu este tratată ca zero; perechile fără t-1 sunt excluse.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, IsolationForest
from sklearn.inspection import permutation_importance
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    f1_score,
    roc_auc_score,
)

ROOT = Path(__file__).resolve().parents[2]

# Nume canonice pentru indicatori; cheia este numele normalizat din fișier.
COLUMN_MAP = {
    "cui": "cui",
    "caen": "caen",
    "active imobilizate total": "active_imobilizate",
    "active circulante total": "active_circulante",
    "stocuri": "stocuri",
    "stocuri total": "stocuri",
    "creante": "creante",
    "casa si conturi la banci": "casa_banci",
    "cheltuieli in avans": "cheltuieli_avans",
    "datorii": "datorii",
    "venituri in avans": "venituri_avans",
    "provizioane": "provizioane",
    "capitaluri total": "capitaluri",
    "capital subscris varsat": "capital_subscris",
    "capital": "capital_subscris",  # WEB_UU 2011-2015
    "cifra de afaceri neta": "cifra_afaceri",
    "venituri totale": "venituri",
    "cheltuieli totale": "cheltuieli",
    "profit brut": "profit_brut",
    "pierdere bruta": "pierdere_bruta",
    "profit net": "profit_net",
    "pierdere neta": "pierdere_neta",
    "numar mediu de salariati": "salariati",
}
INDICATORS = [c for c in dict.fromkeys(COLUMN_MAP.values()) if c not in ("cui", "caen")]

# Pragul pentru „stagnare” la cifra de afaceri (±10%).
STAGNATION = 0.10


def normalize_header(header: str) -> str:
    text = unicodedata.normalize("NFKD", header.lstrip("﻿"))
    text = text.encode("ascii", "ignore").decode().lower()
    text = re.sub(r"din care:?", "", text)
    text = text.replace("profitul", "profit")
    text = re.sub(r"[^a-z ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def year_from_path(path: Path) -> int:
    return int(re.search(r"(20\d{2})", path.parent.name).group(1))


PROFILE_COLUMNS = ["cui", "forma_juridica", "sector", "an_infiintare"]

# Unde poate fi fiecare sursă: structura echipei (dataset/, ca în
# DATABASE_SETUP.md) și structura din rădăcina repo-ului. Prima găsită câștigă.
FIRME_CANDIDATES = [
    ROOT / "dataset" / "firme.zip",
    ROOT / "dataset" / "firme.csv",
    ROOT / "firme.zip",
    ROOT / "firme" / "firme.csv",
]
BILANTURI_CANDIDATES = [
    ROOT / "data.gov.ro_filtered_cui" / "data.gov.ro",
    ROOT / "dataset" / "data.gov.ro",
]


def first_existing(candidates: list[Path]) -> Path | None:
    return next((path for path in candidates if path.exists()), None)


# Familiile de raportare cu aceleași coloane. Din 2015, firmele mici și micro
# raportează în WEB_UU, iar cele mijlocii și mari în WEB_BL_BS_SL; în același an
# un CUI apare într-o singură familie. Ordinea dă prioritatea la duplicate.
FAMILIES = {"bl": "bl_bs_sl", "uu": "web_uu"}


def canonical_columns(headers: list[str], source: str) -> list[str | None]:
    names = [COLUMN_MAP.get(normalize_header(h)) for h in headers]
    # WEB_UU 2014-2015: coloana „Pierdere bruta” e etichetată „Pierdere neta”,
    # deci apare de două ori; prima apariție (după „Profit brut”) e pierderea brută.
    if names.count("pierdere_neta") == 2 and "pierdere_bruta" not in names:
        names[names.index("pierdere_neta")] = "pierdere_bruta"
    known = [n for n in names if n]
    if len(known) != len(set(known)):
        raise ValueError(f"{source}: coloane duplicate după normalizare: {headers}")
    return names


def load_balances(data_dir: Path, families: list[str]) -> pd.DataFrame:
    frames = []
    for path in sorted(data_dir.rglob("*.csv")):
        # Ca load_postgres.py: doar fișierele deja filtrate pe CUI-urile din București.
        if not path.parent.name.endswith("_filtered_cui"):
            continue
        family = next((f for f in families if FAMILIES[f] in path.name.lower()), None)
        if family is None:
            continue
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        names = canonical_columns(list(df.columns), path.name)
        keep = [i for i, n in enumerate(names) if n]
        df = df.iloc[:, keep]
        df.columns = [names[i] for i in keep]
        df["an"] = year_from_path(path)
        df["familie"] = family
        frames.append(df)
        print(f"  {family.upper()} {df['an'].iat[0]}  {path.name}: {len(df):>6} rânduri")

    if not frames:
        raise SystemExit(f"Nu am găsit fișiere {', '.join(FAMILIES[f] for f in families)} "
                         f"în {data_dir}/*_filtered_cui/")
    # Unii ani au două fișiere pentru aceeași familie (ex. WEB_UU_AN2015 și
    # web_uu_2015); la un CUI-an duplicat păstrăm familia prioritară, apoi
    # fișierul mai complet.
    frames.sort(key=lambda d: (families.index(d["familie"].iat[0]), -len(d)))
    data = pd.concat(frames, ignore_index=True)
    data["cui"] = data["cui"].str.strip().str.removeprefix("RO")
    for col in INDICATORS:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data["caen"] = data["caen"].str.strip().str.zfill(4)
    before = len(data)
    data = data.drop_duplicates(["cui", "an"], keep="first")
    print(f"  (eliminate {before - len(data)} rânduri CUI-an duplicate)")
    return data.sort_values(["cui", "an"]).reset_index(drop=True)


def load_profiles(path: Path | None) -> pd.DataFrame:
    """Profilul ANAF din firme.csv sau firme.zip (care conține firme.csv).

    Fără fișier, modelul rulează doar pe bilanțuri: CAEN rămâne (vine din
    bilanț), dar sectorul, forma juridică și vechimea devin „necunoscut”.
    """
    if path is None:
        print("ATENȚIE: nu am găsit firme.csv/firme.zip "
              f"(am căutat: {', '.join(str(p.relative_to(ROOT)) for p in FIRME_CANDIDATES)}).\n"
              "         Continui fără profilul ANAF (sector, formă juridică, vechime).")
        return pd.DataFrame({col: pd.Series(dtype="float" if col == "an_infiintare" else "str")
                             for col in PROFILE_COLUMNS})

    print(f"Încarc profilul firmelor din {path}")
    prof = pd.read_csv(
        path,
        dtype=str,
        encoding="utf-8-sig",
        usecols=["cui", "forma_juridica", "data_inregistrare_anaf", "localitate"],
    )
    prof["cui"] = prof["cui"].str.strip().str.removeprefix("RO")
    sector = prof["localitate"].str.extract(r"Sector (\d)", expand=False)
    prof["sector"] = sector.fillna("altul")
    prof["an_infiintare"] = pd.to_datetime(
        prof["data_inregistrare_anaf"], errors="coerce"
    ).dt.year
    prof["forma_juridica"] = prof["forma_juridica"].fillna("NECUNOSCUT")
    return prof[PROFILE_COLUMNS]


def net_profit(df: pd.DataFrame) -> pd.Series:
    """Profit net cu semn: profit_net - pierdere_neta (NaN dacă ambele lipsesc)."""
    both_missing = df["profit_net"].isna() & df["pierdere_neta"].isna()
    value = df["profit_net"].fillna(0) - df["pierdere_neta"].fillna(0)
    return value.mask(both_missing)


def slog(x: pd.Series) -> pd.Series:
    """Logaritm cu semn, ca să comprimăm valori de la -1e9 la 1e9."""
    return np.sign(x) * np.log1p(np.abs(x))


def safe_ratio(a: pd.Series, b: pd.Series) -> pd.Series:
    out = a / b.where(b.abs() > 0)
    return out.clip(-10, 10)


def growth(cur: pd.Series, prev: pd.Series) -> pd.Series:
    return safe_ratio(cur - prev, prev.abs())


def build_pairs(bal: pd.DataFrame, prof: pd.DataFrame) -> pd.DataFrame:
    bal = bal.copy()
    bal["rezultat_net"] = net_profit(bal)

    cur = bal[["cui", "an", "cifra_afaceri", "rezultat_net"]].rename(
        columns={"cifra_afaceri": "ca_t", "rezultat_net": "rezultat_t"}
    )
    prev = bal.add_suffix("_p1").rename(columns={"cui_p1": "cui"})
    prev["an"] = prev["an_p1"] + 1
    prev2 = bal[["cui", "an", "cifra_afaceri", "venituri", "rezultat_net", "salariati"]]
    prev2 = prev2.add_suffix("_p2").rename(columns={"cui_p2": "cui"})
    prev2["an"] = prev2["an_p2"] + 2

    df = cur.merge(prev, on=["cui", "an"], how="inner")
    df = df.merge(prev2, on=["cui", "an"], how="left")
    df = df.merge(prof, on="cui", how="left")

    feats = pd.DataFrame(index=df.index)
    for col in INDICATORS + ["rezultat_net"]:
        feats[f"{col}_slog"] = slog(df[f"{col}_p1"])
    active_total = df["active_imobilizate_p1"].fillna(0) + df["active_circulante_p1"].fillna(0)
    feats["grad_indatorare"] = safe_ratio(df["datorii_p1"], active_total)
    feats["capitaluri_pe_active"] = safe_ratio(df["capitaluri_p1"], active_total)
    feats["marja_neta"] = safe_ratio(df["rezultat_net_p1"], df["cifra_afaceri_p1"])
    feats["lichiditate"] = safe_ratio(df["casa_banci_p1"], df["datorii_p1"])
    feats["ca_pe_salariat"] = slog(safe_ratio(df["cifra_afaceri_p1"], df["salariati_p1"]) * 1)
    feats["crestere_ca_t1"] = growth(df["cifra_afaceri_p1"], df["cifra_afaceri_p2"])
    feats["crestere_venituri_t1"] = growth(df["venituri_p1"], df["venituri_p2"])
    feats["delta_rezultat_slog"] = slog(df["rezultat_net_p1"] - df["rezultat_net_p2"])
    feats["delta_salariati"] = df["salariati_p1"] - df["salariati_p2"]
    feats["are_t2"] = df["an_p2"].notna().astype(int)
    # Familia din t-1 (BL = firmă mijlocie/mare, UU = mică/micro). Familia din t
    # nu e folosită: nu e cunoscută în momentul predicției.
    feats["familie"] = df["familie_p1"]
    feats["vechime"] = (df["an"] - df["an_infiintare"]).clip(lower=0)
    feats["caen_diviziune"] = df["caen_p1"].str[:2].fillna("NA")
    feats["sector"] = df["sector"].fillna("necunoscut")
    feats["forma_juridica"] = df["forma_juridica"].fillna("NECUNOSCUT")

    # Ținte
    df["tinta_profit"] = (df["rezultat_t"] > 0).astype(float).where(df["rezultat_t"].notna())
    g = growth(df["ca_t"], df["cifra_afaceri_p1"])
    direction = pd.Series(np.where(g > STAGNATION, "crestere",
                          np.where(g < -STAGNATION, "scadere", "stagnare")), index=df.index)
    ok = df["ca_t"].notna() & (df["cifra_afaceri_p1"].abs() > 0)
    df["tinta_directie"] = direction.where(ok)
    g_prev = growth(df["cifra_afaceri_p1"], df["cifra_afaceri_p2"])
    df["baza_directie"] = pd.Series(np.where(g_prev > STAGNATION, "crestere",
                                    np.where(g_prev < -STAGNATION, "scadere", "stagnare")),
                                    index=df.index).where(g_prev.notna())
    df["baza_profit"] = (df["rezultat_net_p1"] > 0).astype(float)

    meta = df[["cui", "an", "tinta_profit", "tinta_directie", "baza_profit", "baza_directie"]]
    return pd.concat([meta, feats], axis=1)


CATEGORICAL = ["caen_diviziune", "sector", "forma_juridica", "familie"]


def make_xy(df: pd.DataFrame, feature_cols: list[str]) -> pd.DataFrame:
    X = df[feature_cols].copy()
    for col in (c for c in CATEGORICAL if c in X):
        X[col] = X[col].astype("category")
    return X


def align_categories(train: pd.DataFrame, other: pd.DataFrame) -> pd.DataFrame:
    other = other.copy()
    for col in (c for c in CATEGORICAL if c in other):
        other[col] = pd.Categorical(other[col], categories=train[col].cat.categories)
    return other


def train_task(pairs: pd.DataFrame, target: str, baseline: str, test_year: int, train_from: int,
               feature_cols: list[str], out_dir: Path) -> dict:
    data = pairs[pairs[target].notna()]
    train = data[(data["an"] < test_year) & (data["an"] >= train_from)]
    test = data[data["an"] == test_year]
    X_tr = make_xy(train, feature_cols)
    X_te = align_categories(X_tr, make_xy(test, feature_cols))
    y_tr, y_te = train[target], test[target]

    model = HistGradientBoostingClassifier(
        max_iter=400, learning_rate=0.05, max_leaf_nodes=31,
        categorical_features="from_dtype",
        early_stopping=True, validation_fraction=0.15, random_state=42,
    )
    model.fit(X_tr, y_tr)
    pred = model.predict(X_te)

    # Baza: „ca anul trecut”; unde nu se poate calcula, clasa majoritară din train.
    majority = y_tr.mode().iat[0]
    base = test[baseline].fillna(majority)
    if target == "tinta_profit":
        base = base.astype(float)

    res = {
        "tinta": target,
        "an_test": test_year,
        "n_train": int(len(train)),
        "n_test": int(len(test)),
        "ani_train": f"{int(train['an'].min())}-{int(train['an'].max())}",
        "model": {
            "accuracy": accuracy_score(y_te, pred),
            "balanced_accuracy": balanced_accuracy_score(y_te, pred),
            "f1_macro": f1_score(y_te, pred, average="macro"),
        },
        "baza_persistenta": {
            "accuracy": accuracy_score(y_te, base),
            "balanced_accuracy": balanced_accuracy_score(y_te, base),
            "f1_macro": f1_score(y_te, base, average="macro"),
        },
        "baza_clasa_majoritara": {"accuracy": float((y_te == majority).mean())},
    }
    if target == "tinta_profit":
        proba = model.predict_proba(X_te)[:, 1]
        res["model"]["roc_auc"] = roc_auc_score(y_te, proba)

    # Aceleași metrici separat pe familie: firmele mari și cele mici se comportă
    # diferit, iar un total poate ascunde că modelul merge bine doar pe una.
    res["pe_familie"] = {}
    for fam in sorted(test["familie"].dropna().unique()):
        mask = (test["familie"] == fam).to_numpy()
        part = {
            "n_test": int(mask.sum()),
            "model_balanced_accuracy": balanced_accuracy_score(y_te[mask], pred[mask]),
            "model_f1_macro": f1_score(y_te[mask], pred[mask], average="macro"),
            "persistenta_balanced_accuracy": balanced_accuracy_score(y_te[mask], base[mask]),
            "persistenta_f1_macro": f1_score(y_te[mask], base[mask], average="macro"),
        }
        if target == "tinta_profit" and y_te[mask].nunique() == 2:
            part["model_roc_auc"] = roc_auc_score(y_te[mask], proba[mask])
        res["pe_familie"][fam] = part

    sample = X_te.sample(min(len(X_te), 3000), random_state=0)
    imp = permutation_importance(model, sample, y_te.loc[sample.index], n_repeats=3,
                                 random_state=0, scoring="balanced_accuracy")
    order = np.argsort(imp.importances_mean)[::-1][:10]
    res["top_caracteristici"] = {feature_cols[i]: round(float(imp.importances_mean[i]), 4)
                                 for i in order}

    report = classification_report(y_te, pred)
    (out_dir / f"{target}_classification_report.txt").write_text(report, encoding="utf-8")
    print(f"\n=== {target} (test {test_year}) ===\n{report}")
    return res


def detect_anomalies(bal: pd.DataFrame, prof: pd.DataFrame, year: int, out_dir: Path,
                     top: int = 100) -> pd.DataFrame:
    """Top `top` bilanțuri atipice pentru fiecare familie.

    Pădurea de izolare se antrenează separat pe familie: împreună, firmele mari
    ar fi „atipice” doar pentru că sunt mari față de masa de microîntreprinderi.
    """
    parts = [detect_family_anomalies(group, year, fam, top)
             for fam, group in bal[bal["an"] == year].groupby("familie")]
    out = (pd.concat(parts, ignore_index=True)
           .merge(prof[["cui", "forma_juridica", "sector"]], on="cui", how="left"))
    out.to_csv(out_dir / f"anomalii_{year}.csv", index=False, encoding="utf-8-sig")
    return out


def detect_family_anomalies(df: pd.DataFrame, year: int, family: str, top: int) -> pd.DataFrame:
    df = df.copy()
    df["rezultat_net"] = net_profit(df)
    active_total = df["active_imobilizate"].fillna(0) + df["active_circulante"].fillna(0)

    # Verificări contabile explicite (reguli, nu ML).
    components = df[["stocuri", "creante", "casa_banci"]].fillna(0).sum(axis=1)
    df["regula_circulante_mai_mici_decat_componente"] = (
        components > df["active_circulante"].fillna(0) * 1.01 + 1000)
    df["regula_profit_si_pierdere"] = (df["profit_net"].fillna(0) > 0) & (df["pierdere_neta"].fillna(0) > 0)
    df["regula_rezultat_incoerent"] = (
        (df["venituri"] - df["cheltuieli"] - (df["profit_brut"].fillna(0) - df["pierdere_bruta"].fillna(0)))
        .abs() > 1000)
    df["regula_numerar_negativ"] = df["casa_banci"] < 0
    rules = [c for c in df.columns if c.startswith("regula_")]
    df["nr_reguli_incalcate"] = df[rules].sum(axis=1)

    X = pd.DataFrame({
        **{f"{c}_slog": slog(df[c]).fillna(0) for c in INDICATORS},
        "grad_indatorare": safe_ratio(df["datorii"], active_total).fillna(0),
        "marja_neta": safe_ratio(df["rezultat_net"], df["cifra_afaceri"]).fillna(0),
        "capitaluri_pe_active": safe_ratio(df["capitaluri"], active_total).fillna(0),
    })
    iso = IsolationForest(n_estimators=300, contamination="auto", random_state=42)
    iso.fit(X)
    df["scor_anomalie"] = -iso.score_samples(X)  # mai mare = mai atipic

    cols = ["cui", "an", "familie", "caen", "scor_anomalie", "nr_reguli_incalcate", *rules,
            "cifra_afaceri", "venituri", "cheltuieli", "rezultat_net", "datorii",
            "capitaluri", "active_circulante", "salariati"]
    print(f"\n=== Anomalii {year} {family.upper()}: {len(df)} bilanțuri, "
          f"{int((df['nr_reguli_incalcate'] > 0).sum())} încalcă cel puțin o regulă ===")
    print(df[rules].sum().to_string())
    return df[cols].sort_values("scor_anomalie", ascending=False).head(top)


def main() -> None:
    # Pe Windows, consola/redirecționarea folosește cp1252, care nu are ș/ț/ă:
    # fără asta, primul print cu diacritice (sau --help) dă UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bilanturi-dir", type=Path, default=None,
                        help="Folderul cu subfolderele *_filtered_cui (implicit: primul găsit din "
                             + ", ".join(str(p.relative_to(ROOT)) for p in BILANTURI_CANDIDATES) + ")")
    parser.add_argument("--firme", type=Path, default=None,
                        help="firme.csv sau firme.zip (implicit: primul găsit din "
                             + ", ".join(str(p.relative_to(ROOT)) for p in FIRME_CANDIDATES) + ")")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "model")
    parser.add_argument("--test-year", type=int, default=None,
                        help="Anul de test (implicit: ultimul an disponibil)")
    parser.add_argument("--train-from", type=int, default=0,
                        help="Primul an-țintă folosit la antrenare (ex. 2015: doar după "
                             "separarea firmelor mici în WEB_UU)")
    parser.add_argument("--familii", default="bl,uu",
                        help="Familiile de bilanțuri, separate prin virgulă: bl = WEB_BL_BS_SL "
                             "(firme mijlocii/mari), uu = WEB_UU (firme mici/micro). Implicit: bl,uu")
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    families = [f.strip().lower() for f in args.familii.split(",") if f.strip()]
    if not families or any(f not in FAMILIES for f in families):
        parser.error(f"--familii: valori permise {', '.join(FAMILIES)}; primit {args.familii!r}")

    # O cale dată explicit trebuie să existe; altfel căutăm în locurile obișnuite.
    for name in ("bilanturi_dir", "firme"):
        given = getattr(args, name)
        if given is not None and not given.exists():
            parser.error(f"--{name.replace('_', '-')}: {given} nu există")
    if args.bilanturi_dir is None:
        args.bilanturi_dir = first_existing(BILANTURI_CANDIDATES)
        if args.bilanturi_dir is None:
            parser.error("nu am găsit bilanțurile; folosește --bilanturi-dir")
    if args.firme is None:
        args.firme = first_existing(FIRME_CANDIDATES)

    print(f"Încarc bilanțurile din {args.bilanturi_dir}...")
    bal = load_balances(args.bilanturi_dir, families)
    print(f"Total: {len(bal)} rânduri CUI-an, {bal['cui'].nunique()} firme")
    print(bal.groupby(["an", "familie"]).size().unstack(fill_value=0).to_string())
    prof = load_profiles(args.firme)

    pairs = build_pairs(bal, prof)
    print("\nPerechi (t-1 -> t) pe an:\n" + pairs["an"].value_counts().sort_index().to_string())
    test_year = args.test_year or int(pairs["an"].max())

    meta = {"cui", "an", "tinta_profit", "tinta_directie", "baza_profit", "baza_directie"}
    feature_cols = [c for c in pairs.columns if c not in meta]
    # O coloană fără valori (ex. `vechime` când lipsește profilul) face
    # HistGradientBoosting să cadă la binning; una constantă nu aduce nimic.
    useless = [c for c in feature_cols if pairs[c].nunique(dropna=True) <= 1]
    if useless:
        print(f"Elimin caracteristicile goale/constante: {', '.join(useless)}")
        feature_cols = [c for c in feature_cols if c not in useless]

    results = [
        train_task(pairs, "tinta_profit", "baza_profit", test_year, args.train_from, feature_cols, args.out_dir),
        train_task(pairs, "tinta_directie", "baza_directie", test_year, args.train_from, feature_cols, args.out_dir),
    ]
    detect_anomalies(bal, prof, int(bal["an"].max()), args.out_dir)

    (args.out_dir / "metrici.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False, default=float), encoding="utf-8")
    print("\n=== Rezumat ===")
    for r in results:
        m, b = r["model"], r["baza_persistenta"]
        print(f"{r['tinta']}: model bal.acc={m['balanced_accuracy']:.3f} f1={m['f1_macro']:.3f}"
              f" | persistență bal.acc={b['balanced_accuracy']:.3f} f1={b['f1_macro']:.3f}"
              f" | n_test={r['n_test']}")
        for fam, p in r["pe_familie"].items():
            print(f"    {fam.upper()}: model bal.acc={p['model_balanced_accuracy']:.3f}"
                  f" | persistență {p['persistenta_balanced_accuracy']:.3f} | n_test={p['n_test']}")
    print(f"\nRezultate salvate în {args.out_dir}")


if __name__ == "__main__":
    main()
