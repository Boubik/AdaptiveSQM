# Beta 14 · offline kandidát pro FreeBSD 15.1 amd64

Zdroj balíčku je `ae6508ed5c29d8d473c6c9c251288e0fc9edbb6b`.
Pro instalaci použij [postup se zálohou a návratem](beta13-to-beta14-cs.md). Aktualizace checkoutu
nemění běžící třináctku. Během měřeného intervalu nespouštěj testy,
které samy využívají CPU a disk.

## Obnova kvóra

Při návratu z nepotvrzeného zvýšení může IPFW už obsahovat předchozí
rychlost, i když při následném čtení vypadnou sondy. Po úspěšném návratu
z funkce zápisu a ztrátě kvóra při ověření přesného návratu broker
znovu ověří oprávnění, deník, obě rychlosti a trasu. Provede jednu
novou nezávislou kontrolu se dvěma snímky shaperu a čerstvým kvórem.
O původním požadavku rozhoduje stále stejná politika. Zápis se neopakuje.
Při další ztrátě kvóra, změně zdroje, trasy či deníku zůstane obnova
nevyřízená. Nejistý výsledek samotného zápisu a nepotvrzené zvýšení
vyžadují původní bezpečnostní postup. Deník nemaž.

## Měření

Pouze první vynucený vzorek po spárovaném měření může ověřit vstup přes
čerstvé čtení jádra. Vyžaduje stejnou epochu, zahřátou trasu a platné
kontroly shaperu. Výstup přes CLI, nezávislé čítače i tři pingy zůstávají.
Časový předstih při úplných odpovědích a známém okamžiku uvolnění smyčky
může dosáhnout 280 ms. Skutečný interval nadále rozhoduje o platnosti dat.
Overview přidává společnou frekvenci IPFW a route a upozornění pod
50 vzorků za minutu za poslední zaznamenané okno. Monitor přidává
`interval_costs.ipfw_route_per_minute`.

| Syntetický scénář po zápisu | Beta 13 | Beta 14 |
|---|---:|---:|
| IPFW | 9 | 6 |
| route | 9 | 6 |
| ifconfig | 3 | 2 |
| ping | 3 | 3 |
| netstat | 2 | 2 |
| Celkem | 26 | 19 |

Obě varianty naměřily 165/23 Mbit/s. Srovnání lze zopakovat příkazem
`python3 scripts/virtual_beta14_cost.py`. CPU model měří pouze spouštění
lokálního prázdného procesu. Úsporu na celé relaci musí ověřit testy A/B1/B2.

## Ověření

Na vývojovém stroji použij `./beta.sh selftest14`. Na odděleném FreeBSD
přidá `./beta.sh test14` zkoušku izolace a výměnu v dočasném kořeni
13 → 14 → 13 → 14. Příkaz neinstaluje službu na router ani ji nespouští.
Před živým přechodem ověř stav třináctky a použij samostatný
postup výměny se zálohou a návratem.

## Výsledek offline zkoušky

V QEMU bez síťové karty na FreeBSD 15.1-RELEASE-p8 amd64 prošlo
46 testů balíčku, kontrola Capsicum se třemi deskriptory, odmítnutí
pozměněné instalace, výměna v dočasném kořeni i samostatná kontrola
odebrání oprávnění. Na Linuxu proběhlo 1 858 testů bez selhání,
s jedním přeskočeným testem odebrání oprávnění. Dodatečné kontroly
odmítnutí obnovy a výpočtu frekvence příkazů prošly samostatně.
