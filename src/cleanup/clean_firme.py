"""Curata firme.csv si adauga campuri derivate (forma juridica, CAEN, sector).

Rulare (din radacina proiectului):
    python src/cleanup/clean_firme.py
    python src/cleanup/clean_firme.py --input firme.zip

Intrare: firme.csv, direct sau din arhiva firme.zip (implicit dataset/firme.zip).
Iesire:  dataset/firme_curate.csv, cu toate coloanele originale nemodificate
         plus coloanele derivate descrise in docs/curatare-firme.md.

Coloanele originale nu sunt suprascrise: fiecare valoare dedusa are coloana ei,
iar unde valoarea poate veni din mai multe surse exista o coloana *_sursa.
"""

from __future__ import annotations

import argparse
import logging
import re
import zipfile
from pathlib import Path

import pandas as pd


PROJECT_DIR = Path(__file__).resolve().parents[2]

# Forma juridica ANAF -> cod scurt.
FORMA_JURIDICA = {
    "SOCIETATE COMERCIALĂ CU RĂSPUNDERE LIMITATĂ": "SRL",
    "SOCIETATE COMERCIALĂ PE ACŢIUNI": "SA",
    "SOCIETATE COMERCIALĂ ÎN COMANDITĂ SIMPLĂ": "SCS",
    "SOCIETATE COMERCIALĂ ÎN COMANDITĂ PE ACŢIUNI": "SCA",
    "SOCIETATE COMERCIALĂ ÎN NUME COLECTIV": "SNC",
    "SOCIETATE EUROPEANĂ": "SE",
    "REGIE AUTONOMĂ": "RA",
    "ORGANIZAŢIE COOPERATISTĂ MEŞTEŞUGĂREASCĂ": "COOPERATIVA",
    "SOC. PROFES. DE AVOCAŢI CU RĂSP. LIMIT. (SPARL)": "SPARL",
    "PERSOANĂ FIZICĂ AUTORIZATĂ": "PFA",
    "INTREPRINDERE FAMILIALĂ": "IF",
    "ASOCIATIE FAMILIALĂ": "IF",
    "ÎNCHIRIERE": "ALTA",
    "ALTE FORME JURIDICE": "ALTA",
}
SOCIETATI = {"SRL", "SA", "SCS", "SCA", "SNC", "SE"}

# Ordinea conteaza: PFA/II/IF inaintea SA, pentru nume ca "POPESCU S.A.ION PFA".
FORMA_DIN_DENUMIRE = [
    ("PFA", r"PERSOAN[AĂ] FIZIC[AĂ] AUTORIZAT|\bP\.?F\.?A\b"),
    ("II", r"[IÎ]NTREPRINDERE INDIVIDUAL"),
    ("IF", r"[IÎ]NTREPRINDERE FAMILIAL"),
    ("SRL", r"\bS\.?\s?R\.?\s?L\b|R[AĂ]SPUNDERE LIMITAT"),
    ("SA", r"(?:^|[\s\"])S\.?\s?A\.?(?=$|[\s\"\-,])|\bSOCIETATE PE AC[TŢȚ]IUNI"),
    ("SNC", r"\bS\.?\s?N\.?\s?C\b"),
    ("SCS", r"\bS\.?\s?C\.?\s?S\b"),
]

# Sedii secundare (puncte de lucru, sucursale) ale unei firme deja existente.
SEDIU_SECUNDAR = r"PUNCT DE LUCRU|SEDIU SECUNDAR|\bSUCURSAL[AĂ]\b|\bFILIAL[AĂ] .*- "

# Coduri fiscale atribuite unei entitati existente pentru un scop anume:
# operatiuni intracomunitare, rambursare TVA, reprezentare fiscala a firmelor
# straine. Nu sunt firme separate.
COD_FISCAL_SPECIAL = (
    r"-\s*INTRACOMUNITAR|RAMBURSARE TVA|PRIN [IÎ]MPUTERNICIT"
    r"|REPREZENTANT FISCAL|- REPREZENTANT |PL[AĂ]TITOR DE VENIT"
)

