# Metodologia graficelor

Acest document descrie sursa de date, criteriul de selecție și calculele
folosite de `scripts/plot_data.py`. Graficele sunt generate din tabelele
PostgreSQL; scriptul nu citește fișiere CSV ca sursă.

## 1. Datele folosite și domeniul analizei

Scriptul consultă tabelul de metadate `dataset_tables` numai pentru a găsi
tabelele al căror nume începe cu `web_bl_bs_sl` și a afla coloanele acestora.
Valorile pentru grafice sunt apoi citite direct din tabelele PostgreSQL
descoperite, folosind coloanele `cui` și `year`.

În snapshotul bazei de date folosit la redactarea acestui document, tabelele
selectate sunt:

| Tabel PostgreSQL | Ani importați | Rânduri |
| --- | --- | ---: |
| `web_bl_bs_sl_an_81b64364` | 2009–2013 | 251.885 |
| `web_bl_bs_sl_an_381ca8f0` | 2014–2015 | 82.066 |
| `web_bl_bs_sl_an` | 2016–2025 | 72.824 |

Acestea sunt variante de schemă ale familiei de fișiere
`WEB_BL_BS_SL_AN`. În funcție de structura fișierelor-sursă, unele coloane au
denumiri diferite; de exemplu, profitul net apare ca `profit_net` sau
`profitul_net`. Scriptul le mapează la aceleași câmpuri interne:

| Câmp utilizat | Coloană din tabele |
| --- | --- |
| CUI | `cui` |
| An | `year` |
| Cod CAEN | `caen` |
| Cifră de afaceri | `cifra_de_afaceri_neta` |
| Profit net | `profit_net` sau `profitul_net` |
| Pierdere netă | `pierdere_neta` |

În snapshotul menționat, setul conține **406.775 de rânduri CUI/an** pentru
**108.272 de CUI-uri**, din 2009 până în 2025; nu există rânduri pentru 2021.
Numerele și disponibilitatea anilor se pot schimba dacă baza de date este
reîncărcată sau actualizată.

### De ce doar familia `web_bl_bs_sl`

Familia `WEB_BL_BS_SL_AN` este folosită ca un punct de pornire coerent pentru
analiza bilanțurilor anuale: tabelele selectate conțin cheia CUI/an și
indicatorii necesari pentru graficele de cifră de afaceri, profit/pierdere și
CAEN. Tabelul `firme` nu este folosit, fiindcă acesta conține profilul
companiilor, nu seria anuală de bilanțuri.

Baza de date conține și alte familii, precum `web_uu`, `web_ong`, `webasig`,
`webbrok` și `web_ifn`. Unele au coloane cu nume similare, dar aparțin unor
formulare sau categorii de raportare diferite. Ele nu sunt incluse automat:
înainte de a le combina trebuie armonizate definițiile indicatorilor,
populațiile reprezentate și eventualele suprapuneri CUI/an. Prin urmare,
graficele de aici nu descriu toate înregistrările financiare din baza de date
și nici toate CUI-urile din tabelul `firme`.

Înainte de calcul, valorile financiare sunt convertite numeric. Celulele goale
și valorile nenumerice devin necunoscute, nu zero. Rândurile fără CUI sau cu an
invalid sunt ignorate, iar scriptul se oprește dacă găsește aceeași pereche
CUI/an de mai multe ori în familia selectată.

## 2. Numărul de CUI-uri cu bilanț pe an

Fișier: `plots/annual_cui_coverage.png`

Pentru fiecare an se numără CUI-urile distincte care au un rând în tabelele
selectate:

```text
număr pentru an = numărul de CUI-uri distincte cu bilanț în acel an
```

Graficul este un set de bare cu ani pe axa orizontală și număr de CUI-uri pe
axa verticală. El arată câte firme au bilanț în setul analizat pentru fiecare
an, nu câte firme există în total în `firme`.

## 3. Distribuțiile financiare anuale

Fișier: `plots/annual_financial_distributions.png`

Graficul are două panouri:

1. **Cifra de afaceri netă** — folosește valorile numerice disponibile din
   `cifra_de_afaceri_neta`.
