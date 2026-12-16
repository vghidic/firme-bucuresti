# Modele: predicție, anomalii și clustere de firme

Acest document descrie cele două scripturi de model din `src/model/`, ce fișiere
produc, cum se citesc rezultatele și cum le rulează altcineva de la zero.

| Script | Ce face | Rezultate în |
|---|---|---|
| `src/model/train_model.py` | Prezice evoluția firmei în anul următor (profit și direcția cifrei de afaceri) și caută bilanțuri atipice | `reports/model/` |
| `src/model/cluster_firme.py` | Împarte firmele în grupuri cu structură financiară asemănătoare | `reports/clustere/` |

Ambele folosesc aceleași date și aceeași încărcare a bilanțurilor
(`load_balances` din `train_model.py`).

---

## 1. Cum rulezi modelele (pentru altcineva)

### 1.1. Ce îți trebuie

| Ce | De unde | Obligatoriu? |
|---|---|---|
| Repository-ul | `git clone https://github.com/vghidic/firme-bucuresti.git` | da |
| Python 3.14 | [python.org](https://www.python.org) sau `uv python install 3.14` | da |
| Pachete: `pandas`, `numpy`, `scikit-learn` | `uv sync` (din `pyproject.toml`) sau `pip install` | da |
| Bilanțurile data.gov.ro | sunt deja în git, în `data.gov.ro_filtered_cui/` | da (vin cu repo-ul) |
| Profilul ANAF al firmelor (`firme.zip`, ~30 MB) | **nu e în git** (prea mare); se primește de la echipă, ca în `DATABASE_SETUP.md` | recomandat |

Fără `firme.zip` modelele rulează, dar fără sector, formă juridică, vechime și
rata de radiere. Scriptul afișează un avertisment `ATENȚIE: nu am găsit
firme.csv/firme.zip` și continuă.

### 1.2. Pași

1. Clonează repo-ul și intră în folder:

   ```powershell
   git clone https://github.com/vghidic/firme-bucuresti.git
   cd firme-bucuresti
   ```

2. Creează mediul și instalează pachetele. Varianta completă (tot proiectul):

   ```powershell
   uv sync
   ```

   Dacă `uv sync` nu merge (de exemplu, pachetul de scraping `stem` nu se
   instalează), ajung doar pachetele pentru modele:

   ```powershell
   uv venv --python 3.14
   uv pip install pandas numpy scikit-learn
   ```

3. Pune profilul firmelor în `dataset/firme.zip` (arhiva conține `firme.csv`).
   Scripturile îl caută automat, în ordine, în: `dataset/firme.zip`,
   `dataset/firme.csv`, `firme.zip`, `firme/firme.csv`. Altă locație se dă cu
   `--firme cale\catre\firme.zip`.

4. Rulează modelele din rădăcina proiectului:

   ```powershell
   uv run python src/model/train_model.py
   ```

   ```powershell
   uv run python src/model/cluster_firme.py
   ```

   Fiecare durează 1–3 minute. Rezultatele se suprascriu în `reports/model/`
   și `reports/clustere/`.

### 1.3. Opțiuni utile

| Opțiune | Script | Efect |
|---|---|---|
| `--familii bl` / `uu` / `bl,uu` | ambele | Doar firmele mijlocii/mari (`bl`), doar cele mici/micro (`uu`) sau ambele (implicit) |
| `--test-year 2024` | `train_model.py` | Anul pe care se testează (implicit: ultimul) |
| `--train-from 2015` | `train_model.py` | Antrenează doar pe anii-țintă de la 2015 încolo |
| `--an 2023` | `cluster_firme.py` | Anul bilanțurilor grupate (implicit: ultimul) |
| `--k 7` | `cluster_firme.py` | Număr fix de clustere (implicit: ales automat între `--k-min` și `--k-max`) |
| `--firme`, `--bilanturi-dir`, `--out-dir` | ambele | Alte locații pentru date sau rezultate |

Lista completă: `python src/model/train_model.py --help`.

---

## 2. Datele folosite

- **Bilanțuri anuale 2009–2025** (fără 2008 și 2021 pentru aceste familii), din
  două familii de raportare cu aceleași coloane:
  - `bl` = `WEB_BL_BS_SL`: până în 2014 toate firmele; din 2015 doar cele
    mijlocii și mari (~7–10 mii pe an);
  - `uu` = `WEB_UU`: din 2015 firmele mici și micro (~67–139 mii pe an).
  Într-un an, o firmă apare într-o singură familie. Scăderea de la ~71 mii
  (2014) la ~10 mii (2015) în `WEB_BL_BS_SL` vine din această separare, nu din
  lipsă de date.
- **Profilul ANAF** (`firme.csv`): formă juridică, sector, data înregistrării,
  starea (inclusiv data radierii).
- Corecții făcute la încărcare: numele coloanelor unificate între ani;
  fișierele dublate din 2012, 2014 și 2015 eliminate (69.130 de rânduri);
  antetul greșit din `WEB_UU` 2014–2015 („Pierdere bruta” etichetată „Pierdere
  neta”) corectat; doar folderele `*_filtered_cui` (firmele din București).
- Valorile sunt **nominale, în lei**, neajustate cu inflația.

---

## 3. Modelul de predicție (`train_model.py`)

### 3.1. Ce face

Pentru fiecare firmă care are bilanț în doi ani consecutivi (`t-1` și `t`),
modelul folosește **doar ce se știa la sfârșitul anului `t-1`** și prezice
două lucruri despre anul `t`:

| Țintă | Întrebare | Clase |
|---|---|---|
| `tinta_profit` | Firma va avea profit net în anul `t`? | `1.0` = profit, `0.0` = pierdere sau zero |
| `tinta_directie` | Cum se schimbă cifra de afaceri față de `t-1`? | `crestere` (> +10%), `stagnare` (±10%), `scadere` (< -10%) |

**Caracteristici folosite:** indicatorii din bilanțul `t-1` (pe scară
logaritmică), rapoarte (marja netă, gradul de îndatorare, capitaluri/active,
lichiditate, cifra de afaceri pe salariat), variațiile `t-2 → t-1`, familia
(`bl`/`uu`), diviziunea CAEN (primele 2 cifre), sectorul, forma juridică și
vechimea.

**Nu se folosesc** câmpurile ANAF care descriu starea *de azi* (plătitor TVA,
inactiv fiscal, stare): ar aduce informație din viitor.

**Algoritm:** `HistGradientBoostingClassifier` (scikit-learn), cu împărțire
temporală: antrenare pe anii-țintă 2010–2024, test pe 2025.

**Comparație obligatorie** cu două baze simple:

- *persistența* („ca anul trecut”): profit dacă a avut profit în `t-1`; aceeași
  direcție ca în `t-2 → t-1`;
- *clasa majoritară*: mereu răspunsul cel mai frecvent din antrenare.

Un model e util doar dacă bate persistența.

### 3.2. Fișierele produse (`reports/model/`)

| Fișier | Conținut |
|---|---|
| `metrici.json` | Pentru fiecare țintă: număr de exemple, anii de antrenare, metricile modelului și ale bazelor, metricile pe familie (`pe_familie`) și cele mai importante caracteristici (`top_caracteristici`) |
| `tinta_profit_classification_report.txt` | Precizie, recall, F1 pe fiecare clasă, pentru profit |
| `tinta_directie_classification_report.txt` | La fel, pentru direcția cifrei de afaceri |
| `anomalii_2025.csv` | Cele mai atipice 100 de bilanțuri din fiecare familie, în ultimul an |

### 3.3. Cum se citesc metricile

| Metrică | Înseamnă | Cum o citești |
|---|---|---|
| `accuracy` | Procentul de predicții corecte | Înșelătoare dacă o clasă domină |
| `balanced_accuracy` | Media recall-ului pe clase | Metrica principală: 0,5 = ghicit la 2 clase, 0,33 la 3 clase |
| `f1_macro` | Media F1 pe clase | Penalizează clasele ignorate |
| `roc_auc` (doar profit) | Cât de bine ordonează firmele după risc | 0,5 = la întâmplare, 1 = perfect; > 0,8 e bun |
| `precision` (în raport) | Din firmele prezise X, câte sunt X | „Când spune pierdere, cât de des are dreptate” |
| `recall` (în raport) | Din firmele care sunt X, câte au fost prinse | „Câte din firmele cu pierdere a găsit” |
| `support` (în raport) | Câte firme sunt în fiecare clasă | Mărimea clasei în anul de test |
| `top_caracteristici` | Cât scade `balanced_accuracy` dacă amesteci la întâmplare caracteristica | Mai mare = contează mai mult; nu arată direcția efectului |

**Rezultate actuale** (test 2025, ambele familii, cu profil):

| Țintă | Model | Persistență | Firme mari (`bl`) | Firme mici (`uu`) |
|---|---|---|---|---|
| Profit (bal. acc.) | 0,776 (AUC 0,858) | 0,768 | 0,788 vs 0,784 | 0,775 vs 0,766 |
| Direcție (bal. acc.) | 0,441 | 0,405 | 0,497 vs 0,436 | 0,434 vs 0,402 |

Interpretare:

- **Profitul se repetă mult** de la un an la altul, deci persistența e greu de
  bătut. Valoarea modelului e mai ales **scorul de risc** (AUC 0,86): sortezi
  firmele după probabilitatea de pierdere și te uiți la primele.
- Cea mai importantă caracteristică pentru profit e **marja netă din anul
  anterior**; pentru direcție, mărimea firmei, creșterea din anul anterior și
  domeniul CAEN.
- **Direcția cifrei de afaceri e grea**, mai ales pentru firmele mici; modelul
  câștigă 4–6 puncte față de persistență. „Stagnarea” e clasa cea mai greu de
  prins.
- Pragul de ±10% e **nominal**: în anii cu inflație mare (2022–2023), o
  „stagnare” nominală e de fapt o scădere reală.

### 3.4. Fișierul de anomalii (`anomalii_2025.csv`)

Fiecare rând e un bilanț din ultimul an. Coloane:

| Coloană | Înseamnă |
|---|---|
| `familie` | `bl` (mijlocii/mari) sau `uu` (mici/micro); anomaliile se calculează separat pe familie |
| `scor_anomalie` | Scorul Isolation Forest: mai mare = bilanț mai neobișnuit față de restul familiei |
| `regula_numerar_negativ` | Casa și conturile la bănci < 0 |
| `regula_circulante_mai_mici_decat_componente` | Stocuri + creanțe + numerar > active circulante |
| `regula_profit_si_pierdere` | Raportează și profit, și pierdere netă în același an |
| `regula_rezultat_incoerent` | Venituri − cheltuieli ≠ profit brut − pierdere brută |
| `nr_reguli_incalcate` | Câte dintre regulile de mai sus sunt încălcate |
| restul | Indicatorii bilanțului + forma juridică și sectorul din profil |

Interpretare:

- Scorul înseamnă **„neobișnuit”, nu „greșit”**. În top apar mai ales firme mari
  cu pierderi și capitaluri negative (`bl`) și holdinguri cu cifră de afaceri
  aproape zero și capital mare (`uu`, CAEN 6421).
- Regulile încălcate sunt **semnale de calitate a datelor**: o firmă cu numerar
  negativ are probabil o eroare de raportare sau o convenție contabilă
  neobișnuită.
- Folosește lista ca **punct de plecare pentru verificare manuală**, nu ca
  dovadă.

---

## 4. Clusterele de firme (`cluster_firme.py`)

### 4.1. Ce face

Împarte firmele dintr-un an (implicit ultimul) în grupuri cu **structură
financiară asemănătoare**. Nu prezice nimic; descrie ce tipuri de firme există.

1. **Pune deoparte firmele fără activitate** (cifră de afaceri și venituri
   ≤ 0). Ele formează segmentul `-1`, „fără activitate”. Altfel algoritmul ar
   folosi clustere doar ca să le separe.
2. **Calculează 11 indicatori** pentru restul firmelor:
   - mărime: cifra de afaceri, totalul activelor, numărul de salariați;
   - rentabilitate: marja netă;
   - finanțare: gradul de îndatorare (datorii/active), capitaluri proprii/active;
   - lichiditate: numerar/datorii;
   - activitate: rotația activelor (cifra de afaceri/active);
   - structura activelor: ponderea imobilizărilor, a stocurilor și a creanțelor.
3. **Aduce indicatorii pe aceeași scară** prin ranguri transformate în scoruri
   normale. Valorile egale primesc rangul mediu, ca să nu exagereze diferențe
   mici (de exemplu 0 vs 1 salariat).
4. **Rulează KMeans** și alege numărul de clustere `k` după scorul siluetă,
   dacă nu e dat cu `--k`.
5. **Verifică stabilitatea:** reface gruparea cu alte seed-uri și compară
   rezultatele (ARI).

Clusterele sunt **numerotate după mărime**: 0 e cel mai mare.

### 4.2. Fișierele produse (`reports/clustere/`)

| Fișier | Conținut |
|---|---|
| `clustere_<an>.csv` | Câte un rând pe firmă: `cui`, `familie`, `caen`, `cluster` și indicatorii de bază. Se poate lega cu orice alt tabel prin `cui` |
| `profil_clustere_<an>.csv` | Câte un rând pe cluster: număr de firme, mediane, procente, CAEN frecvente și suprareprezentate, trăsături distinctive |
| `profil_clustere_<an>.md` | Același profil, ca text lizibil |
| `meta_clustere_<an>.json` | Parametrii rulării: `k`, cum a fost ales, scorul siluetă pentru fiecare `k`, stabilitatea |

### 4.3. Cum se citesc

| Câmp | Înseamnă | Cum îl citești |
|---|---|---|
| `trasaturi_distinctive` | Cele 4 caracteristici în care clusterul diferă cel mai mult de firma tipică | Valoarea e mediana pe scara normalizată: 0 = firma tipică, +1 = o deviație standard peste. Peste ±0,5 contează |
| `caen_frecvente` | Cele mai multe firme din cluster, pe domenii | Dominat de domeniile mari (comerț), deci spune puțin despre cluster |
| `caen_suprareprezentate` | Domeniile de **x ori** mai frecvente în cluster decât în total (minim 30 de firme) | Mai util: arată ce e specific clusterului |
| `radiate_dupa_an_%` | Procentul de firme radiate după anul bilanțului | Validare externă: clusterele „sănătoase” ar trebui să se închidă mai rar. Pentru 2025 acoperă doar ~10 luni din 2026 |
| `silueta` (în `meta`) | Cât de bine separate sunt grupurile: de la −1 la 1 | Sub 0,25 înseamnă grupuri care se suprapun: firmele formează un continuum, iar clusterele sunt un rezumat, nu „specii” distincte |
| `stabilitate_ari` (în `meta`) | Cât de asemănătoare sunt grupările cu seed-uri diferite: de la 0 la 1 | Peste 0,8 = rezultatul nu depinde de noroc |

**Rezultate actuale** (bilanțuri 2025, 145.300 de firme, k = 4 ales automat,
siluetă 0,19, stabilitate 0,99). Numele sunt date de noi după profil; scriptul
nu le generează.

| Cluster | Nume propus | Firme | Profil | CAEN specifice | Radiate după 2025 |
|---|---|---|---|---|---|
| -1 | Fără activitate | 30.031 (20,7%) | Fără cifră de afaceri; 61,7% cu capitaluri negative | 03 pescuit, 35 energie, 20 chimie | **5,7%** |
| 0 | Mici, profitabile, fără datorii | 43.896 (30,2%) | CA mediană ~197 mii lei, 1 salariat, marjă 46%, 90% cu profit, îndatorare 14% | 69 contabilitate/juridic, 62 IT, 59 film | 2,5% |
| 1 | Firme operaționale mari | 29.107 (20,0%) | CA mediană ~1,6 mil. lei, 3 salariați, 21% firme mijlocii/mari, marjă 10%, 84% cu profit | 87 îngrijire rezidențială, 42 construcții civile | **0,2%** |
| 2 | Micro supraîndatorate | 22.438 (15,4%) | Active ~21 mii lei, datorii de 2,4 ori activele, 78% cu capitaluri negative, 33% cu profit | 96 servicii personale, 88 asistență socială, 49 transport | 3,3% |
| 3 | Active mari, activitate mică | 19.828 (13,6%) | Active ~319 mii lei dar CA ~95 mii, 0 salariați, imobilizări mari, 38% cu profit | 02 silvicultură, 35 energie, 64 holding/financiar, 68 imobiliare | 0,8% |

Interpretare:

- **Clusterul 0** seamănă cu profesiile liberale și serviciile intelectuale
  (IT, consultanță, contabilitate): puține active, fără datorii, marje mari.
  E tipic pentru firmele prin care o persoană își facturează munca.
- **Clusterul 1** sunt firmele „clasice”, cu angajați, comerț și construcții:
  marje mici, dar profit stabil și cele mai puține radieri.
- **Clusterul 2** sunt micro-firme finanțate din datorii (de multe ori
  împrumuturi de la asociați) în servicii personale și transport: risc
  financiar mare, dar nu neapărat faliment.
- **Clusterul 3** sunt firmele patrimoniale: imobiliare, energie, holdinguri.
  Cifra de afaceri mică față de active e normală pentru ele, nu un semnal de
  problemă.
- **Radierile** cresc de la clusterul 1 (0,2%) la cel fără activitate (5,7%),
  deci gruparea separă și riscul de închidere, deși nu a fost antrenată pe el.
- **Siluetă mică, stabilitate mare:** granițele dintre clustere sunt
  convenționale, dar se obțin aceleași grupuri la fiecare rulare.

### 4.4. Ce se mai poate face cu clusterele

- **Alt an** (`--an 2023`): rata de radiere ulterioară acoperă mai mulți ani și
  validarea devine mai solidă.
- **Mai multe clustere** (`--k 6` sau `--k 8`): grupuri mai fine. Siluetă mai
  mică, dar uneori mai ușor de interpretat.
- **Migrația între clustere:** rulezi pe doi ani și compari `cluster` pentru
  același `cui` (de exemplu, câte firme trec din „supraîndatorate” în
  „fără activitate”).
- **Caracteristică pentru modelul de predicție:** clusterul din `t-1` poate fi
  adăugat în `train_model.py`.
- **Pe sectoare ale Capitalei:** legi `clustere_<an>.csv` cu coloana `sector`
  și compari compoziția sectoarelor.

---

## 5. Reguli generale de interpretare

- **Lipsă ≠ zero.** Un bilanț lipsă nu înseamnă firmă închisă.
- **Distribuții foarte asimetrice:** folosește mediane și procente, nu medii.
  1% dintre firme fac ~70% din cifra de afaceri.
- **Valori nominale:** pentru comparații între ani, ajustează cu inflația (IPC).
- **Sediul social nu e locul activității:** firmele naționale cu sediul în
  București umflă cifrele Capitalei.
- **Starea ANAF e cea de la colectare** (octombrie 2026); nu descrie anii trecuți.
- **CAEN:** din 2025 se aplică CAEN Rev. 3. Codul din profil diferă de cel din
  bilanțul 2024 la ~34% din firme; modelele folosesc codul din bilanț.
- **Corelația nu e cauzalitate:** un cluster cu marje mari nu înseamnă că
  domeniul lui „produce” marjele.
