import pandas as pd
from .data_loader import balances, cuis
from src.model.train_model import INDICATORS


def report():
    data = balances()
    years = sorted(data['an'].unique())
    print('CUI-uri initiale:', len(cuis()))
    print('CUI-uri cu bilant:', data['cui'].nunique())
    print('Bilanturi unice:', len(data))
    print('Ani disponibili:', len(years))
    print('Ani lipsa:', sorted(set(range(2009, 2026)) - set(years)))
    print('Duplicate ramase:', data.duplicated(['cui', 'an']).sum())
    print(data.groupby('an').size().to_string())
    indicators = data[INDICATORS]
    result = pd.DataFrame({'lipsa': indicators.isna().sum(), 'procent_lipsa': indicators.isna().mean().mul(100).round(2)})
    print(result.to_string())
    return result
