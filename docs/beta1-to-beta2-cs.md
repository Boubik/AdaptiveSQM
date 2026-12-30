# Přechod z Bety 1 na Betu 2 přes SSH

Platí pro migrovanou Betu 1 s webem RC40 na OPNsense s FreeBSD 15.1 amd64.
Použij SSH z LAN, účet root a měj dostupnou nezávislou konzoli. Připrav
úplnou zálohu systému nebo snapshot pro případ ztráty přístupu. Zachovej
původní zálohu RC40 mimo Git. Po dobu zásahu neprováděj jiné změny OPNsense.

**Kroky 1 a 2 nechají službu běžet.** Krok 3 ukončí aktuální měření.
Postupuj po blocích. Při chybě nebo odlišném výsledku nepokračuj do dalšího
kroku. Při novém přihlášení znovu spusť samostatně `sh` a přejdi do
`/root/AdaptiveSQM`. Znaky výzvy shellu nekopíruj.

## 1. Aktualizuj pouze Git

Nejdřív ukonči monitor nebo watch. V konzoli OPNsense otevři volbu 8 a spusť

```sh
sh
```

Potom vlož celý blok.

```sh
cd /root/AdaptiveSQM &&
git status -sb &&
git remote -v &&
sh beta.sh update &&
git rev-parse HEAD
```

Očekávej čistou větev `feature/2.0-rust-beta` a HTTPS origin
`https://github.com/Boubik/AdaptiveSQM.git`. Před spuštěním nového kódu
porovnej celý HEAD s revizí předanou k tomuto návodu. Pokud se větev mezitím
posunula, nejprve prověř novější změny. Nepoužívej reset ani install.sh.

## 2. Zkontroluj Betu 1 a testy

```sh
sh beta.sh status &&
service adaptive_sqm onehealth &&
sh beta.sh report
```

Vyžaduj `channel=Beta 1`, `installed=eba5b074e13f887158b8c95875e56e8f52faa4ca`,
`web=RC40`, `candidate=95bf6df2bd5d2733a94ae4534889a48b333dd865`,
`rc40_backup_verified=true`, `ready=true` a `autostart=NO`.
Při `web=absent` se web nenainstaluje. Příznak zálohy potvrzuje jen
záznam původní migrace. Poznamenej si profil, aktivní WAN, UUID a výchozí
rychlosti obou shaperů z konfigurace OPNsense. Aktuální limity pod zátěží
se mohou lišit. Ulož si report pro porovnání. Mimo měřený interval spusť

```sh
df -h /root
sh beta.sh test
```

Vyžaduj dost místa pro dočasné soubory i zálohu, 39 testů s výsledkem OK,
offline PASS a `"offline": true`. Test může trvat několik minut.
Ověřuje i Capsicum, transakce a virtuální provoz. Živý WAN nepřepíná.

## 3. Zastav službu bez uložení naměřených limitů

Zavři staré stránky AdaptiveSQM. Až skončí současný test, spusť

```sh
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
```

Po úspěšném zastavení zkontroluj jednotlivě

```sh
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
ipfw pipe show
ipfw sched show
```

U onestatus je teď očekávaný návratový kód 1 a výslovně zastavená služba.
Vyžaduj čistou diagnostiku a návrat obou rychlostí na výchozí hodnoty.
Při nejasnostech nepokračuj. Nemaž PID ani soubory obnovy.

## 4. Vytvoř a ověř zálohu Bety 1

```sh
sh beta.sh backup
```

Počkej na `verified=true`. Příkaz pod zámky porovná obsah a oprávnění
souborů v archivu se zdroji. Vypíše cestu, počet souborů a SHA-256.
Každý běh vytvoří nový soukromý adresář mimo Git. Archiv obsahuje
spravované soubory Bety 1 včetně webu, nastavení služby, vazby, identitu,
záznam migrace RC40, případnou politiku rychlého měření a **celý citlivý
/conf/config.xml**. Historie, logy a zbytek systému v něm nejsou.
Nezveřejňuj ho. Soubor backup.partial po chybě není platná záloha.

V témže shellu vlož na výzvu celou cestu z pole backup bez uvozovek.

```sh
printf 'Cesta k beta1.tar.gz > ' &&
read -r archive &&
test -f "$archive" &&
test "$(sha256 -q "$archive")" = "$(awk 'NR==1 {print $1}' "$(dirname "$archive")/SHA256")" &&
tar -tzf "$archive" >/dev/null &&
echo 'Zaloha OK'
```

Vyžaduj Zaloha OK. Na důvěryhodném počítači zkopíruj celý adresář
přes SCP nebo SFTP. V příkladu nahraď LAN adresu a název adresáře
skutečnými hodnotami. V Linuxu ověř kopii takto

```sh
umask 077
scp -r root@ADRESA_LAN:/root/ASQM-Beta1-XXXXXXXX . &&
cd ASQM-Beta1-XXXXXXXX &&
sha256sum -c SHA256
```

Porovnej také SHA-256 s výstupem z SSH. Archiv nerozbaluj do živého systému.
Při zrušení přechodu ještě před apply lze po ověření původní Bety 1 přes
`sh beta.sh verify` a čistém onedoctor službu znovu ručně spustit.

## 5. Přepni instalaci

Zpět v SSH na firewallu spusť

