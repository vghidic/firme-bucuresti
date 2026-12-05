# Metodologia graficelor

Acest document descrie sursa de date, criteriul de selecție și calculele
folosite de `scripts/plots/plot_data.py`. Graficele sunt generate din tabelele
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

La subsolul fiecărui grafic sunt afișate numele fișierelor-sursă și anii lor.
Aceste nume provin din metadatele `dataset_imports` și sunt asociate tabelelor
folosite; sunt afișate numai fișierele importate cu rânduri și anii care
contribuie la grafic. Scriptul citește în continuare valorile din PostgreSQL,
nu din fișierele-sursă.

## 2. Numărul de CUI-uri cu bilanț pe an

Fișier: `plots/web_bl_bs/annual_cui_coverage.png`

Pentru fiecare an se numără CUI-urile distincte care au un rând în tabelele
selectate:

```text
număr pentru an = numărul de CUI-uri distincte cu bilanț în acel an
```

Graficul este un set de bare cu ani pe axa orizontală și număr de CUI-uri pe
axa verticală. El arată câte firme au bilanț în setul analizat pentru fiecare
an, nu câte firme există în total în `firme`.

## 3. Distribuțiile financiare anuale

Fișier: `plots/web_bl_bs/annual_financial_distributions.png`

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

Fișier: `plots/web_bl_bs/profit_loss_share_by_year.png`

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

Fișier: `plots/web_bl_bs/caen_ranking.png`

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

