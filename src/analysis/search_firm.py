from .data_loader import balances, cuis, normalize_cui, profiles


def history(cui):
    cui = normalize_cui(cui)
    data = balances()
    return data.loc[data['cui'].eq(cui)].sort_values('an').copy()


def search(cui):
    cui = normalize_cui(cui)
    print(f'CUI: {cui} | In lista initiala: {cui in cuis()}')
    profile = profiles()
    if profile is None:
        print('Profilul ANAF complet nu este disponibil local.')
    elif cui in profile.index:
        print(profile.loc[[cui]].T.fillna('necunoscut').to_string())
    else:
        print('Profil ANAF negasit.')
    rows = history(cui)
    if rows.empty:
        print('Nu exista bilanturi pentru acest CUI in set.')
    else:
        print(rows[['an', 'familie', 'cifra_afaceri', 'profit_net', 'pierdere_neta', 'salariati']].to_string(index=False, na_rep='necunoscut'))
    return rows
