# Správa migrované Bety v /root/AdaptiveSQM

[Beta 5 ↔ Beta 6 přes SSH včetně zálohy a obnovy](beta5-to-beta6-cs.md)

[Beta 4 ↔ Beta 5 přes SSH včetně zálohy a obnovy](beta4-to-beta5-cs.md)

[Beta 3 ↔ Beta 4 přes SSH včetně zálohy a obnovy](beta3-to-beta4-cs.md)

[Samostatný přechod Beta 2 Editor ↔ Beta 3 lab a obnova](beta2-to-beta3-cs.md)

[Přechod z Bety 1 na Betu 2 přes SSH včetně zálohy a zkoušky webu](beta1-to-beta2-cs.md)

Pro OPNsense na FreeBSD 15.1-RELEASE amd64 po migraci z izolované RC40.
Všechny příkazy spouštěj z kořene důvěryhodné pracovní kopie vlastněné
rootem. Nevyžadují Cargo. Nepoužívej běžný install.sh na migrovanou Betu.

## Jednou z odpojeného c981364

V SSH spusť samostatně `sh`. Ověř `git remote -v` v /root/AdaptiveSQM.
Očekávej https://github.com/Boubik/AdaptiveSQM.git (přípona .git je volitelná).
Při odlišném zdroji, změnách nebo chybě zastav postup. Pro první přechod
ověř SHA staženého commitu podle nezávisle předaného otisku před spuštěním
jakéhokoli nového skriptu.

```sh
cd /root/AdaptiveSQM &&
b=feature/2.0-rust-beta &&
test "$(git rev-parse HEAD)" = c98136405703e1143b73c82d2af09733ad257f20 &&
changes=$(git status --porcelain) && test -z "$changes" &&
git fetch --no-tags origin "refs/heads/$b:refs/remotes/origin/$b" &&
git rev-parse "origin/$b"
```

Po ověření v témže shellu pokračuj. I klon omezený na jednu větev
může přidat sledování Bety bez zrušení dosavadního nastavení.

```sh
(git config --get-all remote.origin.fetch | grep -Fxq "+refs/heads/*:refs/remotes/origin/*" ||
 git config --get-all remote.origin.fetch | grep -Fxq "+refs/heads/$b:refs/remotes/origin/$b" ||
 git remote set-branches --add origin "$b") &&
git switch -c "$b" --track "origin/$b" &&
sh beta.sh status
```

## Za běhu

- `sh beta.sh status` ověří instalované soubory, oprávnění, vazbu,
  identitu a záznam migrace. `installed` je skutečně instalovaná revize,
  `candidate` je nabídka v Gitu. `ready` je okamžitý stav Bety podle lokální
  telemetrie. U RC40 použij `service adaptive_sqm onehealth`.
- `sh beta.sh monitor` měří 60 sekund. Ověří oprávnění workeru a oba konce
  intervalu. Pokud se worker vyměnil, měření opakuj. `review` vyžaduje kontrolu.
- `sh beta.sh report` vypíše krátkou diagnostiku. `sh beta.sh watch` sleduje
  trend hodinu v popředí. SSH nech otevřené. Sleduj zejména kadenci, CPU,
  paměť, fallbacky, změny limitů a odezvu pod zátěží.
- `sh beta.sh update` stáhne a posune pouze čistou pracovní kopii Bety
  přes HTTPS z oficiálního origin, jen fast-forward. Vyčkej na konec monitoru.
  Před spuštěním nového kódu zkontroluj `git log -1`. Žádný příkaz správce
  službu sám nezastaví ani nespustí.
- `sh beta.sh selftest` ověřuje výměnu v dočasných kořenech.
  `sh beta.sh test` přidá offline test kandidáta ve FreeBSD. Oba zatěžují
  CPU a disk, spusť je mimo měřený interval.

Dočasný adresář .asqm-* uvnitř repozitáře obsahuje ověřené kopie balíčků
a po dokončení se odstraní. Po přerušení nejprve prověř git status.
Správce nepotřebuje staré pracovní složky. Ponech nezávislou zálohu
/root/RC40-backup mimo Git a uchovej ji i mimo firewall. Neupravuj
/var/db/adaptive_sqm/rc40-switch.json, vazby ani účty.
Příznak rc40_backup_verified potvrzuje záznam migrace, ne externí zálohu.

## Nový přehled pro nainstalovaný Beta 2 Editor

