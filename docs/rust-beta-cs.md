# AdaptiveSQM 2.0 Beta pro OPNsense na amd64

**Pouze na odděleném testovacím stroji. RC40 ponech beze změny.**
První test končí bodem 1. Nepotřebuje Git, Cargo, internet ani shaper.
Balíček obsahuje zkompilovaný Rust worker pro FreeBSD 15.1 amd64.
Web, dohled, měření, ověřování zápisů a obnova používají stávající
integrační vrstvu 1.22.0-rc13. Tuto verzi tedy uvidíš i v GUI.
Konkrétní sestavení Bety identifikuje soubor `BETA.json`.

## 1. Offline kontrola bez instalace

Na čistém stroji použij konzoli roota. Zkontroluj `uname -m`,
`freebsd-version -ru` a `/usr/local/bin/python3 -V`. Cíl je amd64,
15.1-RELEASE-p8 a Python 3.11 nebo novější. Archiv přenes do
`/root/AdaptiveSQM-Beta.tar.gz`. Porovnej výstup s otiskem z předání.

```sh
sha256 -q /root/AdaptiveSQM-Beta.tar.gz
```

Pouze při úplné shodě spusť následující příkazy. Vytvoří nový pracovní
adresář. Nepoužívej /tmp, sdílený adresář ani stávající checkout.

```sh
mkdir -m 700 /root/asqm-test &&
cd /root/asqm-test &&
tar -xzpf /root/AdaptiveSQM-Beta.tar.gz &&
cd AdaptiveSQM-Beta &&
sh rust/beta/smoke.sh
```

Očekávej 11 scénářů s `match=true`, Capsicum, tři deskriptory, žádný
řídicí terminál a závěrečné `PASS: offline Beta checks only`. Zápisy ve
výstupu jsou simulované. Test používá dočasný adresář a existující účet
nobody. Nic neinstaluje do systému, neaktivuje službu a neposílá sondy.
Při chybě zastav test a ponech výstup. Do rozbaleného adresáře nic
neukládej, kontroluje se i přítomnost souborů navíc.

## 2. Volitelná instalace na čistou laboratorní OPNsense

