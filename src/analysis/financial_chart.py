import matplotlib.pyplot as plt
from .search_firm import history
from .data_loader import normalize_cui


def chart(cui):
    cui = normalize_cui(cui)
    rows = history(cui)
    if rows.empty:
        print('Nu exista bilanturi pentru acest CUI.')
        return None
    rows = rows.set_index('an').reindex(range(int(rows.an.min()), int(rows.an.max()) + 1))
    fig, axes = plt.subplots(3, 1, figsize=(10, 8), sharex=True)
    for ax, col, label in zip(axes, ['cifra_afaceri', 'profit_net', 'pierdere_neta'], ['Cifra de afaceri', 'Profit net', 'Pierdere neta']):
        ax.plot(rows.index, rows[col], marker='o')
        ax.set_ylabel('Lei')
        ax.set_title(label)
        ax.grid(alpha=.3)
    axes[-1].set_xlabel('An')
    axes[-1].set_xticks(rows.index)
    axes[-1].tick_params(axis='x', rotation=45)
    fig.suptitle(f'Evolutie financiara — CUI {cui}')
    fig.tight_layout()
    plt.show()
    return fig
