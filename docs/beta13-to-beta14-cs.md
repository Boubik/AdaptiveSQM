# Přechod z Bety 13 na Betu 14 přes SSH

Použij LAN a zajisti si přístup k místní konzoli. Zálohuj konfiguraci
OPNsense mimo router. Zavři editor, neměň shaper ani WAN. Příkazy
zadávej jednotlivě přímo do výchozího shellu. Při chybě zastav.

## Před zastavením

```tcsh
cd /root/AdaptiveSQM
git status -sb
git remote -v
./beta.sh verify
service adaptive_sqm onehealth
./beta.sh report
```

Vyžaduj čistou větev feature/2.0-rust-beta, origin
https://github.com/Boubik/AdaptiveSQM.git, běžící Betu 13
`c7c756cdaf55c582a066a17c5fcda097d1fde726`, ready=true,
settings_pending=false, rc40_backup_verified=true a autostart=NO.
Poznamenej si profil, generaci nastavení a výchozí limity. Pokud služba
neběží nebo čeká na obnovu, nepokračuj. Aktivní služba může mít deník.

```tcsh
./beta.sh update
git rev-parse HEAD
```

Porovnej celý hash správce s oznámenou revizí. Při neshodě nepokračuj.
Aktualizace checkoutu službu nemění.

```tcsh
./beta.sh plan14
./beta.sh test14
service adaptive_sqm onehealth
```

Vyžaduj action=beta14, interrupted=false, settings_pending=false a target
`ae6508ed5c29d8d473c6c9c251288e0fc9edbb6b`. Počkej na úspěch simulací,
smoke=true a opětovné ready=true. Test zatíží CPU a disk. Nezapočítávej ho
do srovnání výkonu. Předem ověř volné místo na disku.

## Čisté zastavení a záloha

```tcsh
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
service adaptive_sqm onestatus
pgrep -x asqm-worker
service adaptive_sqm onedoctor
ipfw sched show
```

Vyžaduj stopped, žádný PID workeru, ok=true, recovery_journal_present=false
a původní nakonfigurované limity a ID. Pokud deník zůstal, nemaž ho.
Neprováděj nucený start ani ruční změnu rychlostí.

```tcsh
./beta.sh backup
```

Vyžaduj verified=true. Ulož archiv a SHA-256 bezpečně mimo router.
Záloha obsahuje citlivou konfiguraci. Výměna vytvoří další zálohu.

## Výměna a start

```tcsh
./beta.sh beta14
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Ověř service_started=false při výměně, správnou instalovanou revizi
podle target, profil, generaci, zálohu RC40 a stejné limity bez deníku.
Před startem je ready=false očekávané.

```tcsh
service adaptive_sqm onestart
sleep 60
service adaptive_sqm onehealth
./beta.sh status
```

Po ready=true nech službu pět minut ustálit. V klidu spusť
`./beta.sh check14` a `./beta.sh monitor`. Dvakrát zopakuj monitor
se stejným speedtestem z LAN, vždy ověř onehealth. Ulož výstupy a
závěrečné `./beta.sh report` a `service adaptive_sqm onedoctor`.
Při ztrátě připravenosti vynech další zátěž.

## Výpadek SSH a návrat

Počkej na dokončení případného procesu. Ve stejném checkoutu zkontroluj
`service adaptive_sqm onestatus` a `./beta.sh plan14`.
Při interrupted=true a recovery=back13 se zastavenou službou bez workeru
použij `./beta.sh back13`. Rozpracovanou instalaci znovu nezálohuj.
Pokud interrupted=false, action=back13 znamená dokončenou instalaci
čtrnáctky. Zkontroluj verify a stav služby před případným startem.
Při action=beta14 je instalovaná třináctka. Při nejasnosti zastav.

Pro běžný návrat ze čtrnáctky zopakuj čisté zastavení a zálohu,
vyžaduj action=back13 a interrupted=false v plan14, potom spusť
`./beta.sh back13`. Po každém návratu ověř Betu 13, doctor a limity
před ručním startem. Aktuální nastavení zůstává zachované.
Příkaz rollback je určen pro RC40.
