
from functools import lru_cache
import pandas as pd
from src.model.train_model import ROOT, BILANTURI_CANDIDATES, FIRME_CANDIDATES, first_existing, load_balances

@lru_cache(maxsize=1)
def balances():
    path = first_existing(BILANTURI_CANDIDATES)
    if path is None:
        raise FileNotFoundError('Directorul cu bilanturi nu exista.')
    return load_balances(path, ['bl', 'uu'])

@lru_cache(maxsize=1)
def cuis():
    return set(pd.read_csv(ROOT / 'cui.csv', dtype=str)['cui'].dropna().str.strip())

def normalize_cui(value):
    value = value.strip().upper().removeprefix('RO').strip()
    if not value.isascii() or not value.isdigit():
        raise ValueError('Introduceti un CUI numeric valid.')
    return value

@lru_cache(maxsize=1)
def profiles():
    path = first_existing([ROOT / 'dataset/firme_curate.csv', *FIRME_CANDIDATES])
    if path is None:
        return None
    return pd.read_csv(path, dtype=str, encoding='utf-8-sig').set_index('cui')
