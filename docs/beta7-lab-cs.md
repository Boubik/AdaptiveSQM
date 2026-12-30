# AdaptiveSQM Beta 7 · offline kandidát

Zdroj balíčku pro FreeBSD 15.1 amd64 je `f7d0b71694db928b00f77e7797105ad5351a947b`.
Dvě sestavení mají totožný SHA-256
`913981590c5c2397ca5973bff25f4791800fa721f9073bad4430ff4e80e9fc32`.
SHA-256 veřejného klíče pro tento test je
`6aade0d42de8d0360bcf1ec5e4a79200a7fa9af21cf3127068b5de1a6117fcba`.
Jde o jednorázový podpis. Důvěru v checkout je nutné ověřit samostatně.

V důvěryhodném checkoutu s tímto balíčkem lze spustit následující příkazy z výchozího shellu.

```
cd /root/AdaptiveSQM
./beta.sh selftest7
./beta.sh test7
```

První kontrola ověří oba podepsané archivy, syntetická měření a podmínky ručního startu.
Druhá na FreeBSD pod rootem přidá skutečný proces Rustu nad virtuální WAN a
zkoušku 6 → 7 → 6 → 7 v dočasném kořeni. Zatíží CPU, proto ji odděl od měření Bety 6.
Žádný z příkazů nezastaví službu ani nezmění běžící instalaci. Pro spravovaný přechod viz [postup 6 ↔ 7 se zálohou](beta6-to-beta7-cs.md).

## Co měří porovnání

`python3 -B scripts/virtual_beta7_cost.py` modeluje nové načtení čítačů **po**
potvrzeném zápisu a následující měření. Počet příkazů vychází z volání simulovaných
zdrojů. Samotný zápis a jeho ověřování jsou mimo tento úsek.

| Scénář | ipfw | route | ifconfig | ping | netstat | Celkem |
|---|---:|---:|---:|---:|---:|---:|
| Původní postup | 12 | 18 | 6 | 3 | 2 | 41 |
| Zahřátý adaptér, ustálený provoz | 3 | 6 | 2 | 0 | 1 | 12 |
| Zahřátý adaptér, vynucené úplné měření | 9 | 12 | 4 | 3 | 2 | 30 |

V obou směrech vyšla stejná rychlost 165 a 23 Mbit/s. Zůstávají obě vnější
kontroly tras přes CLI. Mezi nimi broker čte aktuální identitu WAN a trasy
nativně, porovnává čítače s netstat a ověřuje pravidla, fronty i konfiguraci.
Rozpor přeruší měření. Zápis neposouvá termín povinné úplné kontroly.
Nezahřátá cesta zůstává původní. Drží se jen zkompilované regulární výrazy.
Každý nový výpis se zpracovává znovu.

Při 120 virtuálních cyklech se 100 ms režie před měřením a 20 ms čtení
se kadence změnila z 54,54 na 59,94 vzorku/min. Předstih má strop 150 ms
a patří pouze stejnému intervalu čítačů. Výpočet toku používá skutečný čas.
Ve 29 hraničních a 15 zátěžových simulacích po 450 cyklech bez zápisu
zůstaly výstupy shodné s Betou 6.

## Profilování

V lokálním cProfile nad 20 voláními `virtual_beta6_cost.transaction(True)`
klesl počet volání funkcí z 228 097 na 214 744. V samostatném testu
`snapshot_from_text` s daty z test_inventory a rozhraním igc0 byl medián
poměru času CPU vlákna 0,78 (25 bloků, v každém 500 volání v pořadí
6, 7, 7, 6). Výsledky jednotlivých běhů kolísaly. Celkové CPU na OPNsense
se musí změřit zvlášť.

V monitoru sleduj `interval_costs.inner_checks`. Počet zahájených nativních
kontrol je rozdíl všech kontrol a kontrol CLI. Úspěch se počítá až po ověření
obou hran a kvóra. `paired_primes` počítá dokončená párová načtení po zápisu.
`broker_thread_cpu_pct` rozděluje čas hlavního vlákna na dokončené měření,
fázi zápisu a dokončenou inicializaci čítačů. Výdaje adaptéru se překrývají
s těmito údaji. Časy nezahrnují čekání ani CPU potomků. Součet nepopisuje
celou režii procesu. Starší verze nemají tyto hodnoty.

Na zařízení zbývá ověřit přechod pod dohledem,
skutečný výpadek PPPoE, režii při srovnatelné zátěži a delší běh na zařízení.
