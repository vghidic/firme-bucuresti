# Curățarea tabelului `firme`

Scriptul `src/cleanup/clean_firme.py` pornește de la `firme.csv` (profilul ANAF)
și produce `dataset/firme_curate.csv`. Toate coloanele originale rămân
neschimbate; fiecare valoare dedusă are coloana ei, ca să se poată vedea
oricând ce vine de la ANAF și ce a fost calculat.

```powershell
python src/cleanup/clean_firme.py                    # citește dataset/firme.zip
python src/cleanup/clean_firme.py --input firme.zip  # alt fișier .zip sau .csv
```

Scriptul afișează la final distribuția fiecărei coloane derivate. Cifrele din
acest document provin din rularea pe `firme.csv` cu 445.756 de rânduri
(interogare ANAF din 27.10.2026).

## 1. Ce face, pe scurt

| Pas | Ce rezolvă | Rânduri afectate |
| --- | --- | ---: |
| CUI-uri negăsite | Cele 44 de CUI-uri din `cui.csv` pe care ANAF nu le-a întors lipseau complet; acum apar cu `status_extragere = negasit`. | 44 |
| Forma juridică | `forma_juridica` lipsea la 9,9% din rânduri; este dedusă din denumire (`SRL`, `S.R.L.`, `SRL-D`, `S.A.` etc.). | 42.752 completate, 1.239 rămân necunoscute |
| Tipul entității | Separă firmele de asociații, sedii secundare și coduri fiscale speciale. | toate |
| CAEN | Cod pe 4 cifre (`111` → `0111`), diviziune, secțiune și validare. | 2.416 coduri completate cu zero |
| Starea ANAF | `INREGISTRAT din data 10.02.2012` → stare + dată separate. | toate |
| Registrul comerțului | Anul extras din ambele formate (`J40/123/2009` și `J2009001234401`). | 344.065 cu an |
| Localizare | Sectorul (1–6) și indicatorul de sediu în București. | toate |

## 2. Proveniența coloanelor

**Original** = valoare primită de la ANAF, nemodificată.
**Derivat** = calculat prin reguli deterministe din coloanele originale (fără
completări manuale și fără valori generate de modele AI).

### Coloane originale (ANAF, API Plătitor TVA v9)

`cui`, `data_interogare`, `colectat_la`, `status_extragere`, `denumire`,
`nr_reg_com`, `cod_caen`, `forma_juridica`, `forma_organizare`,
`stare_inregistrare_anaf`, `data_inregistrare_anaf`, `platitor_tva`,
`tva_incasare`, `inactiv_fiscal`, `data_inactivare`, `data_reactivare`,
`adresa`, `judet`, `localitate`, `strada`, `numar`, `cod_postal`,
`detalii_adresa`.

Excepție: pentru cele 44 de rânduri adăugate, doar `cui` (din `cui.csv`) și
`status_extragere = negasit` sunt completate.

### Coloane derivate

| Coloană | Din | Regula |
| --- | --- | --- |
| `forma_juridica_scurta` | `forma_juridica`, `denumire` | Forma ANAF tradusă în cod scurt (`SRL`, `SA`, `SCS`, `SNC`, `SE`, `RA`, `COOPERATIVA`, `SPARL`, `PFA`, `IF`, `ALTA`). Dacă ANAF nu are forma, se caută în denumire, în ordinea PFA → II → IF → SRL → SA → SNC → SCS. |
| `forma_juridica_sursa` | — | `anaf`, `denumire` sau `necunoscut`: de unde vine valoarea de mai sus. |
| `tip_entitate` | `forma_juridica_scurta`, `forma_organizare`, `denumire` | `firma`, `asociatie_fundatie`, `asociatie_proprietari`, `sediu_secundar`, `cod_fiscal_special`, `pfa_ii_if`, `alta`, `necunoscut`. Vezi secțiunea 3. |
| `cod_caen_4` | `cod_caen` | Cod pe 4 cifre, cu zero în față; gol dacă lipsește sau este `0`. |
| `caen_diviziune` | `cod_caen_4` | Primele două cifre; gol pentru codul de umplutură `9999`. |
| `caen_sectiune`, `caen_sectiune_denumire` | `caen_diviziune` | Secțiunea CAEN Rev.2 (A–U) corespunzătoare diviziunii. |
| `caen_valid` | `caen_diviziune` | `False` dacă diviziunea nu există în CAEN Rev.2/Rev.3 (coduri vechi Rev.1, de ex. 67, 40, 34) sau dacă codul este `9999`. |
| `stare_anaf`, `data_stare_anaf` | `stare_inregistrare_anaf` | Textul dinaintea lui „din data” și data în format `YYYY-MM-DD`. |
| `an_inregistrare_anaf` | `data_inregistrare_anaf` | Anul. |
| `an_reg_com` | `nr_reg_com` | Anul din numărul de registru, pentru ambele formate ONRC. |
| `nr_reg_com_duplicat` | `nr_reg_com` | `True` dacă același număr apare la mai multe CUI-uri (7 numere, 14 rânduri, din transferuri). |
| `sector` | `localitate` | Cifra din „Sector N Mun. București”; gol în afara Bucureștiului. |
| `in_bucuresti` | `judet` | `True` dacă județul este Municipiul București. |
| `eligibil_model` | `tip_entitate`, `forma_juridica_scurta`, `in_bucuresti` | `True` pentru societăți (`SRL`, `SA`, `SCS`, `SCA`, `SNC`, `SE`) de tip `firma`, cu sediul în București. Este o propunere de filtru pentru model, nu o eliminare: rândurile rămân în fișier. |