# Organizatii recunoscute dupa denumire, cand ANAF nu da forma de organizare.
ORGANIZATII_DIN_DENUMIRE = [
    ("asociatie_proprietari", r"^\W*ASOCIA[TŢȚ]IA (?:DE )?PROPRIETARI"),
    (
        "asociatie_fundatie",
        r"^\W*(?:ASOCIA[TŢȚ]IA|FUNDA[TŢȚ]IA|CLUBUL SPORTIV|FEDERA[TŢȚ]IA"
        r"|SINDICATUL|UNIUNEA|LIGA|ORGANIZA[TŢȚ]IA)\b",
    ),
]

# Cod folosit ca valoare de umplutura (mai ales la asociatii), nu ca activitate.
CAEN_FARA_SENS = {"9999"}

ORGANIZATII = {
    "ASOCIATIE DE PROPRIETARI": "asociatie_proprietari",
    "ASOCIATIE": "asociatie_fundatie",
    "FUNDATIE": "asociatie_fundatie",
    "PERS. JUR. DE DREPT PRIVAT FARA SCOP PATRIMONIAL": "asociatie_fundatie",
    "ASOCIATIE FARA PERSONALITATE JURIDICA": "asociatie_fundatie",
    "ALTA ASOC.SAU ENTITATE FARA PERS.JURIDICA": "asociatie_fundatie",
    "SINDICAT,FEDERATIE SINDICALA,CONFEDERATIE": "asociatie_fundatie",
}

# Sectiunile CAEN Rev.2, dupa diviziune (primele doua cifre).
# Diviziunile sunt practic aceleasi si in CAEN Rev.3, deci gruparea functioneaza
# pentru ambele revizii; literele sectiunilor Rev.3 sunt insa altele.
SECTIUNI_CAEN = [
    ("A", range(1, 4), "Agricultură, silvicultură și pescuit"),
    ("B", range(5, 10), "Industria extractivă"),
    ("C", range(10, 34), "Industria prelucrătoare"),
    ("D", range(35, 36), "Energie electrică, termică, gaze și aer condiționat"),
    ("E", range(36, 40), "Apă, salubritate, gestionarea deșeurilor"),
    ("F", range(41, 44), "Construcții"),
    ("G", range(45, 48), "Comerț cu ridicata și cu amănuntul; repararea autovehiculelor"),
    ("H", range(49, 54), "Transport și depozitare"),
    ("I", range(55, 57), "Hoteluri și restaurante"),
    ("J", range(58, 64), "Informații și comunicații"),
    ("K", range(64, 67), "Intermedieri financiare și asigurări"),
    ("L", range(68, 69), "Tranzacții imobiliare"),
    ("M", range(69, 76), "Activități profesionale, științifice și tehnice"),
    ("N", range(77, 83), "Servicii administrative și activități de servicii suport"),
    ("O", range(84, 85), "Administrație publică și apărare"),
    ("P", range(85, 86), "Învățământ"),
    ("Q", range(86, 89), "Sănătate și asistență socială"),
    ("R", range(90, 94), "Activități de spectacole, culturale și recreative"),
    ("S", range(94, 97), "Alte activități de servicii"),
    ("T", range(97, 99), "Activități ale gospodăriilor private"),
    ("U", range(99, 100), "Organizații extrateritoriale"),
]
SECTIUNE_PE_DIVIZIUNE = {
    diviziune: (litera, denumire)
    for litera, diviziuni, denumire in SECTIUNI_CAEN
    for diviziune in diviziuni
}


def read_firme(path: Path) -> pd.DataFrame:
    options = dict(dtype=str, encoding="utf-8-sig", keep_default_na=False)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive, archive.open("firme.csv") as source:
            return pd.read_csv(source, **options)
    return pd.read_csv(path, **options)