Další kroky mění testovací systém. Předem zajisti konzoli nezávislou na
WAN, snapshot celého stroje, export konfigurace a ověřený návrat.
Připrav jednu IPv4 WAN, dvě vlastní FQ-CoDel fronty s vyhrazenými pipes,
pravidly a bezpečnými statickými rychlostmi podle [návodu](setup.md#prepare-the-opnsense-shaper).
Poznamenej si směry, identifikátory a skutečné rychlosti z IPFW.
Příkazy spouštěj v rozbaleném adresáři. Při jakékoli chybě nepokračuj.

```sh
cd /root/asqm-test/AdaptiveSQM-Beta &&
sh install.sh --check --no-ui &&
sh install.sh --install-only --no-ui &&
/usr/local/bin/python3 -I -S -B rust/beta/lab.py installed &&
service adaptive_sqm doctor
```

Služba musí zůstat zastavená, enable i active mají být NO. Výchozí
postup záměrně vynechává web. Pro samostatný test GUI začni znovu
z čistého snapshotu, vynech obě volby `--no-ui` a po instalaci na testovacím
stroji obnov configd pomocí `service configd restart`. Ověř oprávnění
a stránky jen pro čtení. Během pokusu neměň režim ani nastavení v GUI.

## 3. Porovnání bez zápisu do shaperu

Od tohoto bodu služba měří WAN včetně ICMP sond. Pokračuj jen tam, kde
jsou povolené. Ověř stav shaperu, dostupnost cílů a interval 1 s.
Spusť `service adaptive_sqm onestart` v původním režimu observe.
Po kalibraci musí `service adaptive_sqm health` potvrdit čerstvá měření
a kvórum. Pak spusť

```sh
/usr/local/bin/python3 -I -S -B rust/beta/lab.py shadow
```

Výsledek má být `ok=true`, `compared=60`, `acknowledgements=0`.
Návrhy Rustu se zahodí. I při neshodě pozorování ukonči příkazem
`service adaptive_sqm onestop without-promotion`. Ověř zastavení,
nezměněné rychlosti a nepřítomnost nevyřešeného žurnálu.

## 4. Před prvním aktivním během

Na zastaveném stroji s dostupnou WAN proveď nativní testy. Ty zahrnují
další měření a dočasnou databázi účtů. Vyžaduj úspěšný výsledek,
nezměněnou integritu i shodné nastavené a skutečné rychlosti.

```sh
/usr/local/bin/python3 -B scripts/native_rc5_acceptance.py --fixture-user nobody --stopped-service --candidate-suite --compact &&
/usr/local/bin/python3 -I -S -B rust/beta/lab.py installed &&
sh install.sh --migration-review
```

Poslední krok ukáže návrh vazby obou UUID a servisní identity. Ověř
směry, výhradní vlastnictví obou front, UID/GID, soubory a ACL včetně
dalších připojených disků. Při kolizi nebo nejistotě skonči.
Token z výstupu nikam neposílej. Pouze po této kontrole můžeš lokálně
nahradit TOKEN hodnotou confirmation_token a potvrdit vytvoření identity
a uložení vazby. Samotné potvrzení službu nespouští.

```sh
sh install.sh --migration-commit=TOKEN --reviewed-ownership-scope &&
sh install.sh --migration-review
```

Ověř vlastněnou identitu a stejný pár. Ještě při zastavené službě nastav
v souboru /etc/rc.conf.d/adaptive_sqm přes sysrc bezpečné meze
adaptive_sqm_min_down, adaptive_sqm_min_up, adaptive_sqm_max_down,
adaptive_sqm_max_up v Mbit/s podle laboratorní linky. Pro první běh dej
stropy na výchozí rychlosti a minima jen mírně pod ně.

## 5. Aktivní test a návrat

Tento krok **může měnit skutečné rychlosti**. Musíš mít funkční konzoli
a připravený snapshot. Autostart ponech vypnutý.

```sh
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_enable=NO adaptive_sqm_active=YES adaptive_sqm_runtime=isolated adaptive_sqm_snapshot_interval=1 &&
/usr/local/bin/python3 -I -S -B rust/beta/lab.py installed &&
service adaptive_sqm onestart
```

Ověř `service adaptive_sqm onestatus`, `service adaptive_sqm health`
a `/usr/local/bin/python3 -B scripts/native_trial_report.py --brief`.
V `/var/log/adaptive_sqm/service.jsonl` hledej `rust_worker_selected`
se shodným otiskem. To potvrzuje výběr. Běžící proces ověř samostatně
přes `pgrep -x asqm-worker`, `procstat -s PID` a `procstat -f -C PID`.
Požaduj jediný proces pod schválenou identitou, příznak C a jen FD 0–2.
Při chybě, starých datech nebo nesouladu rychlostí nepřidávej zátěž.

1. Začni krátkým během v klidu. Potom zkus řízenou zátěž zvlášť pro
   download a upload. Sleduj RTT, kvórum, ověřené změny a IPFW.
2. Ukonči přes `service adaptive_sqm onestop without-promotion`. Ověř
   konec procesů, návrat obou rychlostí, `service adaptive_sqm doctor`
   a stav /var/db/adaptive_sqm/recovery.json. Při potížích ulož souhrnný
   report, nemaž žurnál a nevynucuj restart. Obnov celý laboratorní
   snapshot z konzole. Samotná odinstalace nevrátí identitu ani shaper.
3. Po čistém výsledku postupně otestuj i bezpečně zvýšené stropy,
   potvrzení zisku, rollback, výměnu procesu přes 3 500 vzorků,
   výpadek WAN, reload a restart systému s vypnutým autostartem.
   Každý scénář začínej s ověřeným stavem. Před delším během zopakuj
   čisté zastavení. Zaznamenej latenci, CPU, RSS a počet deskriptorů
   po 1, 24 a 72 hodinách. Nesdílej konfiguraci, tokeny ani surové logy.
