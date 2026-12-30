# AdaptiveSQM – přechod Beta 3 ↔ Beta 4 přes SSH

Platí pro migrovanou Betu 3 na OPNsense s FreeBSD 15.1 amd64.
Příkazy fungují v běžném shellu roota. Procházej jednotlivé bloky postupně.
Při jakékoli chybě zastav postup. Během měření nech běžet trojku.
Na výměnu si vyhraď servisní okno, zajisti přístup ke konzoli a měj mimo
zařízení uloženou aktuální konfiguraci OPNsense i původní zálohu RC40.

| Směr | Příkaz při zastavené službě | Výsledná revize instalace |
| --- | --- | --- |
| 3 → 4 | `./beta.sh beta4` | `2afa9859f589965999fef6dbdc058affde691e18` |
| 4 → 3 | `./beta.sh back3` | `32877c34a7d8370f5848f1a165f98fae05e0ec1b` |

## Příprava

```tcsh
cd /root/AdaptiveSQM
git status -sb
git remote -v
```

Očekávej čistou větev `feature/2.0-rust-beta` a origin
`https://github.com/Boubik/AdaptiveSQM.git`. Aktualizace mění pouze checkout.

```tcsh
./beta.sh update && git rev-parse HEAD
```

Před spuštěním nových skriptů porovnej HEAD s nezávisle získaným commitem
správce. Je novější než obě revize instalace v tabulce. Podpisy Ed25519
jsou laboratorní a mají jednorázové klíče. Důvěra začíná u ověřeného checkoutu.
Nepoužívej `install.sh`, `apply`, `rollback` ani ruční rozbalování do systému.

```tcsh
./beta.sh status
./beta.sh plan4
./beta.sh check3
df -h /root
```

U běžící trojky očekávej `ready=true`, `action=beta4`, `interrupted=false`,
`settings_pending=false`, `rc40_backup_verified=true`, `autostart=NO` a
`check=passed`. Poznamenej si profil, generaci nastavení a výchozí limity
shaperu. Při návratu očekávej `action=back3` a pro běžící čtyřku používej
`./beta.sh check4`. Pokud je služba už zastavená, měření vynech.

```tcsh
./beta.sh test4
```

Nech doběhnout testy na dočasných kopiích a kontrolu sandboxu s virtuální
linkou. Očekávej `PASS` a závěrečné `"offline": true`. Test může zatížit
CPU a disk. Pro samostatný test migrace slouží `./beta.sh selftest4`.
Při timeoutu nepřecházej dál. V klidu spusť `./beta.sh timing4`.
Měří čekání na potvrzení připravenosti přes IPC, včetně výměn workeru.
Při chybě vypíše pořadí startu a čas. Limit zůstává dvě sekundy.

## Zastavení a záloha

Zavři Settings. Neměň konfiguraci systému, WAN ani shaper během výměny.

```tcsh
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
ipfw sched show
```

Zastavení ukončí aktuální relaci. Vyžaduj hlášení o zastavené službě
(u onestatus očekávej návratový kód 1), úspěšný doctor bez recovery journalu
a návrat obou limitů na nakonfigurované hodnoty. Při neshodě nepokračuj.

Před výměnou můžeš pořídit i samostatnou kopii pro uložení mimo zařízení.

```tcsh
./beta.sh backup
```

Vyžaduj `verified=true`. Ulož si cestu `backup` a `sha256`. Soubor pod
`/root/ASQM-Beta3-…/beta3.tar.gz` obsahuje instalaci, konfiguraci, původní
zálohu RC40 a citlivý `config.xml`. Záloha není úplný obraz firewallu.
Nesdílej ji v chatu ani v Gitu. Kopii mimo zařízení chraň a ověř její SHA-256.

## Výměna

Použij pouze příkaz pro zvolený směr z tabulky. Při přechodu na čtyřku spusť

```tcsh
./beta.sh beta4
```

Při běžném návratu po stejných kontrolách a zastavení použij místo něj

```tcsh
./beta.sh back3
```

Oba směry automaticky vytvoří novou ověřenou zálohu zdrojové verze.
Správce ověří obnovitelnost souborů v soukromé složce, identitu a stabilitu
shaperu. Při skutečné výměně očekávej `verified=true`, `service_started=false`
a cílovou revizi. Opakování na již dosaženém cíli nic nepřepíše. Návrat
obnoví kód a web trojky, zachová poslední platné nastavení včetně změn
provedených ve čtyřce. Nepřepisuje globální konfiguraci OPNsense.

## Kontrola před spuštěním

```tcsh
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Ověř revizi z tabulky, profil, generaci nastavení, zálohu RC40, vypnutý
autostart, úspěch doctoru, stejné shaper ID a limity. U zastavené služby je
`ready=false` normální. Až po shodě službu spusť ručně.

```tcsh
service adaptive_sqm onestart
service adaptive_sqm onehealth
```

Po kalibraci požaduj `ready=true`. Na čtyřce spusť

```tcsh
./beta.sh check4
./beta.sh report
```

Na trojce nahraď `check4` příkazem `./beta.sh check3`. Při `inconclusive`
ověř zdraví a stabilitu relace, při `review` zkontroluj upozornění.
Živou zátěž a výpadek WAN testuj zvlášť.

## Po přerušení SSH nebo napájení

Neměň checkout, nemaž záznamy a nespouštěj službu. Zkontroluj stav procesu
a plán. Pokud původní proces ještě pracuje, nech ho dokončit.

```tcsh
cd /root/AdaptiveSQM
service adaptive_sqm onestatus
./beta.sh plan4
```

Pouze při zastavené službě a přesné kombinaci `interrupted=true` a
`recovery=back3` spusť `./beta.sh back3`. Obnova ověřuje obě sady souborů
proti záznamu transakce. Z částečného stavu novou zálohu nevytváří.
Pokračuj kontrolami před spuštěním trojky. Při `interrupted=false` ověř
instalaci přes `./beta.sh verify`. Pokud plán odmítne cizí soubory nebo
záznam, zastav postup a diagnostikuj odchylku z konzole.