Během dlouhodobého měření zachovej původní verzi. Nejprve dokonči
[kontrolu relace](beta-release-review-cs.md). V příštím servisním okně
s jádrem `95bf6df2bd5d` a webem z revize `2e1976e` nebo `359c246` můžeš
v běžném shellu OPNsense aktualizovat pracovní kopii. Porovnej HEAD
s důvěryhodnou revizí ještě před spuštěním nového kódu.

```tcsh
cd /root/AdaptiveSQM
./beta.sh update && git rev-parse HEAD
```

```tcsh
./beta.sh status && ./beta.sh test
```

Před výměnou očekávej `web=OPNsense tables` nebo původní `overview=cards`.
V obou případech vyžaduj `settings_pending=false`, ověřený
záznam RC40 a úspěšný offline test. Zachovej stávající zálohy.
Pouze u zastavené služby po kontrole onedoctor a původních rychlostí
proveď následující krok. Pro ukončení běžící relace viz servisní okno níže.

```tcsh
./beta.sh apply && ./beta.sh verify && service adaptive_sqm onedoctor
```

Mění se jen index.volt a jeho manifest. Ověř `web=OPNsense`,
`overview=cards-v2`, stejný profil a generaci nastavení. Při chybě
nepokračuj. Po úspěchu obnov Overview bez cache. Bez čerstvého vzorku
zůstává dostupná historie. Po ručním startu a kalibraci se objeví
aktuální hodnoty. Proužky ukazují poměr provozu k limitu, nejvýše
100 %. Číselný údaj zobrazuje i provoz nad limitem.

V záhlaví rozlišuj **Regulation active** a stav sběru dat **Collecting**.
Přehled vychází z poslední aktualizace. Bez potvrzení dohledu nezobrazí
aktivní regulaci. Sekce **Learned capacity** ukazuje jen dostupné odhady.
Při změně konfigurace se starý odhad nepoužije. Skutečné limity zůstávají
na kartách Download a Upload. Přesný čas a hodnoty zobrazíš dotykem
nebo šipkami na grafu.

## Beta 2 Editor

Dokud běží původní Beta 1, ponech službu i web beze změn. Po aktualizaci
pracovní kopie spustí `sh beta.sh status` také kontrolu webových souborů.
U instalace s webem RC40 očekávej před instalací `web=RC40` a kandidáta
`95bf6df2bd5d2733a94ae4534889a48b333dd865`. Údaj `web=absent` označuje
instalaci bez webu. Ta zůstane bez webu. Neúplný web, změněné soubory,
cizí manifest nebo nedokončená aktivace výměnu zablokují. Zachovej
původní zálohu. Chybu neobcházej mazáním souborů.

Při instalaci na podporovaný web se v jedné transakci s jádrem vymění
Overview, Settings a jejich manifest. Beze změny zůstávají PHP, nabídka,
oprávnění a příkazy configd. Není potřeba nový port ani další služba.
Rollback obnoví obě původní šablony i původní manifest. Před výměnou zavři
staré záložky OPNsense. Po ní znovu načti stránku. Pokud verze ve webu
nesouhlasí s SSH, nepoužívej webové ovládání a zkontroluj kompilaci šablon.

V nabídce Services → AdaptiveSQM po instalaci zkontroluj následující.

- **Overview** ukazuje sestavení aplikace, délku relace, kadenci, CPU
  brokeru včetně ukončených potomků, nativní kola, fallbacky a zápisy.
  Hodnoty platí od začátku relace. Hranice 24 a 72 hodin připomínají
  kontrolu reportu. Samy nepotvrzují stabilitu. Pro Capsicum a skutečné
  prostředky workeru používej `sh beta.sh monitor`.
- **Settings** zobrazuje konfiguraci a umožňuje ruční Start a Stop
  přes stávající chráněné API. Start může měnit rychlosti. Stop ukončí
  měření bez uložení rychlostí do config.xml. Při nejasném výsledku
  nejdřív ověř stav přes SSH. Pro úpravy používej jen verzi s údajem
  `web=OPNsense`. Původní web RC40 během pokusu používej jen ke čtení.
- **Diagnostics** a **Log File** nadále používají samostatná oprávnění.
  Ověř v izolovaném testu účet pouze pro Overview, účet pro správu a
  zamítnutí změn s globálním oprávněním pouze pro čtení. Přes web
  neprováděj výměnu verze ani obnovu žurnálu.

## Úpravy v Services → AdaptiveSQM → Settings

