# AdaptiveSQM Beta 11 · offline zkouška

Podepsaný balíček pro FreeBSD 15.1 amd64 slouží k ověření mimo živou
instalaci. Správce dál obsluhuje Betu 10. Pro výměnu použij [postup se zálohou a návratem na Betu 10](beta10-to-beta11-cs.md).

## Ověření přes SSH

Počkej na konec měřeného intervalu. Test krátkodobě zatíží CPU a disk.
V běžném shellu OPNsense zadávej jednotlivé řádky. Při chybě zastav.
Nejdřív ověř čistou větev `feature/2.0-rust-beta` a origin
`https://github.com/Boubik/AdaptiveSQM.git`.

```tcsh
cd /root/AdaptiveSQM
git status -sb
git remote -v
```

Jedině aktualizace checkoutu potřebuje připojení ke GitHubu.

```tcsh
./beta.sh update
git rev-parse HEAD
```

Porovnej celý HEAD s nezávisle předanou revizí správce. Při shodě pokračuj.

```tcsh
./beta.sh status
./beta.sh test11
service adaptive_sqm onehealth
./beta.sh status
```

Očekávej 8 testů výměny, 33 testů balíčku, izolovaný worker, virtuální změny rychlostí,
odmítnutí změněných souborů a zkoušku 10 → 11 → 10 → 11 v dočasné složce.
Výsledný JSON musí uvádět `offline=true`, `manual_start_guard=true` a
`smoke=true`. Příkaz `./beta.sh selftest11` vynechá část pro FreeBSD.
Před testem a po něm má zůstat nainstalovaná Beta 10
`e6406d058bee7e81fbfbcc592976f2a490b20968` se stejnou generací nastavení,
profilem a ověřenou zálohou RC40. Zdravá služba má `ready=true`.
Při chybě ulož výstup a službu kvůli testu nerestartuj.

## Ověření před zápisem

- Po 20 sekundách může průběžný režim s ověřeným adaptérem porovnat
  všechny tři trasy přes CLI s čerstvým nativním čtením při vstupu do
  transakce. Po 30 sekundách vyžaduje alespoň tři předchozí shody.
  Nové ověření platí nejvýše dvě sekundy v rámci jedné transakce.
  Neprodlužuje platnost měření ani se nepřenáší do dalšího zápisu.
- Pokud zbývají alespoň čtyři nativní čtení, broker může první snímek
  pořídit z jádra. Znovu čte pravidla, rychlosti, fronty a FQ-CoDel,
  ověřuje konfiguraci a vazbu UUID. Při neshodě operaci přeruší.
  Výstupní snímek přes CLI, kontroly kolem zápisu, kontrola tras,
  sondy a potvrzení výsledku zůstávají povinné.
- Plánovač může do přípravy vzorku započíst zpoždění probuzení do
  120 ms místo 100 ms. Celkový předstih zůstává omezený na 240 ms.
  Výpočet toku dál používá skutečný uplynulý čas.
- Overview ukazuje počet kontrol tras přes CLI, důvody a počet obnovení.
  Neúplný nebo rozporný rozpis se skryje. Údaje patří celé relaci.

## Porovnání podepsaných verzí

Na vývojovém systému spusť `python3 -B rust/beta/compare_commits.py --candidate 11 --spawn --repeat 2`.
Každý simulovaný příkaz spustí `/usr/bin/true`. Měří se čas CPU procesu
a ukončených potomků. Test nezachycuje cenu skutečného IPFW a směrování.

| Stáří ověření | Příkazy na jeden zápis B10 → B11 | ipfw | route |
|---|---:|---:|---:|
| 5 s | 54 → 51 | 22 → 19 | 15 → 15 |
| 22 s | 58 → 54 | 22 → 19 | 18 → 18 |
| 32 s | 96 → 54 | 31 → 19 | 42 → 18 |

Každá varianta dál posílá devět sond. Při zahřívání nebo obnově WAN
může plná kontrola potřebovat všech 96 příkazů. Výsledky nelze přepočítat
na CPU za minutu provozu. Pro pozdější měření použij stejný profil,
server i zátěž a porovnej intervaly s podobným provozem a stejným počtem
zápisů přes `python3 -B scripts/compare_beta_monitors.py pred.json po.json`.
Zvlášť prověř latenci, počet vzorků za minutu a zotavení po výpadku PPPoE.

## Identita balíčku

- Zdrojová revize `a30bde07888cc074758e151162623686e5e276a9`
- SHA-256 archivu `65b4e6482514f2f2c8a3b3f2af45e2f3edb1f2fa78c10c492ad92d8919ecfbf4`
- SHA-256 veřejného klíče `cf7a57905e39136cbad2a73aa82954fe17395319015d64a8005caf69cbaafe04`

Jednorázový podpis závisí na důvěryhodnosti ověřené revize správce.
