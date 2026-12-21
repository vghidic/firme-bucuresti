"""Predicții la nivel de CUI, cu evaluare temporală și fără informații viitoare.

Reutilizează build_pairs, make_xy, align_categories și net_profit ale echipei.
Modelele existente nu sunt persistate de train_model.py; aici se antrenează
modele noi din aceeași familie, plus două modele de regresie.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.metrics import balanced_accuracy_score, f1_score, mean_absolute_error
from threadpoolctl import threadpool_limits

from .data_loader import balances, normalize_cui
from .company_profile import get_history, print_profile, format_value
from src.model.train_model import (
    INDICATORS, PROFILE_COLUMNS, build_pairs, make_xy, align_categories, net_profit,
)

MAX_COMPANIES = 40_000
TRAIN_YEARS = 8
RANDOM_STATE = 42
META = {"cui", "an", "tinta_profit", "tinta_directie", "baza_profit", "baza_directie",
        "ca_t", "rezultat_t", "ca_p1", "rezultat_p1"}


def empty_profiles() -> pd.DataFrame:
    # ANAF curent nu este utilizat în predicții istorice. CAEN-ul vine din bilanț.
    return pd.DataFrame({col: pd.Series(dtype="float64" if col == "an_infiintare" else "object")
                         for col in PROFILE_COLUMNS})


def training_pairs(data: pd.DataFrame, cutoff: int, max_companies: int = MAX_COMPANIES) -> pd.DataFrame:
    """Construiește perechi consecutive exclusiv din bilanțuri observate până la cutoff."""
    start = cutoff - TRAIN_YEARS + 1
    window = data.loc[data["an"].between(start - 2, cutoff)]
    all_cuis = window["cui"].dropna().drop_duplicates().sort_values()
    selected = all_cuis.sample(n=min(max_companies, len(all_cuis)), random_state=RANDOM_STATE)
    sample = window.loc[window["cui"].isin(selected)].copy()
    if sample.empty:
        raise ValueError("Nu exista istoric suficient de antrenare.")
    pairs = build_pairs(sample, empty_profiles())
    pairs = pairs.loc[pairs["an"].between(start, cutoff)]
    actual = sample[["cui", "an", "cifra_afaceri"]].assign(rezultat_t=net_profit(sample))
    actual = actual.rename(columns={"cifra_afaceri": "ca_t"})
    previous = actual.rename(columns={"ca_t": "ca_p1", "rezultat_t": "rezultat_p1"}).copy()
    previous["an"] += 1
    return pairs.merge(actual, on=["cui", "an"], validate="one_to_one").merge(
        previous, on=["cui", "an"], validate="one_to_one")


def next_year_features(history: pd.DataFrame) -> pd.DataFrame:
    """Generează aceleași caracteristici ca la antrenare pentru ultimul an + 1.

    build_pairs cere un rând pentru anul-țintă. Rândul temporar are doar
    identificatorul și anul; țintele sunt NaN și nu intră în antrenare.
    """
    if history.empty:
        raise ValueError("Nu exista bilant pentru a construi predictia.")
    last_year = int(history["an"].max())
    columns = ["cui", "an", "caen", "familie", *INDICATORS]
    past = history.loc[history["an"].between(last_year - 1, last_year), columns].copy()
    placeholder = past.iloc[[-1]].copy()
    placeholder["an"] = last_year + 1
    placeholder[INDICATORS] = np.nan
    future = pd.concat([past, placeholder], ignore_index=True)
    pairs = build_pairs(future, empty_profiles())
    return pairs.loc[pairs["an"].eq(last_year + 1)].copy()


def signed_log(y):
    return np.sign(y) * np.log1p(np.abs(y))


def signed_exp(y):
    return np.sign(y) * np.expm1(np.abs(y))


def fit_model(frame: pd.DataFrame, target: str, features: list[str], regression: bool):
    X = make_xy(frame, features)
    y = frame[target]
    common = dict(max_iter=100, learning_rate=.08, max_leaf_nodes=31,
                  categorical_features="from_dtype", early_stopping=False, random_state=RANDOM_STATE)
    if regression:
        model = HistGradientBoostingRegressor(loss="absolute_error", **common)
        model.fit(X, signed_log(y))
    else:
        model = HistGradientBoostingClassifier(**common)
        model.fit(X, y)
    # Păstrăm doar schema categoriilor; nu reținem matricea mare de antrenare.
    return model, X.iloc[:0].copy()


def valid_target(pairs: pd.DataFrame, target: str, regression: bool):
    mask = pairs[target].notna()
    if regression:
        mask &= np.isfinite(pairs[target])
        if target == "ca_t":
            mask &= pairs[target].ge(0)
    return pairs.loc[mask]


def train_and_evaluate(pairs: pd.DataFrame, test_year: int, target: str, regression: bool):
    valid = valid_target(pairs, target, regression)
    train = valid.loc[valid["an"] < test_year]
    test = valid.loc[valid["an"] == test_year]
    if len(train) < 100 or len(test) < 20 or (not regression and train[target].nunique() < 2):
        raise ValueError(f"Date insuficiente pentru evaluarea tintei {target}.")
    features = [col for col in pairs.columns if col not in META and train[col].nunique(dropna=True) > 1]
    if not features:
        raise ValueError("Nu exista caracteristici variabile pentru antrenare.")
    model, schema = fit_model(train, target, features, regression)
    X_test = align_categories(schema, make_xy(test, features))
    pred = model.predict(X_test)
    if regression:
        pred = signed_exp(pred)
        if target == "ca_t":
            pred = np.maximum(0, pred)
        base_col = {"ca_t": "ca_p1", "rezultat_t": "rezultat_p1"}[target]
        base = test[base_col]
        if target == "ca_t":
            base = base.where(base.ge(0))
        keep = base.notna() & np.isfinite(base)
        metrics = {
            "mae_lei": float(mean_absolute_error(test[target], pred)),
            "n_test": len(test),
            "n_comparabil": int(keep.sum()),
            "mae_model_comparabil": float(mean_absolute_error(test.loc[keep, target], pred[keep.to_numpy()])) if keep.any() else None,
            "mae_persistenta": float(mean_absolute_error(test.loc[keep, target], base[keep])) if keep.any() else None,
        }
    else:
        if target == "tinta_profit":
            base = test["baza_profit"].where(test["rezultat_p1"].notna())
        else:
            base = test["baza_directie"]
        base = base.fillna(train[target].mode().iat[0])
        metrics = {"balanced_accuracy": float(balanced_accuracy_score(test[target], pred)),
                   "f1_macro": float(f1_score(test[target], pred, average="macro")),
                   "balanced_accuracy_persistenta": float(balanced_accuracy_score(test[target], base)),
                   "n_test": len(test)}
    metrics["n_train_evaluare"] = len(train)
    # Evaluarea de mai sus rămâne fixă. Pentru anul următor, refacem modelul
    # folosind toate perechile reale disponibile, inclusiv anul de test.
    final_model, final_schema = fit_model(valid, target, features, regression)
    return final_model, final_schema, features, metrics


@lru_cache(maxsize=1)
def train_models(cutoff: int):
    print(f"Pregatesc modelele pentru predictia anului {cutoff + 1}... "
          "Prima rulare poate dura cateva minute.")
    pairs = training_pairs(balances(), cutoff)
    years = sorted(pairs["an"].unique())
    if len(years) < 2:
        raise ValueError("Sunt necesari cel putin doi ani-tinta distincti pentru evaluarea temporala.")
    test_year = int(years[-1])
    print(f"Esantion: {len(pairs):,} perechi consecutive; test temporal: {test_year}.")
    models = {}
    errors = {}
    with threadpool_limits(limits=4):
        for target, regression in (("tinta_profit", False), ("tinta_directie", False),
                                   ("ca_t", True), ("rezultat_t", True)):
            print("Antrenez:", target, flush=True)
            try:
                models[target] = train_and_evaluate(pairs, test_year, target, regression)
            except ValueError as exc:
                errors[target] = str(exc)
    if not models:
        raise ValueError("Nicio tinta nu a putut fi antrenata: " + str(errors))
    return models, test_year, errors


def company_prediction(cui: str) -> dict:
    cui = normalize_cui(cui)
    data = get_history(cui)
    if data.empty:
        raise ValueError("Nu exista bilant pentru acest CUI; predictia nu poate fi generata.")
    cutoff = int(data["an"].max())
    if data.iloc[-1][INDICATORS].notna().sum() == 0:
        raise ValueError("Ultimul bilant nu contine indicatori financiari utilizabili.")
    future = next_year_features(data)
    if len(future) != 1:
        raise ValueError("Nu a putut fi construita o singura inregistrare pentru predictie.")
    models, test_year, errors = train_models(cutoff)
    output = {"cui": cui, "ultimul_an": cutoff, "an_predictie": cutoff + 1,
              "an_test": test_year, "predictii": {}, "erori": errors}
    for target, (model, schema, features, metrics) in models.items():
        X = align_categories(schema, make_xy(future, features))
        with threadpool_limits(limits=4):
            value = model.predict(X)[0]
            record = {"evaluare": metrics}
            if target in {"tinta_profit", "tinta_directie"}:
                probabilities = model.predict_proba(X)[0]
                record["probabilitati"] = {str(cls): float(p) for cls, p in zip(model.classes_, probabilities)}
                record["valoare"] = str(value)
                if target == "tinta_profit":
                    record["valoare"] = "DA" if float(value) == 1 else "NU"
                    idx = list(model.classes_).index(1.0)
                    record["probabilitate_profit"] = float(probabilities[idx])
            else:
                value = float(signed_exp(value))
                record["valoare_ml"] = max(0.0, value) if target == "ca_t" else value
                record["valoare"] = record["valoare_ml"]
                record["metoda"] = "HistGradientBoosting"
                last_value = data.iloc[-1]["cifra_afaceri" if target == "ca_t" else "rezultat_net"]
                if pd.notna(last_value) and np.isfinite(last_value) and (target != "ca_t" or last_value >= 0):
                    record["valoare_persistenta"] = float(last_value)
                    # Folosim persistența dacă a avut MAE mai mic pe exact același
                    # subset din anul de validare. Predicția ML rămâne vizibilă.
                    if (metrics["n_comparabil"] and
                            metrics["mae_persistenta"] < metrics["mae_model_comparabil"]):
                        record["valoare"] = float(last_value)
                        record["metoda"] = "persistenta (valoarea ultimului an)"
        output["predictii"][target] = record
    return output


def print_prediction(cui: str, include_profile: bool = True) -> dict:
    if include_profile:
        print_profile(cui)
    result = company_prediction(cui)
    print(f"\n=== PREDICTIE FINANCIARA | CUI {result['cui']} ===")
    print(f"Ultimul bilant: {result['ultimul_an']} | An prezis: {result['an_predictie']} "
          f"| Evaluare temporala: {result['an_test']}")
    if result["ultimul_an"] < int(balances()["an"].max()):
        print("Atentie: firma are un istoric mai vechi decat datasetul; predictia este pentru anul de dupa ultimul ei bilant.")
    labels = {"tinta_profit": "Profit pozitiv", "tinta_directie": "Directia cifrei de afaceri",
              "ca_t": "Cifra de afaceri estimata", "rezultat_t": "Rezultat net estimat"}
    for target, record in result["predictii"].items():
        metrics = record["evaluare"]
        if "probabilitati" in record:
            print(f"{labels[target]}: {record['valoare']}")
            if target == "tinta_profit":
                print(f"  Probabilitate estimata de profit pozitiv: {record['probabilitate_profit']:.1%}")
            else:
                print("  " + ", ".join(f"{key}={value:.1%}" for key, value in record["probabilitati"].items()))
            print(f"  Balanced accuracy: {metrics['balanced_accuracy']:.3f} | "
                  f"baseline: {metrics['balanced_accuracy_persistenta']:.3f} | "
                  f"F1 macro: {metrics['f1_macro']:.3f} | n_test={metrics['n_test']}")
        else:
            print(f"{labels[target]}: {format_value(record['valoare'], ' lei')} | metoda: {record['metoda']}")
            print(f"  Estimare ML: {format_value(record['valoare_ml'], ' lei')} | "
                  f"persistenta: {format_value(record.get('valoare_persistenta', np.nan), ' lei')}")
            print(f"  MAE model: {format_value(metrics['mae_lei'], ' lei')} | n_test={metrics['n_test']}")
            if metrics["n_comparabil"]:
                print(f"  MAE pe acelasi subset: model={format_value(metrics['mae_model_comparabil'], ' lei')}, "
                      f"persistenta={format_value(metrics['mae_persistenta'], ' lei')} "
                      f"(n={metrics['n_comparabil']})")
    for target, error in result["erori"].items():
        print(f"{labels[target]}: indisponibil ({error})")
    print("Pentru regresie, metoda de afisare este aleasa dupa MAE pe anul de validare; acesta nu este un test independent al alegerii.")
    print("Stagnare = variatie de cel mult +/-10%. Probabilitatile sunt estimari necalibrate; "
          "rezultatele sunt orientative si presupun existenta unui bilant in anul prezis.")
    return result
