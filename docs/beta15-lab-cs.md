# Beta 15 · offline kandidát pro FreeBSD 15.1 amd64

Revize zdrojů `21d64b30e76fe6422530a91bb5a19d446be319be`.
Správce zatím podporuje u patnáctky jen testy. Čtrnáctka může běžet dál.
Testy krátkodobě zatěžují disk a procesor. Během měření výkonu je nespouštěj.

## Kde se šetří

Po úspěšném zápisu IPFW ověří broker na stabilní WAN trasu novým nativním
čtením všech tří cílů. Při dalším čtení porovná novou rychlost vrácenou
zapisovačem s aktuálními údaji jádra. Stará reference slouží jen ke kontrole
identity pravidel, front a konfigurace. Nezíská novou dobu platnosti.
Při neplatné referenci volí broker předem plnou kontrolu. Rozpor zjištěný
během čtení nelze obejít opakováním zápisu ani změnou zdroje.

Po spárovaném zahájení intervalu může až šest vynucených vzorků během méně než sedmi sekund použít čerstvou
nativní vstupní kontrolu. První dva mohou získat čítače přímo z jádra
a při zátěži použít vlastní ověřené ICMP odpovědi. Třetí a šesté měření
vyžadují čítač a sondy přes CLI. Ve třetím měření broker na podporované WAN
porovná výsledek CLI se čtením čítačů z jádra před i po příkazu. Teprve při
shodě indexu a platných mezích může čtvrtý a pátý vzorek použít čerstvé
nativní čítače a ICMP. Od posledního porovnání musí uplynout méně než tři
sekundy. Nesoulad čítačů přeruší měření. Každý vzorek zachovává výstupní kontrolu shaperu
a tras přes CLI. Při chybě sond se neodesílá druhá série paketů pro stejný
vzorek. Při chybě kvóra se přeruší regulace. Ověření před zápisem, kvórum
zapisovače, zámky a obnova deníku zůstávají samostatné. Rust worker se nezměnil.

## Opakované srovnání

```sh
./beta.sh selftest15
python3 -B rust/beta/compare15.py --spawn
python3 -B rust/beta/compare15.py --six --spawn
python3 -B rust/beta/test_overview.py
python3 -B rust/beta/verify_web.py
python3 -m unittest discover -s tests
```

Srovnání používá dvě podepsané verze a stejný testovací kód. Sčítá dva
oddělené syntetické scénáře, jeden zápis a úsek měření po zápisu.
Každá kombinace probíhá čtyřikrát na verzi ve střídavém pořadí.
Stáří reference v tabulce patří ke scénáři zápisu. Úsek měření má vlastní
ověřenou WAN. Počty jsou za scénář, nikoli za minutu provozu.

| Stáří reference | Následná měření | Beta 14 | Beta 15 |
|---|---:|---:|---:|
| 5 s | 1 | 70 | 56 |
| 5 s | 3 | 106 | 74 |
| 5 s | 4 | 124 | 81 |
| 5 s | 6 | 160 | 99 |
| 22 nebo 32 s | 1 | 73 | 69 |
| 22 nebo 32 s | 3 | 109 | 87 |
| 22 nebo 32 s | 4 | 127 | 94 |
| 22 nebo 32 s | 6 | 163 | 112 |

Při 5 s a třech měřeních klesly počty IPFW z 37 na 28, route z 33 na 24,
ifconfig ze 14 na 8, ping z 18 na 12 a netstat ze 4 na 2.

Při šesti měřeních a referenci 5 s kleslo IPFW z 55 na 37 a route z 51 na 33.
První návrh Bety 15 potřeboval v tomto scénáři 128 příkazů, druhý 107.
Poslední úprava snížila počet ping z 21 na 15 a netstat z 5 na 3.
IPFW a route zůstaly proti druhému návrhu beze změny. Ne každý pokus
o zvýšení rychlosti vyžaduje šest vzorků.

Samostatný test potvrzení vyšší rychlosti (`test_beta15.Confirmation`) porovnává
plné kontroly s aktivním nativním adaptérem. Při shodné referenci a dostatku
čtení klesá počet příkazů z 32 na 17 (IPFW 9 → 6, route 15 → 6). Při vyčerpání
čtení se použije plná kontrola IPFW. Konečné ověření trasy, druhý snímek přes CLI,
kontrola deníku a časové limity zůstávají povinné. Změna brány ponechá značku
nepotvrzeného zvýšení v deníku. Potvrzení není zahrnuto v tabulce.

Volba `--spawn` přidává spuštění /usr/bin/true za každý příkaz. Měří cenu
testovacího kódu a spouštění procesů na vývojovém systému. Skutečná cena
čtení IPFW, tras, ICMP a ověřování na OPNsense závisí na routeru a zátěži.

## Ověření a následné měření

Na samostatném FreeBSD přidá `./beta.sh test15` kontrolu izolace a výměnu
14 → 15 → 14 → 15 v dočasném kořeni bez spuštění služby.
Před živým přechodem je potřeba ověřit stav čtrnáctky a připravit správce
výměny se zálohou a návratem.

Pro pozdější srovnání použij stejný profil, stejný server a podobnou
zátěž. Srovnávej okna se stejným počtem zápisů. Monitor uvádí
`interval_costs.ipfw_route_per_minute`, `ipfw_route_child_cpu_pct` a
`broker_with_children_ms_per_sample`. Skupinový údaj vynechává smíšené
procesy. V Overview je CPU potomků za relaci a čas CPU na vzorek za
poslední úplné okno. Čas CPU není latence sítě.

## Záznam ověření

- Dvě sestavení měla shodný SHA-256. Nesprávný klíč i pozměněný archiv byly odmítnuty.
- Při změně indexu během třetího vzorku selhalo porovnání čítačů. Simulace zachytila i změnu trasy ve čtvrtém až šestém vzorku a ztrátu kvóra ve čtvrtém či pátém. Při vypršení platnosti porovnání zůstaly další sondy i čítače na CLI.
- Linux dokončil 1 885 testů bez selhání, jeden přeskočil. FreeBSD 15.1-RELEASE-p8 amd64 v QEMU bez síťové karty dokončilo 73 testů balíčku, kontrolu Capsicum, odebrání oprávnění a výměnu v dočasném kořeni 14 → 15 → 14 → 15 se zachováním ručního spouštění.
- Samostatný běh `--six --spawn` zahřeje každý proces jedním zápisem a šesti vzorky. Po 16 měřeních na verzi při stáří reference 5 s byl medián CPU včetně spuštění procesů 338,5 → 220,7 ms. Samotný testovací kód bez spouštění procesů stál 28,1 → 34,6 ms.
- V celé matici vyšel model včetně spouštění lépe v 11 z 12 scénářů. Při šesti vzorcích a 5 s byly mediány 304,9 → 168,5 ms. Rozptyl je velký. Počty příkazů se opakovaly přesně. Cíl 5 % jednoho jádra na OPNsense zůstává neověřený.
