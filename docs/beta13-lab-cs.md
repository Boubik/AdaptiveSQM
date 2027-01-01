# Beta 13 · offline zkouška

Podepsaný kandidát pro FreeBSD 15.1 amd64. Pro instalaci použij
[postup se zálohou a návratem](beta12-to-beta13-cs.md).

## Ověření

V čistém checkoutu větve feature/2.0-rust-beta po ověření revize správce
použij mimo měřený interval následující příkazy. Test dočasně zatíží CPU
a disk. Neinstaluje službu ani nemění nastavení shaperu.

```tcsh
cd /root/AdaptiveSQM
./beta.sh status
./beta.sh test13
./beta.sh status
```

Očekávej 8 testů migrace a 40 testů balíčku, izolovaný worker, virtuální zápisy a zkoušku
12 → 13 → 12 → 13 v dočasné instalaci. Požaduj závěrečné offline=true,
manual_start_guard=true a smoke=true. Kratší selftest13 vynechá FreeBSD
a vrátí smoke=false. Před testem a po něm ověř stejnou instalovanou
revizi, generaci nastavení a profil.

## Co ověřujeme

- Jednorázové EPERM nebo EACCES již běžící sondy zahodí celý vadný vzorek.
  Po 5 sekundách místo 30 je možný nový pokus s novými sockety, čerstvým
  ověřením tras a kvórem. Při dalším selhání zůstává prodlužování čekání.
  Oprávnění, konfigurace firewallu a pravidla zápisů se nemění.
  Surový log rozlišuje denial a progress (send, after_send, unknown).
  Samotný kód chyby neukazuje, které pravidlo nebo část OS ji způsobila.
- Monitor uvádí native_recovery s partial_cli, recoveries, retry_attempts
  a cli_echo_rounds. Počet nových fallbacků může být nulový i při návratu
  z fallbacku započatého před začátkem měření.
- Po dokončeném zápisu lze za ověřených podmínek obnovit vyčerpanou
  referenci pravidel nebo starší ověření tras. Vyžaduje se nová kontrola
  přes CLI i jádro, shoda vazeb a čítačů a společná lhůta dvou sekund.
  Ověření změny rychlosti a kontroly před zápisem zůstávají zachované.

## Reprodukovatelná měření

Na vývojovém systému spusť následující příkazy.

```sh
PYTHONPATH=tests python3 -B -m unittest test_beta13
python3 -B scripts/virtual_beta13_cost.py
python3 -B scripts/virtual_upload_probe.py
```

Při jednom odmítnutí v 160 cyklech klesl počet kol sond přes CLI z 28 na 3.
Při vyčerpané referenci zahrnuje model obnovení čítačů a jeden následný
vzorek. Počet příkazů klesl ze 41 na 11, IPFW z 12 na 3 a route z 18 na 6.
Benchmark CPU spouští za každý příkaz /usr/bin/true. Výsledky nelze převést
na procenta CPU při speedtestu. Zdravá cesta už v Betě 12 mohla být levnější.

Při dlouhém poklesu simulované kapacity uploadu ze 40 na 23 a zpět na
40 Mb/s zůstal referenční limit po 1 200 dalších cyklech na 20,91 Mb/s.
Vývojová varianta v Pythonu po nepotvrzeném zisku omezila zmenšování
kroku sondy a dosáhla 40,3 Mb/s. Počet návratů vzrostl ze 4 na 6.
Experiment není zapnutý v balíčku. Před změnou Rust workeru zvlášť ověř
pomalé linky, ztrátu paketů, latenci, náklady zápisů a shodu implementací.

Zdroj balíčku `c7c756cdaf55c582a066a17c5fcda097d1fde726`.
SHA-256 `f088bd2d38593822e1f736bda449a99e9b9d54c50f99cc755db9a5a0cddebf6a`.
