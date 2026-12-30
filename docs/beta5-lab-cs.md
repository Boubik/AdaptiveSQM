# AdaptiveSQM Beta 5 – offline měření

Zdroj balíčku je commit `26971265c46955c434f400011dd894f63792c337` na
`feature/2.0-rust-beta`. Obě sestavení pro FreeBSD 15.1 amd64 mají SHA-256
`ed8b366dcc871f8b941c48c94f19a3851dc60c3ab7668416d7a670ad6315ef6b`.
Správce podporuje [přechod 4 ↔ 5](beta4-to-beta5-cs.md). Během měření na routeru nic neinstaluj.
Záloha RC40, ruční spouštění a původní archivy zůstávají beze změny.

## Co se změnilo

- U dlouhých výpisů IPFW se hledají úseky s výskytem `queue` nebo `pipe`.
  Po 16 takových úsecích pokračuje běžný průchod zbytkem. Ověření obou
  pravidel proti celému výpisu používá explicitní začátek řádku.
- Sloučené čtení WAN používá jednu sadu argumentů pro každé vlákno a rozhraní.
  Před každým voláním se vymažou výstupy a zneplatní adresní řádek.
  Pouze shoda čerstvého indexu a všech 17 bajtů dovolí znovu použít zpracovanou adresu.
  Každé čtení čítačů zůstává samostatné. Rozpočet kontrol a oprávnění k zápisu se nemění.
- Overview při zobrazení posledních dvou hodin přidává CPU za poslední úplný
  interval 55–75 sekund a čas jeho konce. Při chybějících nebo nesouvislých
  údajích se interval skryje. Na široké obrazovce se vedle sebe vejdou tři
  podrobné grafy. Log odlišuje poruchu z jiné relace.
- V reportu `soak.cpu_comparison` porovnává celou relaci a až 16 navazujících
  záznamů. `session_high_only` znamená, že 5 % jednoho jádra překročil pouze
  celkový průměr. `recent_high_only` označuje opačný případ. Kratší okno
  neruší výstrahu za celou relaci. Diagnostika nedává oprávnění ke změně sazeb.

## Jak srovnání zopakovat

Z kořene každé verze spusť `python3 -B /cesta/k/Betě5/scripts/virtual_beta5_cost.py`.
Skript bere moduly z pracovního adresáře. Každý výsledek je medián sedmi sérií.
V tabulce je medián z pěti spuštění pro každou verzi v promíchaném pořadí
na Linuxu, procesorový čas v µs na volání.

| Syntetický vstup | Beta 4 (2afa985) | Beta 5 (2697126) |
| --- | ---: | ---: |
| 10 dalších pravidel IPFW | 171,19 | 131,59 |
| 5 000 dalších pravidel IPFW | 7 325,68 | 1 916,57 |
| Sloučené čtení WAN bez jádra | 2,689 | 2,584 |

Otisky výstupů se shodují. U krátkého výpisu a WAN se rozsahy měření překrývají.
U 5 000 pravidel klesl medián o 74 % a všech pět běhů bylo rychlejších. Rychlost závisí na délce výpisu a počtu
nesouvisejících pravidel. Čtení WAN používá simulovaný protějšek v Pythonu.
Měření nezahrnuje čas jádra FreeBSD, spuštění procesů ani odpovědi sítě.
Nelze z něj odvodit pokles celkového CPU na OPNsense.

## Ověření a hranice

- `scripts/virtual_flow_cost.py` s přepínači `--edge-matrix` a `--load-matrix`
  dalo proti Betě 4 bajtově shodné výsledky v 44 scénářích po 450 cyklech.
  Počet externích příkazů zůstává stejný. Změny rytmu nezávislých kontrol
  v některých zkouškách zvýšily počet příkazů, proto se do sestavení nedostaly.
- `rust/replay.py` má shodných 27 scénářů a 946 událostí. Dlouhý běh
  `rust/check.py --long` zahrnuje 262 241 událostí. Simulace publikační
  vrstvy za 72 hodin zahrnuje 220 320 vzorků a 432 simulovaných obnov.
- `rust/beta/smoke.sh` v odpojeném FreeBSD 15.1-RELEASE-p8 amd64
  ověřuje izolaci Capsicum, virtuální zápisy a návrat limitů.
  `rust/beta/transaction.py --rehearse /cesta/k/AdaptiveSQM-Beta4-lab.tar.gz`
  v rozbalené Betě 5 kontroluje otisk původního archivu a výměnu souborů
  4 → 5 → 4 → 5 v dočasném kořeni. Ověřuje stejný obsah i režim souboru rc.
  Náhled zapnutí a vypnutí autostartu probíhá jen v paměti.
- Podepsaný archiv je připnutý ve správci. Osm testů `./beta.sh selftest5`
  ověřuje i výpadky během výměny, zachování nastavení a obnovu čtyřky.
  Zbývá ověřit boot v oddělené instalaci OPNsense. Pro výpadek PPPoE je potřeba
  samostatný test s konzolí. Kontroluj obnovu po návratu stejné trasy
  a odmítnutí zápisu při změně identity linky.
- Na stejném profilu porovnej klid, download, upload a oba směry současně.
  Měř CPU za stejná okna, vzorky za minutu, příkazy na vzorek, RTT,
  přechody na záložní cestu a ověřené změny limitů. Samostatně vyhodnoť
  běh po 24 a 72 hodinách. Krátký test po startu nestačí.
