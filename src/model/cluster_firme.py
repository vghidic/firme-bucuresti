"""Segmentarea firmelor după structura financiară (clustering).

Rulare (din rădăcina proiectului):
    python src/model/cluster_firme.py              # ultimul an, k ales automat
    python src/model/cluster_firme.py --an 2023 --k 7

Ce face:
1. Ia bilanțurile unui an (implicit ultimul) din ambele familii (WEB_BL_BS_SL +
   WEB_UU), cu aceleași funcții de încărcare ca train_model.py.
2. Pune deoparte firmele fără activitate (cifră de afaceri și venituri <= 0):
   altfel KMeans ar consuma clustere doar ca să le separe. Ele primesc
   segmentul -1, „fara_activitate”.
3. Pentru restul calculează indicatori de mărime și de structură (marjă,
   îndatorare, lichiditate, rotația activelor, structura activelor), îi aduce
   pe o scară comparabilă (ranguri -> scoruri normale, pentru că distribuțiile
   sunt foarte asimetrice) și rulează KMeans.
4. Alege k după scorul siluetă (dacă nu e dat --k) și verifică stabilitatea:
   același k cu alte seed-uri trebuie să dea aproape aceleași grupuri (ARI).
5. Scrie în reports/clustere/:
     - clustere_<an>.csv         : clusterul fiecărei firme + indicatorii de bază
     - profil_clustere_<an>.csv  : statistici pe cluster
     - profil_clustere_<an>.md   : rezumat lizibil, cu trăsăturile distinctive

Clusterele sunt descriptive: nu există „clusterul corect”. Se interpretează
după profilul median și după ce le deosebește de restul firmelor.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score

from train_model import (
    BILANTURI_CANDIDATES,
    FAMILIES,
    FIRME_CANDIDATES,
    ROOT,
    first_existing,
    load_balances,
    net_profit,
    safe_ratio,
    slog,
)

# Indicatorii folosiți la grupare, cu o descriere scurtă pentru raport.
FEATURES = {
    "marime_ca": "mărime (cifra de afaceri)",
    "marime_active": "mărime (total active)",
    "marime_salariati": "număr de salariați",
    "marja_neta": "marja netă",
    "grad_indatorare": "grad de îndatorare (datorii/active)",
    "capitaluri_pe_active": "capitaluri proprii/active",
    "lichiditate": "lichiditate (numerar/datorii)",
    "rotatia_activelor": "rotația activelor (CA/active)",
    "pondere_imobilizate": "pondere active imobilizate",
    "pondere_stocuri": "pondere stocuri",
    "pondere_creante": "pondere creanțe",
}
DORMANT = -1


def load_profile(path: Path | None) -> pd.DataFrame:
    cols = ["cui", "forma_juridica", "localitate", "data_inregistrare_anaf",
            "stare_inregistrare_anaf"]
    if path is None:
        print("ATENȚIE: nu am găsit firme.csv/firme.zip; raportul nu va avea sector, "
              "vechime și rata de radiere.")
        return pd.DataFrame(columns=["cui", "sector", "an_infiintare", "an_radiere"])
    print(f"Încarc profilul firmelor din {path}")
    prof = pd.read_csv(path, dtype=str, encoding="utf-8-sig", usecols=cols)
    prof["cui"] = prof["cui"].str.strip().str.removeprefix("RO")
    prof["sector"] = prof["localitate"].str.extract(r"Sector (\d)", expand=False).fillna("altul")
    prof["an_infiintare"] = pd.to_datetime(prof["data_inregistrare_anaf"], errors="coerce").dt.year
    prof["an_radiere"] = pd.to_numeric(
        prof["stare_inregistrare_anaf"].str.extract(r"^RADIERE din data \d{2}\.\d{2}\.(\d{4})",
                                                    expand=False))
    return prof[["cui", "sector", "an_infiintare", "an_radiere"]]


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    active = df["active_imobilizate"].fillna(0) + df["active_circulante"].fillna(0)
    # Pentru firmele mici, numărul de salariați gol înseamnă de regulă 0.
    salariati = df["salariati"].fillna(0)
    return pd.DataFrame({
        "marime_ca": slog(df["cifra_afaceri"].fillna(0)),
        "marime_active": slog(active),
        "marime_salariati": np.log1p(salariati.clip(lower=0)),
        "marja_neta": safe_ratio(df["rezultat_net"], df["cifra_afaceri"]),
        "grad_indatorare": safe_ratio(df["datorii"], active),
        "capitaluri_pe_active": safe_ratio(df["capitaluri"], active),
        "lichiditate": safe_ratio(df["casa_banci"], df["datorii"]),
        "rotatia_activelor": safe_ratio(df["cifra_afaceri"], active),
        "pondere_imobilizate": safe_ratio(df["active_imobilizate"], active),
        "pondere_stocuri": safe_ratio(df["stocuri"], active),
        "pondere_creante": safe_ratio(df["creante"], active),
    }, index=df.index)


def scale(features: pd.DataFrame) -> np.ndarray:
    """Ranguri -> scoruri normale; lipsurile devin mediana (0).

    Valorile egale primesc rangul mediu. Contează mult aici: ~46% din firmele
    mici au 0 salariați, iar rapoartele limitate la ±10 au multe valori egale
    la capete. QuantileTransformer le-ar trimite pe toate la ±5,2, ceea ce ar
    face ca un singur salariat în plus să pară o diferență uriașă.
    """
    pct = features.rank(pct=True, method="average")
    n = features.notna().sum()
    q = ((pct * n - 0.5) / n).clip(1e-4, 1 - 1e-4)
    return np.nan_to_num(norm.ppf(q.to_numpy(dtype=float)), nan=0.0)


def choose_k(X: np.ndarray, k_values: range, sample: int = 20_000) -> tuple[int, dict]:
    rng = np.random.default_rng(0)
    idx = rng.choice(len(X), size=min(sample, len(X)), replace=False)
    scores = {}
    for k in k_values:
        labels = KMeans(n_clusters=k, n_init=4, random_state=0).fit_predict(X)
        scores[k] = float(silhouette_score(X[idx], labels[idx]))
        print(f"  k={k}: siluetă={scores[k]:.3f}")
    return max(scores, key=scores.get), scores


def stability(X: np.ndarray, k: int, labels: np.ndarray, seeds=(1, 2, 3)) -> float:
    """ARI mediu între soluția finală și soluții cu alte seed-uri (1 = identic)."""
    return float(np.mean([
        adjusted_rand_score(labels, KMeans(n_clusters=k, n_init=4, random_state=s).fit_predict(X))
        for s in seeds
    ]))


def describe_clusters(df: pd.DataFrame, Z: pd.DataFrame, year: int) -> pd.DataFrame:
    overall_caen = df["caen_diviziune"].value_counts(normalize=True)
    rows = []
    for cl, g in df.groupby("cluster"):
        caen = g["caen_diviziune"].value_counts()
        lift = (caen[caen >= 30] / len(g) / overall_caen.reindex(caen[caen >= 30].index))
        row = {
            "cluster": cl,
            "nr_firme": len(g),
            "pondere_firme_%": round(len(g) / len(df) * 100, 1),
            "pondere_BL_%": round((g["familie"] == "bl").mean() * 100, 1),
            "ca_mediana": g["cifra_afaceri"].median(),
            "active_mediane": g["active_total"].median(),
            "salariati_median": g["salariati"].fillna(0).median(),
            "marja_neta_mediana_%": round(g["marja_neta"].median() * 100, 1),
            "indatorare_mediana_%": round(g["grad_indatorare"].median() * 100, 1),
            "cu_profit_%": round((g["rezultat_net"] > 0).mean() * 100, 1),
            "capitaluri_negative_%": round((g["capitaluri"] < 0).mean() * 100, 1),
            "vechime_mediana": g["vechime"].median(),
            "radiate_dupa_an_%": round((g["an_radiere"] > year).mean() * 100, 1),
            "caen_frecvente": ", ".join(f"{c} ({n / len(g) * 100:.0f}%)" for c, n in caen.head(3).items()),
            "caen_suprareprezentate": ", ".join(f"{c} (x{v:.1f})" for c, v in
                                                lift.sort_values(ascending=False).head(3).items()),
        }
        if cl != DORMANT:
            z = Z.loc[g.index].median()
            top = z.abs().sort_values(ascending=False).head(4)
            row["trasaturi_distinctive"] = "; ".join(
                f"{FEATURES[f]} {'↑' if z[f] > 0 else '↓'} ({z[f]:+.1f})" for f in top.index)
        else:
            row["trasaturi_distinctive"] = "cifră de afaceri și venituri <= 0 (pus deoparte înainte de grupare)"
        rows.append(row)
    return pd.DataFrame(rows)


def write_markdown(profile: pd.DataFrame, meta: dict, path: Path) -> None:
    def money(x: float) -> str:
        return "–" if pd.isna(x) else f"{x:,.0f}".replace(",", ".")

    def pct(x: float) -> str:
        return "–" if pd.isna(x) else f"{x}%"

    lines = [
        f"# Clustere de firme — {meta['an']}",
        "",
        f"- Firme analizate: {money(meta['nr_firme'])} ({money(meta['nr_fara_activitate'])} "
        "fără activitate, puse deoparte ca segmentul -1)",
        f"- k = {meta['k']} ({meta['k_ales']}); scor siluetă = {meta['silueta']:.3f}; "
        f"stabilitate (ARI între seed-uri) = {meta['stabilitate_ari']:.2f}",
        "- Trăsăturile distinctive sunt medianele clusterului pe scara normalizată "
        "(0 = firma tipică; ±1 = o deviație standard). „↑” înseamnă peste firma tipică.",
        "- `radiate_dupa_an` folosește starea ANAF de la colectare: pentru anii recenți "
        "acoperă doar puțini ani după bilanț.",
        "",
    ]
    for _, r in profile.iterrows():
        lines += [
            f"## Cluster {r['cluster']} — {money(r['nr_firme'])} firme ({r['pondere_firme_%']}%)",
            "",
            f"**Distinctiv:** {r['trasaturi_distinctive']}",
            "",
            "| Indicator | Valoare |",
            "|---|---|",
            f"| Cifră de afaceri mediană (lei) | {money(r['ca_mediana'])} |",
            f"| Active mediane (lei) | {money(r['active_mediane'])} |",
            f"| Salariați (median) | {r['salariati_median']:g} |",
            f"| Marjă netă mediană | {pct(r['marja_neta_mediana_%'])} |",
            f"| Grad de îndatorare median | {r['indatorare_mediana_%']}% |",
            f"| Firme cu profit | {r['cu_profit_%']}% |",
            f"| Capitaluri proprii negative | {r['capitaluri_negative_%']}% |",
            f"| Firme mijlocii/mari (BL) | {r['pondere_BL_%']}% |",
            f"| Vechime mediană (ani) | {r['vechime_mediana']:g} |",
            f"| Radiate după {meta['an']} | {r['radiate_dupa_an_%']}% |",
            f"| CAEN cele mai frecvente | {r['caen_frecvente']} |",
            f"| CAEN suprareprezentate (față de toate firmele) | {r['caen_suprareprezentate']} |",
            "",
        ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--an", type=int, default=None, help="Anul bilanțurilor (implicit: ultimul)")
    parser.add_argument("--k", type=int, default=None, help="Număr de clustere (implicit: ales după siluetă)")
    parser.add_argument("--k-min", type=int, default=4)
    parser.add_argument("--k-max", type=int, default=10)
    parser.add_argument("--familii", default="bl,uu", help="bl, uu sau bl,uu (implicit)")
    parser.add_argument("--bilanturi-dir", type=Path, default=None)
    parser.add_argument("--firme", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "clustere")
    args = parser.parse_args()

    families = [f.strip().lower() for f in args.familii.split(",") if f.strip()]
    if not families or any(f not in FAMILIES for f in families):
        parser.error(f"--familii: valori permise {', '.join(FAMILIES)}")
    for name in ("bilanturi_dir", "firme"):
        given = getattr(args, name)
        if given is not None and not given.exists():
            parser.error(f"--{name.replace('_', '-')}: {given} nu există")
    data_dir = args.bilanturi_dir or first_existing(BILANTURI_CANDIDATES)
    if data_dir is None:
        parser.error("nu am găsit bilanțurile; folosește --bilanturi-dir")
    args.out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Încarc bilanțurile din {data_dir}...")
    bal = load_balances(data_dir, families)
    year = args.an or int(bal["an"].max())
    df = bal[bal["an"] == year].copy()
    if df.empty:
        parser.error(f"nu există bilanțuri pentru anul {year}")
    prof = load_profile(args.firme or first_existing(FIRME_CANDIDATES))
    df = df.merge(prof, on="cui", how="left")
    df["rezultat_net"] = net_profit(df)
    df["active_total"] = df["active_imobilizate"].fillna(0) + df["active_circulante"].fillna(0)
    df["vechime"] = (year - df["an_infiintare"]).clip(lower=0)
    df["caen_diviziune"] = df["caen"].str[:2]

    features = build_features(df)
    df = pd.concat([df, features[["marja_neta", "grad_indatorare"]]], axis=1)
    dormant = (df["cifra_afaceri"].fillna(0) <= 0) & (df["venituri"].fillna(0) <= 0)
    df.loc[dormant, "marja_neta"] = np.nan  # fără cifră de afaceri, marja nu are sens
    active = df[~dormant]
    print(f"\nAn {year}: {len(df)} firme, {int(dormant.sum())} fără activitate puse deoparte, "
          f"{len(active)} grupate")

    X = scale(features.loc[active.index])
    if args.k:
        k, scores, how = args.k, {}, "dat cu --k"
    else:
        print(f"Aleg k între {args.k_min} și {args.k_max} după scorul siluetă:")
        k, scores = choose_k(X, range(args.k_min, args.k_max + 1))
        how = "ales automat după siluetă"
    km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(X)
    labels = km.labels_
    # Numerotăm clusterele după mărime (0 = cel mai mare), ca să fie stabile între rulări.
    order = {old: new for new, old in enumerate(pd.Series(labels).value_counts().index)}
    labels = np.vectorize(order.get)(labels)
    ari = stability(X, k, labels)
    sil = float(silhouette_score(X, labels, sample_size=min(20_000, len(X)), random_state=0))
    print(f"k={k} ({how}); siluetă={sil:.3f}; stabilitate ARI={ari:.2f}")

    df["cluster"] = DORMANT
    df.loc[active.index, "cluster"] = labels
    Z = pd.DataFrame(X, index=active.index, columns=list(FEATURES))
    profile = describe_clusters(df, Z, year)

    meta = {"an": year, "familii": families, "nr_firme": len(df),
            "nr_fara_activitate": int(dormant.sum()), "k": k, "k_ales": how,
            "silueta": sil, "stabilitate_ari": ari, "silueta_pe_k": scores}
    out_cols = ["cui", "an", "familie", "caen", "cluster", "cifra_afaceri", "active_total",
                "salariati", "rezultat_net", "marja_neta", "grad_indatorare", "capitaluri", "sector"]
    df[out_cols].to_csv(args.out_dir / f"clustere_{year}.csv", index=False, encoding="utf-8-sig")
    profile.to_csv(args.out_dir / f"profil_clustere_{year}.csv", index=False, encoding="utf-8-sig")
    write_markdown(profile, meta, args.out_dir / f"profil_clustere_{year}.md")
    (args.out_dir / f"meta_clustere_{year}.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    with pd.option_context("display.width", 250, "display.max_colwidth", 90):
        print("\n" + profile[["cluster", "nr_firme", "pondere_BL_%", "ca_mediana", "salariati_median",
                              "marja_neta_mediana_%", "cu_profit_%", "capitaluri_negative_%",
                              "radiate_dupa_an_%"]].to_string(index=False))
        print("\n" + profile[["cluster", "trasaturi_distinctive"]].to_string(index=False))
    print(f"\nRezultate salvate în {args.out_dir}")


if __name__ == "__main__":
    main()