2. **Profit net / pierdere netă** — rezultatul net este calculat pentru fiecare
   rând ca `profit_net - pierdere_neta` (sau `profitul_net - pierdere_neta`).
   Calculul se face numai dacă ambele valori sunt cunoscute.

Pentru fiecare indicator și an se calculează percentilele 10, 50 și 90 peste
rândurile CUI/an disponibile. Linia reprezintă mediana (percentila 50), iar
zona umbrită reprezintă intervalul dintre percentilele 10 și 90. Valorile sunt
în RON. Axa verticală folosește scara `symlog` cu pragul liniar de 1.000 RON,
pentru a putea afișa împreună valori foarte diferite și rezultate negative.

Valorile lipsă nu sunt completate cu zero. Pentru rezultatul net sunt omise
rândurile în care lipsește profitul sau pierderea netă.

## 4. Ponderea profitului, echilibrului și pierderii pe an

Fișier: `plots/profit_loss_share_by_year.png`

Se folosesc numai rândurile în care sunt cunoscute atât profitul net, cât și
pierderea netă. Pentru fiecare CUI/an se calculează:

```text
rezultat net = profit net - pierdere netă
```

Rândurile se clasifică astfel:

- rezultat net mai mare decât zero: **Profit net**;
- rezultat net egal cu zero: **Echilibru**;
- rezultat net mai mic decât zero: **Pierdere netă**.

În fiecare an se numără CUI-urile distincte din fiecare categorie. Ponderea
unei categorii este numărul ei împărțit la totalul CUI-urilor cu rezultat net
cunoscut în acel an, înmulțit cu 100. Graficul este o suprafață stivuită de
100%, astfel încât cele trei categorii însumează 100% pentru fiecare an.

Numitorul nu include rândurile cu profit sau pierdere lipsă și nu reprezintă
toate firmele din baza de date.

## 5. Clasamentul codurilor CAEN

Fișier: `plots/caen_ranking.png`

Graficul conține două clasamente:

- **După numărul de CUI-uri:** pentru fiecare cod CAEN se numără CUI-urile
  distincte care au acel cod în cel puțin un rând; sunt afișate primele zece.
- **După cifra de afaceri mediană:** pentru fiecare cod CAEN se calculează
  mediana cifrei de afaceri nete pentru rândurile CUI/an cu valoare cunoscută;
  sunt afișate primele zece coduri după această mediană.

Codurile goale și valoarea `0` sunt excluse. Dacă un CUI are coduri CAEN
diferite în ani diferiți, el poate apărea în mai multe coduri în primul
clasament. Al doilea clasament este calculat pe rânduri CUI/an, nu pe o singură
valoare agregată per companie, și nu aplică un prag minim al numărului de
rânduri; o mediană bazată pe puține observații trebuie interpretată cu atenție.
Graficul afișează codurile, nu denumirile activităților CAEN.

## 6. Numărul de ani disponibili per CUI

Grafic: `plots/cui_year_coverage.png`  
Listă detaliată: `plots/cui_year_coverage.csv`

Pentru fiecare CUI se numără anii distincți în care apare cel puțin un rând de
bilanț. Graficul arată distribuția acestor numărători: câte CUI-uri au date
pentru 1 an, 2 ani și așa mai departe. Nu este un grafic al valorilor
financiare.

Fișierul CSV listează fiecare CUI, anii disponibili separați prin punct și
virgulă (`ani_disponibili`) și numărul lor (`numar_ani`). Aceste rezultate
provin din tabelele PostgreSQL selectate; CSV-ul este un fișier generat pentru
consultare, nu o sursă citită de script.

## 7. Evoluția financiară pentru un CUI

Se generează opțional cu `--cui <CUI>`, de exemplu:

```powershell
uv run python scripts\plot_data.py --cui 12345678
```

Graficul individual afișează cifra de afaceri netă și rezultatul net pentru
anii în care există rânduri pentru CUI-ul respectiv. Rezultatul net folosește
aceeași formulă și aceeași condiție de completitudine ca în celelalte grafice.
Axa verticală folosește scara `symlog` cu pragul liniar de 1.000 RON. Nu se
interpolează ani lipsă și nu se înlocuiesc valorile financiare lipsă cu zero.