```sh
cd /root/AdaptiveSQM &&
sh beta.sh apply &&
sh beta.sh verify &&
service adaptive_sqm onedoctor &&
ipfw sched show
```

Očekávej `service_started=false` po apply, `channel=Beta 2 Editor`,
`installed=95bf6df2bd5d2733a94ae4534889a48b333dd865`, `web=OPNsense`,
stejný profil, `settings_generation=0`, `settings_pending=false`,
`rc40_backup_verified=true` a `autostart=NO`. Zkontroluj výchozí limity.
Před startem nevyžaduj ready. Neopakuj migrate ani fast.

## 6. Otestuj web ještě před startem

Přihlas se do obvyklého HTTPS rozhraní OPNsense přes LAN. V Services →
AdaptiveSQM → Settings (`/ui/adaptivesqm/index/settings`) načti novou
stránku bez cache. Při starém vzhledu, chybě API nebo odlišných údajích
nic neukládej. Ověř přes SSH stav a oprávnění účtu.

- Zkontroluj **Stopped**, profil, WAN, cíle ICMP a limity. Prázdná WAN
  znamená automatický výběr. Ověř jednotlivou nápovědu i **full help**.
- Vyber jiný profil a použij **Discard changes**. Původní profil se musí vrátit.
- Zadej do Minimum download 150 a Maximum download 100. Musí se zobrazit
  chyba a Save musí zůstat neaktivní. Použij **Discard changes**.
- Znovu spusť `sh beta.sh status`. Generace musí být stále 0.

**Volitelný test skutečného zápisu** prováděj pouze při zastavené službě.
Při výchozím Performance zvol Balanced a potvrď Save. Znovu načti stránku,
zkontroluj přes SSH `sh beta.sh status` a očekávej balanced a generaci 1.
Vrať Performance a ulož. Ověř performance, generaci 2, settings_pending=false,
zastavenou službu a čisté `service adaptive_sqm onedoctor`. Ostatní pole
ponech beze změny. Za běhu **Save and restart** ukončuje měřenou relaci.

## 7. Spusť Betu 2 a porovnej web s SSH

```sh
service adaptive_sqm onestart &&
service adaptive_sqm onestatus
```

Počkej na kalibraci. Při čekání na baseline zopakuj onehealth bez restartu.

```sh
service adaptive_sqm onehealth
```

Až bude ready, spusť

```sh
sh beta.sh status &&
pgrep -x asqm-worker &&
sh beta.sh monitor &&
sh beta.sh report
```

Očekávej jedno PID workeru, running, ready, funkční sondy a baseline.
V minutovém monitoru hledej passed, prázdné alerts, Capsicum na obou
koncích, tři deskriptory a aktivní nativní měření. Při review nejdřív
vyhodnoť upozornění. Bez zátěže může být počet zápisů nulový.
Servisní vrstva dál hlásí 1.22.0-rc13. Verzi Bety ověř přes status a web.

| Stránka v Services → AdaptiveSQM | Kontrola |
| --- | --- |
| Overview – `/ui/adaptivesqm` | Beta 2, build 95bf6df2bd5d, rostoucí doba relace a vzorky, aktuální provoz, oba limity a odezvy. Ověř Refresh a automatickou obnovu. |
| Settings – `/ui/adaptivesqm/index/settings` | Po obnovení Running a původní profil. Během měření neklikej na Stop ani Save and restart. |
| Diagnostics – `/ui/adaptivesqm/index/diagnostics` | Porovnej WAN, stav a dostupná data s SSH. |
| Log File – `/ui/adaptivesqm/index/logs` | Ověř načtení bez chyby a absenci opakovaných chyb nebo restartů. |

Pokud máš účet pouze pro Overview, ověř v samostatné relaci, že nemá
přístup k Settings. Přes web neupravuj oprávnění během testu.
Pro porovnání zopakuj report při podobné zátěži jako na Betě 1 a po 24 a 72
hodinách. Sleduj kadenci, CPU, fallbacky, změny limitů a odezvu pod zátěží.
Volitelně použij `sh beta.sh watch` na hodinu s otevřeným SSH.

## Při problému

Pokud selhal pouze web, nejdřív porovnej `sh beta.sh status` a
`service adaptive_sqm onehealth`. Neopakuj naslepo zápis ani start.
Po přerušené výměně ponech službu zastavenou. Zkontroluj stav přes SSH.

**Rollback vrací RC40**, včetně původního webu a nastavení. Změny
uložené v Betě se do něj nepřenášejí. Je-li služba spuštěná, nejprve
zopakuj krok 3. Po potvrzení zastavení a bezpečného stavu shaperů spusť

```sh
cd /root/AdaptiveSQM &&
sh beta.sh rollback &&
sh beta.sh verify &&
service adaptive_sqm onedoctor &&
ipfw sched show
```

Vyžaduj RC40 `c981364`, web RC40, původní konfiguraci a čistou diagnostiku.
Teprve potom spusť `service adaptive_sqm onestart` a po kalibraci
`service adaptive_sqm onehealth`. Při odmítnutí obnovy nic ručně nepřepisuj,
ponech žurnály a použij konzoli a úplnou systémovou zálohu.
Případnou novou migraci na Betu 1 řeš v samostatném okně podle
[průvodce správou](beta-checkout-cs.md).
