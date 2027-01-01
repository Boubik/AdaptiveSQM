# Beta 15 · offline kandidát pro FreeBSD 15.1 amd64

Revize zdrojů `7b3a2c6a37c6e9309e39c8624557332d5602918f`.
Správce zatím podporuje u patnáctky jen testy. Čtrnáctka může běžet dál.
Testy krátkodobě zatěžují disk a procesor. Během měření výkonu je nespouštěj.

## Kde se šetří

Po úspěšném zápisu IPFW ověří broker na stabilní WAN trasu novým nativním
čtením všech tří cílů. Při dalším čtení porovná novou rychlost vrácenou
zapisovačem s aktuálními údaji jádra. Stará reference slouží jen ke kontrole
identity pravidel, front a konfigurace. Nezíská novou dobu platnosti.
Při neplatné referenci volí broker předem plnou kontrolu. Rozpor zjištěný
během čtení nelze obejít opakováním zápisu ani změnou zdroje.

Po spárovaném zahájení intervalu mohou až šest vynucených vzorků během méně než sedmi sekund použít čerstvou
nativní vstupní kontrolu. První dva mohou získat čítače přímo z jádra
a při zátěži použít vlastní ověřené ICMP odpovědi. Od třetího měření vyžaduje každý vzorek
nezávislý čítač a sondy přes CLI. Každé zachovává výstupní kontrolu shaperu
a tras přes CLI. Při chybě sond se neodesílá druhá série paketů pro stejný
vzorek. Při chybě kvóra se přeruší regulace. Ověření před zápisem, kvórum
zapisovače, zámky a obnova deníku zůstávají samostatné. Rust worker se nezměnil.

## Opakované srovnání

```sh
./beta.sh selftest15
python3 -B rust/beta/compare15.py --spawn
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
| 5 s | 4 | 124 | 85 |
| 5 s | 6 | 160 | 107 |
| 22 nebo 32 s | 1 | 73 | 69 |
| 22 nebo 32 s | 3 | 109 | 87 |
| 22 nebo 32 s | 4 | 127 | 98 |
| 22 nebo 32 s | 6 | 163 | 120 |

Při 5 s a třech měřeních klesly počty IPFW z 37 na 28, route z 33 na 24,
ifconfig ze 14 na 8, ping z 18 na 12 a netstat ze 4 na 2.

Při šesti měřeních a referenci 5 s kleslo IPFW z 55 na 37 a route z 51 na 33.
První návrh Bety 15 potřeboval v tomto scénáři 128 příkazů. Ne každý pokus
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
- Linux dokončil 1 881 testů bez selhání, jeden přeskočil. Kontroly Overview a webu prošly.
- FreeBSD 15.1-RELEASE-p8 amd64 v QEMU bez síťové karty dokončilo 69 testů balíčku, kontrolu Capsicum, výměnu v dočasném kořeni 14 → 15 → 14 → 15 a samostatnou kontrolu odebrání oprávnění.
- Dodatečná změna indexu v odpovědích nativní trasy ve čtvrtém, pátém a šestém měření zastavila příslušné měření. Při nulovém rozpočtu dalších čtení potřebovalo potvrzení devět příkazů IPFW.
- Model CPU včetně spouštění procesů vyšel pro Betu 15 lépe v 5 z 12 kombinací při souběhu s QEMU a v 8 z 12 po ukončení ostatních testů. V samostatném běhu při referenci 5 s a třech vzorcích byl medián 217,9 → 159,7 ms, při šesti 245,9 → 252,2 ms. Samotné výpočty testu byly rychlejší jen ve 4 z 12 kombinací. Počty příkazů se opakovaly přesně. Cíl 5 % jednoho jádra na OPNsense zůstává neověřený.