## 3. Tipul entității

Regulile se aplică în ordine; o regulă ulterioară o suprascrie pe cea
anterioară.

1. `firma`: forma juridică este o societate, regie autonomă, cooperativă sau
   SPARL.
2. `asociatie_fundatie` / `asociatie_proprietari`: denumirea începe cu
   „Asociația”, „Fundația”, „Clubul sportiv”, „Federația”, „Sindicatul” etc.,
   iar entitatea nu este deja `firma`.
3. Aceleași categorii, dacă `forma_organizare` de la ANAF le indică explicit.
4. `pfa_ii_if`: persoane fizice autorizate, întreprinderi individuale sau
   familiale.
5. `sediu_secundar`: denumirea conține „punct de lucru”, „sediu secundar”,
   „sucursală”. Sunt înregistrări fiscale ale unei firme care există deja.
6. `cod_fiscal_special`: coduri pentru operațiuni intracomunitare, rambursare
   TVA, reprezentare fiscală sau „plătitor de venit”. Nici acestea nu sunt firme
   separate.
7. `necunoscut`: CUI-urile negăsite la ANAF.

| tip_entitate | Rânduri | % |
| --- | ---: | ---: |
| firma | 406.484 | 91,2% |
| asociatie_fundatie | 15.848 | 3,6% |
| sediu_secundar | 15.556 | 3,5% |
| asociatie_proprietari | 6.199 | 1,4% |
| cod_fiscal_special | 1.520 | 0,3% |
| alta | 139 | 0,0% |
| necunoscut | 44 | 0,0% |
| pfa_ii_if | 10 | 0,0% |

`eligibil_model = True` pentru 404.909 rânduri (90,8%).

Practic nu există PFA/II/IF în listă (10 rânduri), deci riscul de date
personale menționat în propunere este foarte mic.

## 4. Observații și limitări

**Lista începe din decembrie 2006.** Cel mai mic CUI din set este
20.181.866, iar niciun număr de registru nu are an mai vechi de 2007. Lista de
CUI-uri (`cui.csv`) se oprește aici, deci firmele înființate înainte de 2007
lipsesc, iar bilanțurile filtrate după această listă au aceeași limită (o
singură firmă mai veche în fiecare an). Consecințe:

- vârful din 2007 la `data_inregistrare_anaf` nu este real, ci marginea listei;
- vechimea unei firme nu poate depăși ~19 ani în acest set;
- efectul crizei din 2008 nu poate fi separat de efectul de „firmă nouă”: în
  2009 toate firmele aveau 0–2 ani, iar bilanțurile încep din 2009 (nu există
  2008).

**CAEN amestecă revizii.** Apar atât coduri Rev.2 (ex. `6201`, `7022`), cât și
coduri Rev.3, în vigoare din 2025 (ex. `6210`, `7020`), plus 213 coduri cu
diviziuni inexistente (majoritatea din vechiul CAEN Rev.1). Diviziunile (primele două cifre) sunt aproape aceleași în Rev.2 și
Rev.3, așa că `caen_diviziune` și `caen_sectiune` pot fi folosite pentru
grupare. Codurile pe 4 cifre **nu** sunt comparabile direct între revizii.
Literele secțiunilor sunt cele din Rev.2 (în Rev.3 literele diferă de la J în
sus).

**Starea ANAF este cea de azi.** `stare_anaf`, `inactiv_fiscal`,
`platitor_tva` descriu situația la data interogării (2026). Folosite ca
variabile pentru prezicerea unui an trecut, ar introduce informație din viitor.

**`data_inregistrare_anaf` nu este întotdeauna data înființării.** La 4,3% din
firmele cu an în numărul de registru, anul diferă (de obicei din cauza
transferurilor sau a reînmatriculărilor).

**Alte valori lipsă:** CAEN lipsește la 11,5% din rânduri (22,7% la firmele
radiate), `cod_postal` la 35%. 1.788 de entități au sediul în afara
Bucureștiului (majoritatea în Ilfov) sau județul necompletat; împreună cu cele
44 de CUI-uri negăsite, `in_bucuresti = False` pentru 1.832 de rânduri.

**`status_extragere`** are valoarea `gasit` pentru toate rândurile ANAF,
pentru că `firme.csv` a fost refăcut din cache; singurele valori `negasit` sunt
cele 44 de rânduri adăugate de acest script.
