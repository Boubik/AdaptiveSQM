# Beta 15 · offline kandidát pro FreeBSD 15.1 amd64

Revize zdrojů `dd58ec323bfc4ddde5483a77f9dce8c572143da6`.
Správce zatím podporuje u patnáctky jen testy. Čtrnáctka může běžet dál.
Testy krátkodobě zatěžují disk a procesor. Během měření výkonu je nespouštěj.

## Kde se šetří

Po úspěšném zápisu IPFW ověří broker na stabilní WAN trasu novým nativním
čtením všech tří cílů. Při dalším čtení porovná novou rychlost vrácenou
zapisovačem s aktuálními údaji jádra. Stará reference slouží jen ke kontrole
identity pravidel, front a konfigurace. Nezíská novou dobu platnosti.
Při neplatné referenci volí broker předem plnou kontrolu. Rozpor zjištěný
během čtení nelze obejít opakováním zápisu ani změnou zdroje.

Po spárovaném zahájení intervalu mohou až tři vynucené vzorky použít čerstvou
nativní vstupní kontrolu. První dva mohou získat čítače přímo z jádra
a při zátěži použít vlastní ověřené ICMP odpovědi. Třetí měření vyžaduje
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
| 5 s | 4 | 124 | 92 |
| 22 nebo 32 s | 1 | 73 | 69 |
| 22 nebo 32 s | 3 | 109 | 87 |
| 22 nebo 32 s | 4 | 127 | 105 |

Při 5 s a třech měřeních klesly počty IPFW z 37 na 28, route z 33 na 24,
ifconfig ze 14 na 8, ping z 18 na 12 a netstat ze 4 na 2.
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
- Linux hlásil 1 875 testů, bez selhání, jeden přeskočený. Kontrola odebrání oprávnění prošla samostatně na FreeBSD.
- QEMU bez síťové karty na FreeBSD 15.1-RELEASE-p8 amd64 dokončilo 67 testů balíčku, kontrolu Capsicum, výměnu v dočasném kořeni a návrat na předchozí verzi.
- Obecná simulace nativního adaptéru proběhla za 86 400 virtuálních cyklů bez fallbacku. Vyřadila 13 přechodových vzorků. Nejde o celodenní provoz routeru. Samostatně prošlo 60 opakování syntetického zápisu a série měření.
- Při dočasné změně brány nebo chybě přenosu se v simulaci nativní adaptér obnovil. Při trvalé změně indexu nebo trvalé ztrátě nativních odpovědí se do konce scénáře neobnovil.
- V prvním porovnání s modelem spouštění procesů byl medián CPU nižší v 7 z 9 kombinací, ve druhém po vypnutí VM v 9 z 9. Při 5 s a třech vzorcích byly mediány 340,4 → 301,5 ms a 382,2 → 173,8 ms. Rozptyl je velký. Samotné testovací výpočty bez spouštění procesů byly místy dražší. Stabilně se opakovaly počty příkazů. Cíl 5 % jednoho jádra na OPNsense zůstává neověřený.
