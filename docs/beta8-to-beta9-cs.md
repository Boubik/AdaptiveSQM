# AdaptiveSQM na OPNsense · Beta 8 ↔ Beta 9 přes SSH

Pro instalaci migrovanou z RC40 na FreeBSD 15.1 amd64. Použij běžný shell
roota. Příkazy spouštěj po řádcích v servisním okně s přístupem k místní
konzoli. Při chybě nebo neshodě nepokračuj. Výměna službu sama nespustí.

| Instalace | Očekávaná hodnota installed |
| --- | --- |
| Beta 8 | `a491f7c808f0f5519968d1de9c12c58f583ee231` |
| Beta 9 | `9639ea7d9c300c03d48e4bfa622c035e4c7f76fe` |

## 1. Příprava za běhu osmičky

```tcsh
cd /root/AdaptiveSQM
git status -sb
git remote -v
```

Ověř čistou větev `feature/2.0-rust-beta` a origin
`https://github.com/Boubik/AdaptiveSQM.git`. Aktualizace změní pouze checkout.

```tcsh
./beta.sh update && git rev-parse HEAD
```

Porovnej celý otisk správce s revizí dodanou k tomuto postupu. Liší se
od obou revizí instalace. Správce kontroluje otisky obou archivů a pro
přechod i podpisy jednorázovými laboratorními klíči.

```tcsh
./beta.sh status
./beta.sh plan9
df -h /root
./beta.sh check8
```

Požaduj osmičku, `action=beta9`, `interrupted=false`,
`settings_pending=false`, `rc40_backup_verified=true`, `autostart=NO`.
Zapiš si profil a generaci nastavení. Na běžící službě požaduj
`ready=true`. Pro srovnání měř minutu v klidu. Pokud nemáš srovnatelné měření pod zátěží,
spusť ještě `./beta.sh monitor` se stejným speedtestem jako později na devítce. Při `review` zkontroluj
výstrahy. Samotné překročení CPU nebo pomalejší vzorkování v osmičce
zaznamenej pro porovnání. Při nejasném stavu nebo problému s izolací
nepokračuj. Při `inconclusive` zopakuj měření po ustálení.

```tcsh
./beta.sh test9
```

Test v dočasné složce zatíží CPU a disk. Počkej na konečný výsledek
`offline=true`, `manual_start_guard=true` a `smoke=true`. Samotné dílčí PASS
nestačí. Při timeoutu zastav postup. Kratší `./beta.sh selftest9` vynechává FreeBSD smoke test.

Nová verze test9 navíc simuluje chyby spravované výměny. Spusť ji i po předchozím ověření samotného balíčku.

## 2. Zastavení a záloha před každým směrem

Zavři Settings a ostatní okna správy AdaptiveSQM. Neměň WAN, shaper ani konfiguraci OPNsense. Ulož si
bezpečně i samostatnou zálohu konfigurace OPNsense mimo router.

```tcsh
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
ipfw sched show
```

Ověř zastavení (onestatus může vrátit 1), `ok=true`,
`recovery_journal_present=false` a obnovené nakonfigurované limity.
Poznamenej si ID a obě rychlosti. Pokud deník zůstal, nemaž ho.

```tcsh
./beta.sh backup
```

Požaduj `verified=true`. Ulož si cestu `backup` a otisk `sha256`.
Archiv v `/root/ASQM-Beta8-…/beta8.tar.gz` nebo
`/root/ASQM-Beta9-…/beta9.tar.gz` obsahuje citlivý config.xml, soubory
instalace a původní zálohu RC40. Kopii ulož bezpečně mimo router a ověř
SHA-256. Archiv ani konfiguraci neposílej do chatu. Správce zkouší obnovu
v soukromé složce. Před novou výměnou vytvoří ještě jednu ověřenou zálohu.

## 3. Přechod z osmičky na devítku

```tcsh
./beta.sh beta9
```

Očekávej `channel=Beta 9 lab`, `overview=cards-v8` při zapnutém webu, `verified=true` a `service_started=false`.
Opakování na již dosaženém cíli nic nemění.

## 4. Kontroly v obou směrech

```tcsh
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Porovnej revizi cíle, profil, generaci, zálohu RC40, autostart NO, ID
a rychlosti po zastavení. Doctor musí projít bez deníku. U zastavené služby
je `ready=false` v pořádku. Teprve po shodě spusť službu.

```tcsh
service adaptive_sqm onestart
service adaptive_sqm onehealth
```

Vyčkej na `ready=true`. Po startu je deník při regulaci běžný.
Po návratu na osmičku proveď `./beta.sh check8` a `./beta.sh report`.

## 5. Co poslat z devítky

Po 3–5 minutách bez dalších změn spusť v klidu minutové měření.

```tcsh
./beta.sh check9
```

Pak spusť další měření a během něj z jiného zařízení v LAN proveď
speedtest včetně downloadu i uploadu. Pro srovnání použij stejný server
a profil. Report spusť až po skončení měření.

```tcsh
./beta.sh monitor
./beta.sh report
service adaptive_sqm onehealth
```

Pošli výstup verify, doctor, závěr test9, obě označená měření, report
a onehealth. Přidej rychlosti a latenci ze speedtestu.
Zachovej celé pole interval_costs včetně commands_by_phase, inner_checks a broker_thread_cpu_pct.
Pokud nebyl žádný zápis, nula ověření je očekávaná. Nevyvolávej zápis ručně.
Pro posouzení stability zopakuj měření při zátěži ještě jednou. Odstraň veřejné
adresy, názvy zařízení a identifikátory relací. Užitečný je ještě report
po 12–24 hodinách. Při první zkoušce neodpojuj WAN přes vzdálené SSH.

## Běžný návrat z devítky na osmičku

Spusť `./beta.sh plan9`. Při `action=back8` a `interrupted=false`
zopakuj krok 2 pro devítku, pak použij následující příkaz a celý krok 4.

```tcsh
./beta.sh back8
```

Obnoví se kód a web osmičky. Poslední platné nastavení včetně změn z devítky
zůstane zachované. Příkaz `rollback` patří k RC40. Archiv nerozbaluj do systému.

## Přerušené SSH nebo výpadek proudu

Neaktualizuj checkout a nic nemaž. Nech případný běžící proces dokončit.
Službu zatím nespouštěj.

```tcsh
cd /root/AdaptiveSQM
service adaptive_sqm onestatus
./beta.sh plan9
```

Pouze při zastavené službě, `interrupted=true` a `recovery=back8`
spusť `./beta.sh back8` a pokračuj krokem 4. Správce ověří oba konce
zaznamenané transakce a vrátí osmičku. Z neúplné instalace zálohu nevytváří.
Při `interrupted=false` zjisti přes `./beta.sh verify`, která verze je
nainstalovaná. Při neznámé změně nebo chybě ověření nic nepřepisuj ručně.
