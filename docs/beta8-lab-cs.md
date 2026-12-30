# AdaptiveSQM Beta 8 · offline testy

Podepsaný archiv pro FreeBSD 15.1 amd64 vychází z revize
`a491f7c808f0f5519968d1de9c12c58f583ee231`.
Dvě sestavení se shodují bajt po bajtu. SHA-256 archivu je
`408a475142bb75d34b693feadda18d3a9f86987b2948f05da29f48cd84a2cee1`.
SHA-256 jednorázového veřejného klíče pro tento test je
`d4b790a18244094e6edf863b3d9e2b585489b88bde400587d15a25d202686968`.
Je nutné důvěřovat i samotnému checkoutu.

## Ověření bez výměny běžící sedmičky

V čistém checkoutu větve `feature/2.0-rust-beta` s oficiálním originem
spouštěj příkazy po řádcích. Při chybě zastav postup.

```tcsh
cd /root/AdaptiveSQM
git status -sb
./beta.sh update
git rev-parse HEAD
```

Porovnej revizi správce s očekávaným commitem, který se liší od revize archivu.
Další kroky používají stažené balíčky lokálně. Testy zatíží procesor a disk,
proto je odděl od měření provozu.

```tcsh
./beta.sh status
service adaptive_sqm onehealth
./beta.sh selftest8
./beta.sh test8
```

První dva výstupy porovnej při ustáleném provozu. Verze sedmičky začíná
`f7d0b716`. Status čte metriky stejnou verzí kódu jako instalovaná sedmička.
U syntetických dat sedmičky starší dekodér vracel `waiting_metrics`,
správný dekodér vrátil `ready` a při chybějícím heartbeat připravenost odmítl.
Dva příkazy měří v různém čase, přechodný rozdíl zůstává možný.

Selftest ověří oba archivy, scénáře brokeru a ruční start. Vrací
`offline=true`, `manual_start_guard=true` a `smoke=false`.
Test8 pod rootem na FreeBSD zahrnuje i worker s virtuální WAN a výměnu
7 → 8 → 7 → 8 v dočasné složce. Vyžaduj závěrečné `smoke=true`.
Žádný z těchto příkazů neaktivuje osmičku. Živý přechod vyžaduje samostatný
[postup se zálohou a ověřením obnovy při přerušení](beta7-to-beta8-cs.md).

## Ověření tras při zápisu

U sedmičky nebyly zaznamenány příčiny devíti kontrol přes CLI z dvanácti.
Jejich historický důvod nelze zpětně určit. Nový pokus se povolí jen na
aktivním izolovaném adaptéru s ověřenou identitou, dvěma nebo více předchozími
shodami a referencí mladší než 30 sekund. Pokud původní rychlá cesta ještě
není připravená nebo překročila 20 sekund, broker navíc porovná všechny tři
trasy přes CLI. Po obou čerstvých nativních kontrolách a úspěšném kvóru
lze využít toto porovnání nejvýše dvě sekundy v rámci téže změny a navazující
inicializace čítačů. Nemění se lhůty pravidelných měření.
Samotné výsledky sond se nepřenášejí. Rozpor přeruší operaci bez opakování
stejného požadavku přes jiný zdroj. Zůstávají vnější kontroly CLI, identita
shaperu, čtení IPFW před i po zápisu a ověření výsledku.

## Měření v laboratoři

`python3 -B rust/beta/compare_proofs.py` spouští stejnou syntetickou změnu
nad oběma připnutými archivy v pořadí 7, 8, 8, 7. Volba `--spawn` přidá
jeden proces /usr/bin/true na modelovaný příkaz. Používej na vývojovém stroji.
Medián CPU z deseti měření zahrnuje broker a ukončené potomky. Výsledek
závisí na hostiteli. Počty zahrnují zápis, bez následujícího cyklu měření.

| Stáří reference | Příkazy B7 | Příkazy B8 | Nativní kontroly B8 |
|---|---:|---:|---:|
| 5 s | 75 | 75 | 3 ze 3 |
| 22 s | 96 | 78 | 3 ze 3 |
| 32 s | 96 | 96 | 0 ze 3 |

Při 22 s klesl počet volání route ze 42 na 27 a ifconfig ze 14 na 11.
Ve všech scénářích zůstalo 31 příkazů ipfw a 9 pingů. Broker ukončí vlákna
sond po každé kontrole. Výpis IPFW se vždy čte a kontroluje znovu.

`python3 -B scripts/virtual_beta8_cost.py` ověřuje i 120 cyklů se simulovaným
zpožděním probuzení. V tomto scénáři se kadence změnila z 57,64 na 59,33/min.
Kompenzace zohledňuje zpoždění do 50 ms a zachovává limit předstihu 150 ms.
Při 44 simulacích bez zápisu po 450 cyklech se výsledky shodovaly se sedmičkou.
To nezaručuje stejnou kadenci ani konkrétní pokles CPU na routeru.

## Čtení diagnostiky po budoucí aktivaci

- Overview ukazuje podíl zahájených nativních kontrol, úspěchy, obnovená
  porovnání a počty důvodů CLI. Nulový počet pokusů nemá procentní podíl.
- V `interval_costs.inner_checks.cli_reasons` znamená inactive nedostupný adaptér,
  recovery obnovu, adapter nevyhovující zdroj, anchor chybějící ověřenou identitu,
  warming nedostatek shod, expired starou referenci a clock vadný čas.
- `child_group_cpu_pct` je odhad CPU ukončených potomků z rozdílu RUSAGE_CHILDREN
  po skupinách souběžných příkazů. Souběžné pingy se sečtou jednou, různé
  příkazy spadají do mixed. Může se započítat i jiný potomek ukončený ve stejném
  intervalu. Skupina se vykáže při dokončení posledního příkazu.
- `cli_wall_seconds` zahrnuje čekání a časy mohou překrývat jiné příkazy.
  Celkové CPU již obsahuje potomky. Náklady adaptéru jsou součástí nákladů brokeru.