- Grafic: `plots/web_bl_bs/cui_year_coverage.png`
- Listă detaliată: `plots/web_bl_bs/cui_year_coverage.csv`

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
uv run python -m scripts.plots.plot_data --cui 12345678
```

Graficul individual afișează cifra de afaceri netă și rezultatul net pentru
anii în care există rânduri pentru CUI-ul respectiv. Rezultatul net folosește
aceeași formulă și aceeași condiție de completitudine ca în celelalte grafice.
Axa verticală folosește scara `symlog` cu pragul liniar de 1.000 RON. Nu se
interpolează ani lipsă și nu se înlocuiesc valorile financiare lipsă cu zero.

## 8. Profilul firmelor din tabelul `firme`

- Script: `scripts/plots/plot_firme_profile.py`
- Tabel PostgreSQL: `firme`
- Fișier-sursă afișat: `firme.csv`, încărcat din `dataset/firme.zip`.

Tabelul `firme` descrie profilul curent al CUI-urilor, nu bilanțurile lor
anuale. Fiecare grafic numără CUI-uri din tabelul de profil; nu folosește
numele, adresele sau alte detalii individuale. Fișierul-sursă este afișat
explicit. Spre deosebire de importurile guvernamentale, încărcarea `firme.csv`
nu înregistrează numele arhivei în `dataset_imports`, de aceea acest subsol
este stabilit din modul în care funcționează loaderul.

### Forme juridice — `plots/profile/firme_legal_forms.png`

Se numără CUI-urile pentru fiecare valoare `forma_juridica`. Valorile lipsă
sunt afișate ca „Necunoscut”; primele zece categorii sunt păstrate, iar
categoriile rămase sunt cumulate în „Alte forme (cumulate)”. Graficul descrie
compoziția tabelului de profil, nu formele juridice ale tuturor firmelor din
România.

### Statut TVA și inactivitate — `plots/profile/firme_tax_status.png`

Pentru fiecare dintre `platitor_tva`, `tva_incasare` și `inactiv_fiscal`,
valorile text `true`/`false` sunt mapate la „Da”/„Nu”. Valorile lipsă sau
neinterpretate sunt afișate separat ca „Necunoscut”. Barele compară numărul
de CUI-uri, nu rate calculate pe un subset fără valori lipsă.

### CAEN și localitate — `plots/profile/firme_caen_localities.png`

Panoul CAEN numără CUI-urile distincte pentru fiecare `cod_caen`, iar panoul
localităților numără CUI-urile distincte pentru fiecare `localitate`. Sunt
afișate primele zece valori din fiecare clasament; câmpurile goale sunt
excluse. Un CUI contribuie o singură dată la fiecare valoare din clasament.

### Anul înregistrării — `plots/profile/firme_registration_years.png`

Anul este extras din primii patru digiți ai câmpului
`data_inregistrare_anaf`. Graficul numără CUI-urile pe an; valorile din care
nu poate fi extras un an sunt excluse. Acesta este un clasament al firmelor
din tabelul `firme`, nu o măsură a numărului total de înființări dintr-un an.

## 9. Familia de raportare `WEB_UU`

- Script: `scripts/plots/plot_additional_families.py`
Tabele găsite în snapshotul actual: `web_uu`, `web_uu_347f552c` și
`web_uu_an`. Sunt tratate ca variante de schemă ale aceleiași familii.
Împreună conțin **1.031.382 de rânduri CUI/an** pentru **230.997 de CUI-uri**
în snapshotul curent. Valorile se pot schimba la reîncărcarea bazei.

Tabelele sunt descoperite prin `dataset_tables`, dar sunt citite numai dacă
tabelul fizic există în schema publică și are importuri cu rânduri. Valorile
vin din PostgreSQL. Coloanele folosite sunt `cui`, `year`,
`cifra_de_afaceri_neta`, profitul din `profit_net`/`profitul_net` și pierderea
din `pierdere_neta` (sau varianta `pierdere_net` când este prezentă).
Rândurile duplicate CUI/an sau cheile invalide opresc ori sunt excluse explicit,
astfel încât aceleași raportări să nu fie numărate de două ori.

- `plots/additional/web_uu_annual_coverage.png` numără CUI-urile distincte
  pentru fiecare an de raportare.
- `plots/additional/web_uu_financial_distributions.png` arată mediana și
  percentilele 10–90 pentru cifra de afaceri netă și pentru rezultatul net
  `profit - pierdere`. Rezultatul net este calculat numai când ambele câmpuri
  sunt cunoscute.
- `plots/additional/web_uu_profit_loss_shares.png` clasifică rândurile cu
  rezultat cunoscut ca profit, echilibru sau pierdere și arată ponderea
  fiecărei categorii în totalul CUI-urilor cu rezultat cunoscut din acel an.

Graficele WEB_UU rămân separate de WEB_BL_BS_SL: asemănarea câmpurilor nu
înseamnă că aceleași CUI-uri au raportări comparabile în același an.

## 10. Familia ONG — `WEB_ONG`

- Script: `scripts/plots/plot_additional_families.py`
Tabele: variantele înregistrate cu prefixul `web_ong`, inclusiv `web_ong_an`
și variantele cu hash de schemă. În snapshotul curent, familia cuprinde
**71.525 de rânduri CUI/an** și **10.901 CUI-uri distincte**.

Coloanele realizate sunt alese din fiecare schemă după prefixele cu
`la_31_12`; coloanele de tip `prevederi` (buget/prevederi) nu sunt folosite.
Sunt folosite veniturile și cheltuielile totale, excedentul și deficitul,
precum și veniturile/cheltuielile pentru:

- activități fără scop patrimonial;
- activități cu destinație specială;
- activități economice.

Graficele sunt:

- `plots/additional/web_ong_total_income_expense.png` — medianele anuale ale
  veniturilor totale și cheltuielilor totale per CUI/an;
- `plots/additional/web_ong_activity_income_expense.png` — medianele anuale
  ale veniturilor și cheltuielilor pentru fiecare dintre cele trei tipuri de
  activitate;
- `plots/additional/web_ong_surplus_deficit_shares.png` — ponderea
  excedentului, echilibrului și deficitului.

Pentru rezultat, formula este `excedent - deficit`. Aceste două câmpuri
reprezintă alternative contabile: dacă numai unul este completat, celălalt
este tratat ca zero; dacă ambele lipsesc sau conțin valori nenumerice,
rezultatul rămâne necunoscut. Această regulă este specifică câmpurilor
excedent/deficit WEB_ONG și nu se aplică automat celorlalte familii.
Ponderea pe an folosește numai CUI-urile cu rezultat calculabil.

## 11. Familii financiare specializate

- Script: `scripts/plots/plot_additional_families.py`
- Grafice: `plots/additional/specialist_family_coverage.png` și
  `plots/additional/specialist_family_median_results.png`
- Tabel de sinteză: `plots/additional/specialist_family_median_results.csv`

Seriile includ asigurări (`webasig`), brokeri (`web_brok` și `webbrok`),
IFN (`web_ifn`), instituții de credit (`web_inst_de_credit` și
`web_instit_de_credit_an`), IP/IEME (`web_ip_ieme`), pensii (`web_pensii`) și
formularele `web_vm` și `web_vs`. În graficul de acoperire, fiecare serie
numără CUI-urile distincte raportate anual în familia respectivă.

Graficul rezultatului median păstrează separat familiile și definițiile
indicatorilor:

- când sunt disponibile profitul net și pierderea netă, rezultatul este
  `profit net - pierdere netă`, calculat numai dacă ambele sunt cunoscute;
- pentru instituțiile de credit este folosit câmpul explicit pentru
  rezultatul din operațiuni continue după impozitare;
- schemele fără un câmp de rezultat identificabil fără ambiguitate contribuie
  la acoperire, dar nu la mediana rezultatului.

Eticheta `n` de lângă fiecare punct arată numărul de valori folosite la
mediana acelui an. Unele familii au numai câteva CUI-uri, iar seriile pot
folosi indicatori diferiți; comparațiile între familii și interpretarea
valorilor extreme necesită prudență. Fișierul CSV păstrează anul, mărimea
eșantionului, mediana și definiția folosită.

## 12. Suprapuneri CUI între familiile de raportare

- Script: `scripts/analysis/analyze_cui_overlaps.py`
Sunt analizate toate familiile `web%` care au tabel fizic și importuri cu
rânduri; tabelul de profil `firme` nu este inclus. Variantele cu hash și
sufixul `_an` sunt grupate sub familia logică de bază. Variantele
`web_inst_de_credit` și `web_instit_de_credit_an` sunt grupate împreună.
Intrările de metadate fără tabel fizic sunt ignorate și raportate ca avertisment.

Fișierele CSV din `plots/overlap/` oferă:

- `family_cui_counts.csv` — CUI-uri distincte și chei CUI/an pe familie;
- `family_pairwise_overlaps.csv` — intersecția CUI, reuniunea, indicele
  Jaccard (`CUI comune / CUI în reuniune`) și numărul cheilor CUI/an identice,
  pentru fiecare pereche de familii;
- `cui_family_membership_combinations.csv` — numărul de CUI-uri pentru fiecare
  combinație exactă de familii;
- `cui_multi_family_memberships.csv` — CUI-urile care apar în cel puțin două
  familii și lista familiilor;
- `cui_year_multi_family_overlaps.csv` — CUI/an care apare în cel puțin două
  familii în același an.

Graficele corespunzătoare sunt matricea Jaccard
(`family_cui_overlap_jaccard.png`), combinațiile multi-familie
(`cui_family_membership_combinations.png`) și numărul suprapunerilor exacte
CUI/an (`family_cui_year_overlap_counts.png`). O suprapunere la nivel de CUI
nu înseamnă că există și aceeași raportare anuală; comparația CUI/an este
calculată separat.

Comparația valorilor este limitată la WEB_BL_BS_SL și WEB_UU, unde există
câmpuri comune pentru cifra de afaceri netă și rezultatul net. Valorile sunt
comparate numai pentru CUI/an identic și numai când valorile ambelor familii
sunt cunoscute. `web_bl_bs_sl_vs_web_uu_value_comparisons.csv` conține
numărul perechilor comparabile și diferențele absolute agregate, iar
graficul omonim este un grafic de dispersie. În snapshotul actual, cele două familii
au **70.818 CUI-uri comune**, dar **zero perechi CUI/an comune**; prin urmare,
nu există valori care să poată fi comparate între ele. Nu se compară numeric
familii cu indicatori sau definiții diferite.

La subsolul fiecărui grafic sunt afișate numele fișierelor-sursă care au
contribuit. Pentru familiile guvernamentale, aceste nume provin din
`dataset_imports`; fișierele CSV nu sunt citite de scripturi în timpul
generării graficelor.
