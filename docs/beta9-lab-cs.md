# AdaptiveSQM Beta 9 pro FreeBSD 15.1 amd64

Tento postup ověřuje balíček offline při běžící osmičce. Pro živou výměnu
použij [samostatný postup se zálohou a návratem](beta8-to-beta9-cs.md).

## Ověření přes SSH

V čistém checkoutu větve `feature/2.0-rust-beta` s oficiálním HTTPS originem
spouštěj příkazy po řádcích. Při chybě zastav postup.

```tcsh
cd /root/AdaptiveSQM
git status -sb
./beta.sh update
git rev-parse HEAD
```

Porovnej celý commit správce s revizí dodanou k tomuto postupu. Samotný
balíček má jinou revizi. Další příkazy používají lokální soubory.
Spouštěj je mimo měření výkonu, protože zatíží CPU a disk.

```tcsh
./beta.sh status
./beta.sh selftest9
./beta.sh test9
service adaptive_sqm onehealth
./beta.sh status
```

Správce ověří oba podepsané archivy. Selftest spustí simulace a ověří
ruční start. Vrací `offline=true`, `manual_start_guard=true` a `smoke=false`.
Test9 navíc spustí izolovaný worker s virtuální WAN a výměnu souborů
8 → 9 → 8 → 9 v dočasné složce pod FreeBSD. Vyžaduj závěrečné `smoke=true`.
Při předchozí aktivní osmičce očekávej před i po testu
`installed=a491f7c808f0f5519968d1de9c12c58f583ee231` a `ready=true`.
Žádný z těchto příkazů službu nerestartuje ani nemění limity.

## Co se mění při regulaci

- V průběhu jedné změny limitu může broker při platné shodě tras použít na
  vstupu čerstvý nativní odečet všech tří tras a adresy spolu s výpisem
  ifconfig. Adresa, maska, protistrana a index se ověřují znovu kolem
  nezávislých sond. Na konci zůstává kompletní CLI kontrola tras a adres.
- Obě úplná čtení IPFW při získání důkazů zůstávají. Dvě další čtení
  před přípravou deníku a před zápisem mohou použít nativní pravidla a
  čerstvý dávkový odečet rychlostí, front a FQ-CoDel. Každé musí souhlasit
  s právě ověřeným CLI výsledkem a s uloženou vazbou UUID. Vyžadují
  ověřené okno mladší než 9,5 s a spotřebují po jednom odečtu z jeho
  rozpočtu. Neprodlužují platnost měření. Před a po samotném zápisu
  zůstává plný CLI odečet. Zápis samotný se nemění.
- Chybějící podmínky před kontrolou ponechají úplnou cestu CLI. Neshoda
  během čtení operaci přeruší. Vypršení času před zápisem použije původní
  ověření deníku. Návrh se automaticky neopakuje.
- V tomto režimu broker zohledňuje měřenou přípravu odečtu až do 200 ms
  a zpoždění probuzení do 100 ms. Propustnost se počítá ze skutečného
  rozdílu časů. Po změně čítačů se starý odhad nepřenáší.

## Srovnání v laboratoři

Na vývojovém stroji použij `python3 -B rust/beta/compare_commits.py --candidate 9`.
Volba `--spawn` spouští za každý příkaz /usr/bin/true. Oba stromy používají
stejnou syntetickou konfiguraci, výstupy CLI a odpovědi jádra. Měří se
CPU brokeru a ukončených potomků během jedné transakce. Následující
obnovení čítačů a další měření jsou mimo interval.

| Stáří ověření tras | Celkem B8 → B9 | IPFW | route | ifconfig | ping |
|---|---:|---:|---:|---:|---:|
| 5 s | 75 → 57 | 31 → 25 | 24 → 15 | 11 → 8 | 9 → 9 |
| 22 s | 78 → 64 | 31 → 25 | 27 → 21 | 11 → 9 | 9 → 9 |
| 32 s | 96 → 96 | 31 → 31 | 42 → 42 | 14 → 14 | 9 → 9 |

V simulaci 120 cyklů se zpožděním 75 ms nad obvyklou přípravu vyšlo
57,35 → 59,90 vzorku/min. Úspora příkazů závisí na stáří ověření,
aktivním adaptéru a zbývajícím počtu odečtů. Počet příkazů za celou minutu,
CPU na routeru a skutečnou obnovu PPPoE je potřeba ověřit samostatně.

## Diagnostika po budoucí aktivaci

V Overview rozbal Broker costs and verification. Odhady pro ipfw, route,
ifconfig, ping, netstat a smíšené skupiny jsou už zahrnuté v celkovém CPU.
Čas čekání může být delší než procesorový čas. Log File odděluje starší
chyby do rozbalovací historie jen při potvrzené jiné relaci.

V `interval_costs.commands_by_phase` znamená `poll` sběr vzorků, `commit`
transakci a `prime` nový odečet po změně. Mimo tyto úseky mohou proběhnout
další příkazy. V `inner_checks` počítá `entry_native` nativní vstupní kontroly
tras a `extra_native` dokončené doplňkové kontroly shaperu. Na starších
verzích tyto údaje chybějí. Nula při žádné změně limitu je normální.

## Identita balíčku

- Revize zdrojů `9639ea7d9c300c03d48e4bfa622c035e4c7f76fe`
- SHA-256 archivu `1fdb6f83ffe238a81d9809b2b29e1b198c5da6b4bc76e3b88ecd82f83d3ac52b`
- SHA-256 laboratorního veřejného klíče `fcf722bc45db0b2ff23d17ff12598326b3b34f83ff7fd5b0811a8173c74be55e`

Jednorázový podpis chrání ověření vůči připnutému klíči.
Důvěryhodnost checkoutu správce je nutné ověřit samostatně.
