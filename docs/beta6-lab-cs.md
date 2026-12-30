# AdaptiveSQM Beta 6 · offline kandidát

Zdroj balíčku je `985e5bdce79c78669daee002021bcef6ee338352` pro FreeBSD 15.1 amd64.
Dvě sestavení se shodují bajt po bajtu. SHA-256 archivu je
`2b087cb63f0deef375afb9f26ed094f122cb873f7204649f653f14a53ac4e31b`.
Otisk veřejného klíče pro tento jediný testovací podpis je
`5b21e87d6378a2d4ba0cf70d9ff9657684b967b8589556cb869cfacb460e8129`.
Klíč neslouží jako produkční identita. Před spuštěním je třeba důvěřovat i samotnému checkoutu.

## Rozsah

Pětku nech běžet. Správce umí šestku pouze ověřit v dočasné složce.
Výběr instalované verze, záloha RC40, nastavení i ruční spuštění zůstávají beze změny.
Po aktualizaci čistého checkoutu stačí v běžném shellu spustit
`./beta.sh selftest6` pro podpis, otisk archivu a kontrolu podmínek ručního startu.
`smoke: false` zde znamená, že se nespouštěl worker.
Na odděleném FreeBSD se dá použít `./beta.sh test6` pro test workera
a přechody 5 → 6 → 5 → 6 v dočasném kořeni. Nedává oprávnění k živé migraci.
Archiv nerozbaluj do instalace. Autostart zůstává zakázaný.

## Jedna simulovaná změna limitu

`python3 -B scripts/virtual_beta6_cost.py` srovná původní ověřování přes CLI
a zahřátý nativní adaptér na stejném brokeru. Použije syntetické výpisy PPPoE
a IPFW, dočasný deník, běžnou kontrolu oprávnění a přečtení výsledku.
V obou případech se ověřuje snížení z 200 na 195 Mbit/s.

| Příkaz | Původní postup | Beta 6 se shodou tras |
| --- | ---: | ---: |
| route | 42 | 24 |
| ifconfig | 14 | 11 |
| ipfw | 31 | 31 |
| ping | 9 | 9 |
| Celkem | 96 | 75 |

Úspora 21 volání (21,9 %) platí pro tuto transakci. Při chladném startu,
neplatné shodě nebo obnově se použije plné ověření. V 29 hraničních
a 15 zátěžových případech po 450 cyklech bez skutečných zápisů se výstup
`scripts/virtual_flow_cost.py --edge-matrix` a `--load-matrix` shodoval
s pětkou. Ve scénáři bez zápisů nečekej stejnou úsporu.

Volba `--spawn` na Linuxu spustí za každé volání jen `/usr/bin/true`.
Ve 12 střídavých kolech byl medián procesorového času včetně potomků
328,0 a 275,9 ms. To měří režii spouštění v konkrétním sandboxu.
Náklady skutečných příkazů, systémových volání adaptéru a provozu na WAN se liší.

## Ochrany a časování

- Před běžnou transakcí je potřeba alespoň trojí shoda tras a referenční kontrola
  mladší než 20 sekund. Uvnitř každého ze tří ověření zůstávají vnější kontroly
  přes CLI a dvě čtení shaperu. Mezi nimi se čerstvě kontrolují adresa včetně
  PPP protějšku, index rozhraní a všechny tři trasy před pingy i po nich.
  Jakmile rychlá kontrola začne, chyba ji ukončí bez opakování na jiném zdroji.
  Test změny trasy po přípravě deníku vyžaduje nulový počet zápisů a uzavření politiky.
- Interval se počítá od skutečného odečtu čítačů. Další čekání zohlední nejvýše
  150 ms přípravy ze stejného vzorku. Při novém počátečním odečtu se odhad nepřenáší.
  Pro 120 virtuálních odečtů s přípravou 120 ms vyšlo 53,57 a 59,94 vzorku/min.
  Při přípravě 410 ms se kompenzace nepoužije.
- Overview ukazuje počet příkazů a vzorků za stejný zaznamenaný interval jako CPU.
  Monitor měří CPU procesu brokeru zvlášť přes ps. Celkový údaj včetně potomků
  má jiné časové hranice. Hodnoty od sebe neodečítej. CPU vybraných částí adaptéru
  je součástí času brokeru.

## Co musí potvrdit oddělený test

Na identickém profilu porovnat více minut klidu, upload, download a obousměrnou
zátěž. Sledovat počet skutečných změn limitu, propustnost, RTT, vzorky za minutu,
CPU jednoho jádra včetně potomků, příkazy na vzorek, fallbacky a deník.
Cíle jsou pod 2 % v klidu, pod 5 % při zátěži a 55–60 vzorků/min.
Potom ověřit odpojení PPPoE, výměnu adresy, obnovu a návrat na předchozí verzi
s lokální konzolí. Skutečný start po restartu OPNsense vyžaduje samostatný test.