def add_missing_cuis(firme: pd.DataFrame, cui_file: Path) -> pd.DataFrame:
    """Adauga ca 'negasit' CUI-urile din lista initiala pe care ANAF nu le-a intors."""
    if not cui_file.exists():
        logging.warning("Nu exista %s; CUI-urile negasite nu sunt adaugate", cui_file)
        return firme
    cuis = pd.read_csv(cui_file, dtype=str).iloc[:, 0].str.strip().str.lstrip("0")
    missing = sorted(set(cuis) - set(firme["cui"]), key=int)
    logging.info("CUI-uri din %s absente din firme: %d", cui_file.name, len(missing))
    if not missing:
        return firme
    rows = pd.DataFrame({"cui": missing, "status_extragere": "negasit"})
    return pd.concat([firme, rows], ignore_index=True).fillna("")


def forma_juridica(firme: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    from_anaf = firme["forma_juridica"].map(FORMA_JURIDICA)
    unknown = firme["forma_juridica"].ne("") & from_anaf.isna()
    for value in sorted(firme.loc[unknown, "forma_juridica"].unique()):
        logging.warning("Forma juridica necunoscuta, tratata ca ALTA: %s", value)
    from_anaf = from_anaf.mask(unknown, "ALTA")

    name = firme["denumire"].str.upper()
    from_name = pd.Series(pd.NA, index=firme.index, dtype="object")
    for code, pattern in FORMA_DIN_DENUMIRE:
        match = name.str.contains(pattern, regex=True) & from_name.isna()
        from_name = from_name.mask(match, code)

    result = from_anaf.fillna(from_name)
    source = pd.Series("necunoscut", index=firme.index)
    source = source.mask(from_name.notna(), "denumire")
    source = source.mask(from_anaf.notna(), "anaf")
    return result, source


def tip_entitate(firme: pd.DataFrame, forma: pd.Series) -> pd.Series:
    name = firme["denumire"].str.upper()
    organizare = firme["forma_organizare"].map(ORGANIZATII)
    tip = pd.Series("alta", index=firme.index)
    tip = tip.mask(forma.isin(SOCIETATI | {"RA", "COOPERATIVA", "SPARL"}), "firma")
    for label, pattern in ORGANIZATII_DIN_DENUMIRE:
        match = name.str.contains(pattern, regex=True) & ~tip.eq("firma")
        tip = tip.mask(match & tip.eq("alta"), label)
    tip = tip.mask(organizare.notna(), organizare)
    tip = tip.mask(forma.isin({"PFA", "II", "IF"}), "pfa_ii_if")
    tip = tip.mask(name.str.contains(SEDIU_SECUNDAR, regex=True), "sediu_secundar")
    tip = tip.mask(
        name.str.contains(COD_FISCAL_SPECIAL, regex=True), "cod_fiscal_special"
    )
    return tip.mask(firme["status_extragere"].eq("negasit"), "necunoscut")


def caen(firme: pd.DataFrame) -> pd.DataFrame:
    code = firme["cod_caen"].str.strip()
    code = code.where(code.str.fullmatch(r"\d{1,4}") & code.ne("0"))
    code = code.str.zfill(4)
    division = pd.to_numeric(code.str[:2], errors="coerce")
    division = division.mask(code.isin(CAEN_FARA_SENS))
    section = division.map(SECTIUNE_PE_DIVIZIUNE)
    return pd.DataFrame({
        "cod_caen_4": code,
        "caen_diviziune": code.str[:2].mask(code.isin(CAEN_FARA_SENS)),
        "caen_sectiune": section.str[0],
        "caen_sectiune_denumire": section.str[1],
        "caen_valid": section.notna(),
    })


def stare(firme: pd.DataFrame) -> pd.DataFrame:
    parts = firme["stare_inregistrare_anaf"].str.extract(
        r"^\s*(?P<stare>.*?)\s*(?:din data\s*(?P<data>\d{2}\.\d{2}\.\d{4}))?\s*$"
    )
    data = pd.to_datetime(parts["data"], format="%d.%m.%Y", errors="coerce")
    return pd.DataFrame({
        "stare_anaf": parts["stare"].replace("", pd.NA),
        "data_stare_anaf": data.dt.strftime("%Y-%m-%d"),
    })


def an_reg_com(firme: pd.DataFrame) -> pd.Series:
    """Anul din numarul de registru: J40/123/2009 sau formatul nou J2009001234401."""
    value = firme["nr_reg_com"].str.strip()
    old = value.str.extract(r"^[A-Z]\d{1,2}/\d+/(\d{4})$")[0]
    new = value.str.extract(r"^[A-Z](\d{4})\d{6,}$")[0]
    return pd.to_numeric(old.fillna(new), errors="coerce").astype("Int64")


def clean(firme: pd.DataFrame) -> pd.DataFrame:
    result = firme.copy()

    forma, forma_sursa = forma_juridica(firme)
    result["forma_juridica_scurta"] = forma
    result["forma_juridica_sursa"] = forma_sursa
    result["tip_entitate"] = tip_entitate(firme, forma)

    result = result.join(caen(firme))
    result = result.join(stare(firme))

    registered = pd.to_datetime(firme["data_inregistrare_anaf"], errors="coerce")
    result["an_inregistrare_anaf"] = registered.dt.year.astype("Int64")
    result["an_reg_com"] = an_reg_com(firme)
    reg = firme["nr_reg_com"].str.strip()
    result["nr_reg_com_duplicat"] = reg.ne("") & reg.duplicated(keep=False)

    sector = firme["localitate"].str.extract(r"Sector\s*(\d)", expand=False)
    result["sector"] = pd.to_numeric(sector, errors="coerce").astype("Int64")
    result["in_bucuresti"] = firme["judet"].str.upper().str.contains("BUCUR")

    result["eligibil_model"] = (
        result["tip_entitate"].eq("firma")
        & result["forma_juridica_scurta"].isin(SOCIETATI)
        & result["in_bucuresti"]
    )
    return result


def summary(result: pd.DataFrame) -> None:
    def show(title: str, values: pd.Series) -> None:
        counts = values.value_counts(dropna=False)
        print(f"\n{title}")
        for value, count in counts.items():
            print(f"  {str(value):<28} {count:>8}  ({count / len(values):.1%})")

    print(f"\nRanduri: {len(result)}")
    show("forma_juridica_scurta", result["forma_juridica_scurta"])
    show("forma_juridica_sursa", result["forma_juridica_sursa"])
    show("tip_entitate", result["tip_entitate"])
    show("caen_sectiune", result["caen_sectiune"])
    show("caen_valid (doar cu cod)", result.loc[result["cod_caen_4"].notna(), "caen_valid"])
    show("stare_anaf", result["stare_anaf"])
    show("sector", result["sector"])
    show("in_bucuresti", result["in_bucuresti"])
    show("nr_reg_com_duplicat", result["nr_reg_com_duplicat"])
    show("eligibil_model", result["eligibil_model"])


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Curata firme.csv si adauga campuri derivate"
    )
    parser.add_argument(
        "--input", type=Path, default=PROJECT_DIR / "dataset" / "firme.zip",
        help="firme.csv sau o arhiva .zip care il contine",
    )
    parser.add_argument("--cui-file", type=Path, default=PROJECT_DIR / "cui.csv")
    parser.add_argument(
        "--output", type=Path, default=PROJECT_DIR / "dataset" / "firme_curate.csv"
    )
    args = parser.parse_args()

    firme = read_firme(args.input)
    logging.info("Citite %d randuri din %s", len(firme), args.input)
    firme = add_missing_cuis(firme, args.cui_file)

    result = clean(firme)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output, index=False, encoding="utf-8-sig")
    logging.info("Scris %s (%d randuri, %d coloane)", args.output, *result.shape)
    summary(result)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
