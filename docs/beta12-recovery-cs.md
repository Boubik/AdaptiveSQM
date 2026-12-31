# Beta 12 · oprava po změně rychlosti

Beta 11 mohla při následující transakci porovnat novou rychlost z jádra
se starou referencí pravidel. Pád ve fázi autorizace ponechal na místě
deník obnovy. Beta 12 před prvním nativním čtením vyžaduje shodu obou
referenčních rychlostí s aktuálními hodnotami brokeru v kbit/s.
Při zastaralé referenci začne úplnou kontrolou CLI. Skutečná neshoda
při nativním čtení dál přeruší operaci bez pokusu o opakovaný zápis.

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

Vyžaduj ověřenou instalaci Bety 11, čistou větev feature/2.0-rust-beta
a origin https://github.com/Boubik/AdaptiveSQM.git. Pokud služba běží,
zastav ji přes `/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion`
a zopakuj kontroly. Bez deníku obnovu přeskoč.

### Pouze pro zastavenou službu se známým deníkem

Před obnovou vyžaduj stejný boot, nezměněné rozhraní, trasy, sondy,
vazbu UUID a shaper. Ověř v reportu počáteční limity proti konfiguraci
a autorizované limity proti výstupu doctor. Při nejasnostech nepokračuj.
Pro PPPoE na pppoe0 s výchozí trojicí sond použij instalovanou verzi.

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
./beta.sh plan12
./beta.sh test12
./beta.sh backup
```

Požaduj action=beta12, interrupted=false, settings_pending=false,
rc40_backup_verified=true, autostart=NO a úspěšný test včetně smoke=true.
Před výměnou uchovej ověřenou zálohu a SHA-256 bezpečně mimo router.
Archiv obsahuje citlivou konfiguraci. Samotná výměna vytvoří další zálohu.

```tcsh
./beta.sh beta12
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Vyžaduj service_started=false při výměně, shodu nastavení a limitů,
ověřenou zálohu RC40 a instalovanou revizi
`f7e668bc8b926b2ca2a310ebc1eb172976022c2f`. Teprve potom službu spusť.

```tcsh
service adaptive_sqm onestart
service adaptive_sqm onehealth
```

Po ready=true měř v klidu přes `./beta.sh check12`, potom dvakrát
`./beta.sh monitor` se stejnou zátěží. Po každé zkoušce zkontroluj zdraví.
Při not_ready dál nezatěžuj linku. Ulož výstup `./beta.sh report`.

## Přerušení a návrat

Při výpadku SSH vyčkej na dokončení existujícího procesu, ponech stejný
checkout a ověř zastavení služby. Použij `./beta.sh plan12`. Při
interrupted=true a recovery=back11 použij `./beta.sh back11`.
Při běžném návratu vyžaduj action=back11, čisté zastavení bez deníku
a ověřenou zálohu před `./beta.sh back11`. Znovu ověř instalaci a limity.
Beta 11 obsahuje původní chybu. Před opětovným spuštěním doporučujeme
pokračovat na [Betu 10](beta10-to-beta11-cs.md) přes plan11 a back10.
