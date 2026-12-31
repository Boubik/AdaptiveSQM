# AdaptiveSQM Beta 10 · offline zkouška

Tento balíček pro FreeBSD 15.1 amd64 slouží k testování mimo živou instalaci.
Správce ponechá aktivní Betu 9 a původní zálohu RC40 beze změn.
Pro živou výměnu použij [postup se zálohou a návratem](beta9-to-beta10-cs.md).

## SSH z výchozího shellu OPNsense

Mimo noční měření ověř čistou větev `feature/2.0-rust-beta` s oficiálním
originem. Příkazy spouštěj po řádcích. Při chybě zastav.

```tcsh
cd /root/AdaptiveSQM
git status -sb
./beta.sh update
git rev-parse HEAD
```

Porovnej celý HEAD s dodanou revizí správce. Potom lze bez sítě ověřit
oba archivy a v dočasné složce pod checkoutem provést simulace.
Testy zatíží procesor a disk. Pro měření CPU použij jiný interval.

```tcsh
./beta.sh status
./beta.sh test10
service adaptive_sqm onehealth
./beta.sh status
```

Očekávej 8 testů migrace, 26 testů balíčku, izolovaný worker, virtuální WAN, odmítnutí změněných
souborů a zkoušku výměny 9 → 10 → 9 → 10. Poslední JSON musí uvádět
`offline=true`, `manual_start_guard=true` a `smoke=true`. Samotný příkaz
`./beta.sh selftest10` vynechává část pro FreeBSD a vrací `smoke=false`.
V obou výpisech statusu má zůstat Beta 9 s revizí
`9639ea7d9c300c03d48e4bfa622c035e4c7f76fe`, stejným profilem a generací.
Pro běžící službu vyžaduj `ready=true`. Test nevyžaduje restart.

## Co se mění

- Po úspěšné dodatečné kontrole před přípravou zápisu smí broker při dalším
  vstupu ve stejné transakci použít nový nativní odečet pravidel, rychlostí,
  front a FQ-CoDel. Porovná jej s ověřenou konfigurací, předchozím snímkem
  a vazbou UUID. Odečte jej z rozpočtu a rezervuje poslední čtení.
  Při neshodě operaci přeruší. Úplná výstupní kontrola CLI i čtení IPFW
  bezprostředně před a po zápisu zůstávají.
- Při obnově ověření tras může první kontrolu provést nativní adaptér.
  Zachovává nezávislé srovnání s CLI, kontrolu protistrany PPP a tři sondy.
  Po zápisu může zahájit nové období čítačů čerstvým nativním ověřením.
  Výstupní kontrola CLI a kontrola regrese čítačů zůstávají povinné.
- Kompenzace měřené přípravy vzorku roste z 200 na nejvýše 240 ms
  v průběžném režimu. Rychlost využívá skutečný uplynulý čas.
- Overview ukazuje počet a podíl příkazů ve fázích měření, změny limitu
  a nového odečtu čítačů. Jmenovatelem je součet příkazů těchto tří fází.
  Monitor přidává `interval_costs.cli_per_minute` a
  `commit_commands_per_sample_write`. Druhý údaj je poměr za interval,
  zahrnuje i nedokončené pokusy a chybí při nulovém počtu regulačních zápisů.

## Syntetické porovnání

Na vývojovém systému spusť `python3 -B rust/beta/compare_commits.py`.
Volba `--spawn` přidá /usr/bin/true za každý externí příkaz. Čas CPU
v tomto pokusu nezastupuje zatížení OPNsense.

| Stáří ověření | Příkazy při změně B9 → B10 | ipfw | route |
|---|---:|---:|---:|
| 5 s | 57 → 54 | 25 → 22 | 15 → 15 |
| 22 s | 64 → 58 | 25 → 22 | 21 → 18 |
| 32 s | 96 → 96 | 31 → 31 | 42 → 42 |

Samostatná simulace obnovení čítačů a dalšího vzorku klesla z 12 na 8
příkazů, při vynuceném plném měření ze 30 na 26. Tyto počty nelze přímo
přepočítat na úsporu za minutu skutečné regulace.

Pro dva jednotlivé JSON výstupy monitoru bez promptu použij
`python3 -B scripts/compare_beta_monitors.py pred.json po.json`.
Porovnání vyžaduje aktivní nativní adaptér bez fallbacku, Capsicum a
3 deskriptory. Odlišné počty zápisů, rozdíl délek nad 10 %, odlišná
výchozí rychlost nad 5 % nebo rozdíl provozu větší než 1 Mbit/s i 10 %
vedou k výpisu důvodů bez rozdílu metrik a návratovému kódu 2.
Použij stejný stroj, typ testu, server a profil. Všechny výsledky jsou
popisné. Zvlášť ověř latenci a dlouhodobou obnovu WAN.

## Identita

- Zdrojová revize `e6406d058bee7e81fbfbcc592976f2a490b20968`
- SHA-256 archivu `48aac0af4221c0c6c28840024427784e29b3ed82af4ec67464e4eeecd60a7b94`
- SHA-256 veřejného klíče `d06ef66f3aa9c5c099b6fdae4a40c8e3fed39f0f88310b21af56ee82b3edacf8`

Důvěra v jednorázový podpis závisí na ověření samotného checkoutu správce.
