# Beta 16 pro FreeBSD 15.1 amd64

Podepsaný offline kandidát má revizi `459371d2b833ad4bde2dda7ca9ab073ae9d61068`.
Správce umožňuje jen testy Bety 16. Instalace Bety 15 může dál běžet.
Během výkonnostního měření nespouštěj testy na stejném stroji.

## Kdy broker vynechá příkazy

Po uložení záměru do deníku a před zápisem se při stabilní WAN mohou oba
snímky mezikontroly opřít o nová čtení jádra. Broker znovu ověří pravidla,
fronty, FQ-CoDel, rychlosti a vazbu na trvalou konfiguraci. Pro druhé čtení
vyžaduje úspěšné první čtení a rezervu pro další kontroly. V této fázi tedy
oba snímky mohou sdílet stejný nativní zdroj. Samostatný výpis IPFW zůstává
při prvotním schválení, těsně před zápisem, po něm i při konečném ověření.
Při neshodě se zápis neopakuje. Po úplné kontrole tras přes CLI se před
odesláním příkazu znovu načte adresa, index rozhraní a trasy všech tří cílů.

Tento postup vyžaduje čtyři shody tras a platné kontroly adresy i shaperu.
Při obnově nebo neplatné referenci se předem zvolí úplná kontrola.
Rozpor v zahájeném čtení se nesmí překrýt opakováním z jiného zdroje.
Izolace workeru, jeho binární soubor a rozhodovací prahy se nemění.

Při ověření vazeb se vynechá tvorba seznamu pro GUI. Paměť pro nejvýše 24
řetězců uchovává pouze výsledek kontroly formátu UUID. Jedinečnost,
směry i vazby se ověřují pokaždé. Zrychlené balení úplné telemetrie
zachovává formát native_v1. Monitor přidává `interval_costs.cli_total_per_minute`
a `interval_costs.broker_process_ms_per_sample`. Druhá hodnota odděluje CPU
procesu Pythonu od času jeho potomků.

## Ověření

```sh
./beta.sh selftest16
python3 -B rust/beta/test_overview.py
python3 -B rust/beta/verify_web.py
python3 -m unittest discover -s tests
python3 -B rust/beta/compare16.py --six --spawn
python3 -B rust/beta/compare16.py --spawn
```

Na samostatném FreeBSD přidá `./beta.sh test16` zkoušku izolace a výměnu
15 → 16 → 15 → 16 v dočasném kořeni bez startu služby.

Porovnání používá kód z obou ověřených archivů, shodné syntetické vstupy
a střídavé pořadí. Tabulka sčítá jeden zápis a nezávislou simulaci následných
měření. Stáří reference patří k zápisu. Uvádí počty za scénář.

| Stáří | Vzorky | Beta 15 | Beta 16 |
|---|---:|---:|---:|
| 5 s | 1 | 56 | 49 |
| 5 s | 3 | 74 | 67 |
| 5 s | 4 | 81 | 74 |
| 5 s | 6 | 99 | 92 |
| 22 nebo 32 s | 1 | 69 | 69 |
| 22 nebo 32 s | 3 | 87 | 87 |
| 22 nebo 32 s | 4 | 94 | 94 |
| 22 nebo 32 s | 6 | 112 | 112 |

Samotný zápis při referenci 5 s vyžadoval 41 → 34 příkazů (IPFW 16 → 13,
route 12 → 9, ifconfig 4 → 3, ping 9 → 9). Samostatné potvrzení zvýšení
při platné referenci vyžadovalo 17 → 14 příkazů. Neprokázaný nárůst
ponechal značku v deníku. Potvrzení není zahrnuto v tabulce.

Volba `--spawn` přidá jedno spuštění /usr/bin/true za každý externí příkaz.
Zahrnuje přípravu testu, nezachycuje cenu systémových volání na routeru.
`median_commit_cpu_ms` měří pouze syntetickou transakci včetně práce
s dočasným deníkem, bez přípravy prostředí a emulace procesů. Volba
`--six` střídá verze po 16 bězích na verzi. V každém použije medián
šesti transakcí po zahřátí. Na OPNsense srovnávej stejně dlouhá okna
se stejným počtem zápisů, podobnou zátěží a stejným profilem.

## Záznam ověření

- Dvě sestavení měla shodný SHA-256. Nesprávný klíč i pozměněný archiv byly odmítnuty.
- Linux dokončil 1 892 testů bez selhání, jeden přeskočil. Prošly také testy Overview a kontroly webu.
- FreeBSD 15.1-RELEASE-p8 amd64 v QEMU bez síťové karty dokončilo 80 testů balíčku, kontrolu Capsicum, samostatné odebrání oprávnění a zkušební výměnu s návratem při zachování ručního spouštění.
- Při 16 opakováních činil medián CPU samotné transakce 11,30 → 11,29 ms. Rozdíl je zanedbatelný. Celý scénář s emulací spuštění procesů vyšel 191,9 → 138,5 ms, v kratším běhu stejné kombinace 217,5 → 218,4 ms. V kratším běhu vyšla pouze dvě ze čtyř kombinací se stabilní WAN lépe. Počty příkazů se opakovaly přesně.
- `python3 -B rust/beta/bench16.py` změří čtyři série na verzi ve střídavém pořadí. Medián času vlákna na kontrolu vazeb syntetického shaperu byl 41,64 → 41,30 µs, na zabalení plné nativní telemetrie 1,75 → 1,11 µs. Jde o malé části celkové práce.
- Bez živého provozu není ověřen cílový limit 5 % jednoho jádra ani četnost využití rychlejší cesty při PPPoE. Před nasazením zbývá připravit správce živého přechodu se zálohou a návratem.
