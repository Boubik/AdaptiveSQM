# AdaptiveSQM – Beta 4 ↔ Beta 5 přes SSH

Pro instalaci migrovanou z RC40 na FreeBSD 15.1 amd64. Příkazy fungují v
běžném shellu roota. Během měření nech čtyřku běžet. Následující postup
je určený pro pozdější servisní okno s přístupem ke konzoli. Při chybě nebo
neshodě zastav postup. Nikdy nerozbaluj archiv přes běžící instalaci.

| Verze | Revize instalace |
| --- | --- |
| Beta 4 | `2afa9859f589965999fef6dbdc058affde691e18` |
| Beta 5 | `26971265c46955c434f400011dd894f63792c337` |

## Ověření checkoutu

```tcsh
cd /root/AdaptiveSQM
git status -sb
git remote -v
```

Očekávej čistou větev `feature/2.0-rust-beta` a origin
`https://github.com/Boubik/AdaptiveSQM.git`. Aktualizace změní pouze checkout.

```tcsh
./beta.sh update && git rev-parse HEAD
```

Před spuštěním nových příkazů ověř přesný commit správce z důvěryhodného
zdroje. Bude novější než revize instalací. Správce kontroluje SHA-256
archivů a při přechodu na pětku také podpisy Ed25519 obou verzí. Jde o
jednorázové laboratorní klíče. Důvěra začíná ověřeným checkoutem.

```tcsh
./beta.sh status
./beta.sh plan5
df -h /root
./beta.sh check4
./beta.sh test5
```

`plan5` pouze čte stav. Pro přechod očekávej `action=beta5`,
`interrupted=false`, `settings_pending=false`, `rc40_backup_verified=true`
a `autostart=NO`. Poznamenej si profil, generaci nastavení, shaper ID a
limity. U běžící služby požaduj `ready=true` a `check=passed`. Pro návrat
očekávej `action=back4` a místo `check4` použij `./beta.sh check5`.
U zastavené služby měření vynech. Testy zatíží CPU a disk, spusť je až po
ukončení srovnávacího měření. Vyžaduj `PASS` a `"offline": true`.
Samostatný test výměny v dočasných adresářích je `./beta.sh selftest5`.
Při timeoutu nepokračuj. V klidu spusť `./beta.sh timing5` pro časování
startů izolovaného workeru nad virtuálními daty. Limit IPC je dvě sekundy.
Diagnostika nenahrazuje úspěšný `./beta.sh test5`.

## Zastavení a samostatná záloha v obou směrech

Zavři Settings. Během výměny neměň konfiguraci OPNsense, WAN ani shaper.
Ulož aktuální konfiguraci OPNsense a původní zálohu RC40 bezpečně mimo router.

```tcsh
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
ipfw sched show
```

Ověř zastavení (onestatus běžně vrátí 1), úspěch doctoru, nepřítomnost
recovery journalu a obnovení obou nakonfigurovaných limitů.

```tcsh
./beta.sh backup
```

Vyžaduj `verified=true`. Ulož si vrácenou cestu `backup` a otisk `sha256`.
Archiv v `/root/ASQM-Beta4-…/beta4.tar.gz` nebo `/root/ASQM-Beta5-…/beta5.tar.gz`
obsahuje i citlivý `config.xml`, soubory služby a zálohu RC40. Chraň ho
a ověř otisk kopie uložené mimo zařízení. Archiv neposílej do chatu ani do Gitu.

## Výměna

Zvol pouze jeden směr. **Z Bety 4 na Betu 5** použij

```tcsh
./beta.sh beta5
```

**Z Bety 5 zpět na Betu 4** po stejných kontrolách a zastavení použij

```tcsh
./beta.sh back4
```

Oba směry před změnou automaticky vytvoří další ověřenou zálohu zdrojové
verze a zkusí obnovu v soukromé složce. Při výměně očekávej `verified=true`,
`service_started=false` a cílovou revizi. Opakování na již dosaženém cíli
nic nemění. Návrat obnoví kód a web čtyřky a zachová poslední platné nastavení
včetně změn provedených v pětce. Příkaz `rollback` patří k návratu na RC40.

## Kontrola před spuštěním

```tcsh
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Zkontroluj revizi, profil, generaci, zálohu RC40, vypnutý autostart, úspěch
doctoru a stejné identifikátory a limity jako po zastavení. U zastavené služby
je `ready=false` v pořádku. Teprve po shodě službu spusť.

```tcsh
service adaptive_sqm onestart
service adaptive_sqm onehealth
```

Po kalibraci požaduj `ready=true`. Na pětce spusť

```tcsh
./beta.sh check5
./beta.sh report
```

Po návratu na čtyřku nahraď `check5` příkazem `./beta.sh check4`.
Při `inconclusive` zkontroluj stabilitu relace, při `review` projdi výstrahy.
Podrobnosti měření jsou v [poznámkách k Betě 5](beta5-lab-cs.md).

## Přerušené SSH nebo výpadek proudu

Neaktualizuj checkout, nemaž záznamy a nespouštěj službu. Pokud původní
proces ještě pracuje, nech ho dokončit. Poté zjisti stav.

```tcsh
cd /root/AdaptiveSQM
service adaptive_sqm onestatus
./beta.sh plan5
```

Jen při zastavené službě a kombinaci `interrupted=true`, `recovery=back4`
použij `./beta.sh back4`. Obnova ověřuje obě sady souborů proti záznamu
transakce a vrací čtyřku. Z neúplné instalace novou zálohu nevytváří.
Pokračuj kontrolami před spuštěním. Při `interrupted=false` ověř instalaci
přes `./beta.sh verify`. Pokud správce hlásí neznámou změnu, nic ručně
nepřepisuj a prověř odchylku z konzole.
