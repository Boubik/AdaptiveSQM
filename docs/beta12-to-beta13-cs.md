# Přechod z Bety 12 na Betu 13 a návrat přes SSH

Při ztrátě kvóra během ověřování zápisu může zůstat deník se dvěma
povolenými stavy. Z poslední události nelze určit, který je v jádře.
Beta 13 mění obnovu po chybě oprávnění. Ztráta kvóra je jiná situace.

## Před výměnou

V servisním okně zajisti přístup k místní konzoli. Ulož zálohu konfigurace
OPNsense mimo router. Zavři editor, neměň shaper ani WAN. Příkazy spouštěj
po jednom. Při chybě nebo neshodě zastav.

```tcsh
cd /root/AdaptiveSQM
git status -sb
git remote -v
./beta.sh verify
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
./beta.sh report
```

Vyžaduj ověřenou instalaci Bety 12, čistou větev feature/2.0-rust-beta
a origin https://github.com/Boubik/AdaptiveSQM.git. Pokud služba běží,
zastav ji přes `/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion`
a zopakuj kontroly. Bez deníku obnovu přeskoč.

### Pouze pro zastavenou službu se známým deníkem

Před obnovou vyžaduj stejný boot, nezměněné rozhraní, trasy, sondy,
vazbu UUID a shaper. Ověř v reportu počáteční limity proti konfiguraci
a autorizované limity proti výstupu doctor. Při nejasnostech nepokračuj.
Při allowed_count=2 zobraz pouze rychlosti.

```tcsh
/usr/local/bin/python3 -I -S -B -c 'import json; j=json.load(open("/var/db/adaptive_sqm/recovery.json")); print(j["initial"], j["allowed"])'
```

Obě aktuální rychlosti se musejí shodovat s jednou celou dvojicí.
Neposílej celý deník. Pro PPPoE na pppoe0 s výchozí trojicí sond použij instalovanou verzi.

```tcsh
/usr/local/bin/python3 -E -s -B /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --interface pppoe0 --probe-targets 1.1.1.1,8.8.8.8,9.9.9.9 --recover
```

Příkaz může změnit obě rychlosti. Pokud selže, deník nemaž a neobcházej
kontroly. Obnova zpracovává směry postupně, proto po chybě znovu zkontroluj
oba limity. Před výměnou požaduj zastavenou službu, správné původní limity
a ID, ok=true a recovery_journal_present=false.

```tcsh
service adaptive_sqm onedoctor
ipfw sched show
./beta.sh update
git rev-parse HEAD
```

Ověř celou revizi správce před dalším krokem.

## Výměna

```tcsh
./beta.sh plan13
./beta.sh test13
./beta.sh backup
```

Požaduj action=beta13, interrupted=false, settings_pending=false,
rc40_backup_verified=true, autostart=NO a úspěšný test včetně smoke=true.
Před výměnou uchovej ověřenou zálohu a SHA-256 bezpečně mimo router.
Archiv obsahuje citlivou konfiguraci. Samotná výměna vytvoří další zálohu.

```tcsh
./beta.sh beta13
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Vyžaduj service_started=false při výměně, shodu nastavení a limitů,
ověřenou zálohu RC40 a instalovanou revizi
`c7c756cdaf55c582a066a17c5fcda097d1fde726`. Teprve potom službu spusť.

```tcsh
service adaptive_sqm onestart
service adaptive_sqm onehealth
```

Po ready=true měř v klidu přes `./beta.sh check13`, potom dvakrát
`./beta.sh monitor` se stejnou zátěží. Po každé zkoušce zkontroluj zdraví.
Při not_ready dál nezatěžuj linku. Ulož výstup `./beta.sh report`.

## Přerušení a návrat

Při výpadku SSH vyčkej na dokončení existujícího procesu, ponech stejný
checkout a ověř zastavení služby. Použij `./beta.sh plan13`. Při
interrupted=true a recovery=back12 použij `./beta.sh back12`.
Při běžném návratu vyžaduj action=back12, čisté zastavení bez deníku
a ověřenou zálohu před `./beta.sh back12`. Znovu ověř instalaci a limity.
Po návratu očekávej Betu 12
`f7e668bc8b926b2ca2a310ebc1eb172976022c2f`. Nastavení zůstává zachované.
Po správném ověření lze použít onestart a onehealth. Nepoužívej rollback,
který je určen pro RC40.