Editor umožňuje vybrat jeden ze čtyř profilů, změnit WAN a tři různé
cíle IPv4 a nastavit minimum i maximum pro každý směr v Mbit/s.
Prázdné pole rozhraní nebo rychlosti znamená automatickou volbu.
Desetinnou čárku formulář převede na tečku. Ruční hodnoty mají rozsah
0,001 až 2 000 Mbit/s a nejvýše tři desetinná místa. Interval musí
obsahovat výchozí rychlost příslušného shaperu v OPNsense. Při změně WAN
se znovu ověří trasy a přiřazení ke stávajícím UUID. Editor nevytváří
nové vazby. Izolovaný režim vyžaduje aktivní řízení a sekundové měření.
Autostart zůstává během testu vypnutý.

1. Před úpravou zkontroluj stav a měj připravenou konzoli. Tlačítko
   **Discard changes** vrátí hodnoty načtené ve formuláři.
2. U zastavené služby **Save** uloží hodnoty bez spuštění. Za běhu
   **Save and restart** po potvrzení ukončí aktuální relaci. Kontrola
   proběhne před zastavením a znovu po něm. Změny se zapisují pod zámky
   správy, dohledu a zápisů. Při neúspěšném startu zůstanou nové hodnoty
   uložené. Ověř stav před dalším pokusem.
3. Po startu počkej na kalibraci a ověř `service adaptive_sqm onehealth`
   a `sh beta.sh monitor`. Otevřený starý formulář nemůže přepsat novější
   uložení. Při konfliktu obnov stránku a hodnoty zkontroluj.

Editor ukládá změny do rc souboru Bety. Původní soukromá záloha RC40
zůstává nedotčená. Záznam v installed.json uchovává otisk zálohy, číslo
revize a otisk schváleného souboru. Příkaz `sh beta.sh status` uvádí
profil a číslo revize `settings_generation`. Při přerušeném zápisu může dočasně
obsahovat původní i nový otisk. Pokud `sh beta.sh status` hlásí
`settings_pending=true`, nejprve ověř skutečný stav a načtené hodnoty.
Potvrď je opětovným uložením u zastavené služby, případně proveď návrat
podle postupu níže. Ruční úprava mimo editor, poškozená záloha nebo změna
identity vyžadují kontrolu přes SSH. Nikdy nepřepisuj otisky ručně.

Po návratu na RC40 se obnoví původní konfigurační soubor včetně jeho
oprávnění. Úpravy z Bety se do RC40 nepřenesou. Editor nemění config.xml.
Historie i naučené hodnoty zůstávají na místě.

## Později v servisním okně

Měj dostupnou nezávislou konzoli a ověřenou zálohu. Nejdřív spusť
`sh beta.sh test` a `sh beta.sh status`. Potom prováděj kroky jednotlivě.

```sh
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
ipfw sched show
```

Vyžaduj zastavenou službu (onestatus vrací 1), čistou diagnostiku
a návrat obou rychlostí na nastavené hodnoty. Při chybě nepokračuj.
Vyber právě jednu operaci.

| Příkaz | Výsledek |
| --- | --- |
| `sh beta.sh apply` | Beta 1 eba5b07, Beta 2 ff89168 nebo Beta 2 Web 37fff80 nebo starší vzhled Editor → Beta 2 Editor 95bf6df, zachová nastavení a ověřenou rychlou politiku |
| `sh beta.sh rollback` | Beta 1 i 2 → RC40 c981364 včetně původního autostartu a volby měření |
| `sh beta.sh migrate` | Znovu z odpovídající RC40 na Betu 1, vypne autostart |

Po nové migraci lze před startem volitelně použít `sh beta.sh fast` pro
nové ověření rychlé politiky. Při přechodu mezi Betami se neopakuje.
Po operaci zkontroluj `sh beta.sh verify`, `service adaptive_sqm onedoctor`
a `ipfw sched show`. Po úspěchu a ověření cílové revize spusť ručně
`service adaptive_sqm onestart`, pak `service adaptive_sqm onestatus`
a po kalibraci `service adaptive_sqm onehealth`.

Při výpadku během výměny ponech službu zastavenou. Rollback umí obnovit
RC40 ze známé směsi souborů s odpovídajícím záznamem výměny. Při odmítnutí
nic nepřepisuj a nemaž PID ani žurnály. Použij konzoli a úplnou zálohu.
Historie a naučené hodnoty zůstávají na místě. Web RC40 používej pouze ke
čtení. Servisní vrstva obou Bet se nadále hlásí jako 1.22.0-rc13.
Beta 2 zpřísňuje čas a velikost zpráv IPC v brokeru, binárka Rust je stejná.
Offline průchod neověřuje skutečné zápisy IPFW, zatíženou WAN, opětovné
připojení PPPoE ani dlouhodobý provoz po aktualizaci.
