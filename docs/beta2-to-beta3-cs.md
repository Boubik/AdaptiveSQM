# Přechod mezi Betou 2 Editor a Betou 3 lab

**Probíhající měření Bety 2 nech doběhnout.** Tento postup je určen pro servisní
okno na odděleném OPNsense s přístupem ke konzoli. Přechod ani testy samy
nespouštějí a nezastavují službu. Používej důvěryhodný Git checkout pod
`/root/AdaptiveSQM`. Příkazy fungují v běžném shellu OPNsense bez přepnutí do sh.

| Směr | Příkaz při zastavené službě | Výsledná revize |
| --- | --- | --- |
| Beta 2 Editor → Beta 3 lab | `./beta.sh beta3` | `32877c34a7d8370f5848f1a165f98fae05e0ec1b` |
| Beta 3 lab → Beta 2 Editor | `./beta.sh beta2` | `95bf6df2bd5d2733a94ae4534889a48b333dd865` |
| Přerušená výměna těchto editorů → Beta 2 Editor | `./beta.sh beta2` po kontrole záznamu | stejná Beta 2 Editor |

Platí pro FreeBSD 15.1-RELEASE amd64 a instalaci migrovanou z izolované
RC40. Na testovacím stroji je nutný Python 3 a OpenSSL s Ed25519.
Rust ani Cargo nejsou potřeba. Správce kontroluje SHA-256 balíčků. Před
přechodem na trojku ověří také [laboratorní podpis](beta3-lab-cs.md).
Důvěra začíná nezávislým ověřením Git revize správce. Jde o vývojovou
větev. Nepoužívej `install.sh` ani ruční rozbalení přes živou instalaci.

## 1. Příprava po skončení měření

Měj bezpečně uloženou externí zálohu systému, konfigurace OPNsense a RC40.
Dostupnost konzole ověř před ukončením služby. Při chybě kteréhokoli kroku
zastav postup. Po aktualizaci porovnej HEAD s očekávaným commitem správce.

```tcsh
cd /root/AdaptiveSQM
git status -sb
./beta.sh update && git rev-parse HEAD
```

Až po ověření pracovní kopie proveď kontroly.

```tcsh
./beta.sh status
./beta.sh plan3
./beta.sh check2
./beta.sh test3
```

`plan3` pouze čte instalaci, vypíše cíl a seznam měněných cest.
Při přechodu na trojku očekávej `action=beta3`, zdroj `95bf6df2bd5d`,
`settings_pending=false`, `rc40_backup_verified=true`, `autostart=NO`.
Zaznamenej profil a `settings_generation`. Plán nepotvrzuje stav linky.
Pokud dvojka ještě běží, ulož výsledek `check2` pro srovnání po přechodu.
U již zastavené služby měření přeskoč. Kvůli němu službu nespouštěj.
`test3` vyzkouší výměnu v dočasných kořenech a spustí testy balíčku
s virtuálním shaperem. Zatíží procesor a disk. Vyžaduj dokončení bez chyb
a závěrečné `"offline": true`. Pouze simulaci výměny spustí `./beta.sh selftest3`.

## 2. Zastavení a kontrola

Zavři otevřené formuláře Settings. Ověř dostupné místo v /root pro
soukromou zálohu a dočasnou obnovu. Nepřepínej profil ani pravidla firewallu.

```tcsh
df -h /root
/usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
service adaptive_sqm onestatus
service adaptive_sqm onedoctor
ipfw sched show
```

`onestatus` má hlásit zastavení a vrátit 1. Vyžaduj úspěšný doctor bez
žurnálu a návrat obou limitů na nakonfigurované hodnoty. Při neshodě
nepokračuj. Zastavení může změnit limity a ukončí aktuální relaci.

## 3. Přechod na trojku

```tcsh
./beta.sh beta3
```

Správce pod zámky ověří identitu a dvě shodná pozorování shaperu před
zálohou i po ní. Vytvoří samostatnou zálohu v /root, přehraje soubory do
dočasné složky a porovná obsah, oprávnění a otisk archivu. Výstup obsahuje
`backup`, `sha256`, `verified=true` a `service_started=false`. Záloha
obsahuje i citlivý config.xml. Uchovej ji mimo Git a chraň jako hesla.
Opakování na již nainstalovaném cíli neprovádí novou výměnu ani zálohu.

## 4. Kontrola obou směrů

```tcsh
./beta.sh verify
service adaptive_sqm onedoctor
ipfw sched show
```

Porovnej `installed` s tabulkou, stejný profil, generaci, identitu shaperu
a limity. U zastavené služby je `ready=false` očekávané. Při úspěchu
spusť službu ručně. Počkej na kalibraci a teprve při `ready=true` měř.

```tcsh
service adaptive_sqm onestart
service adaptive_sqm onehealth
```

```tcsh
./beta.sh check3
./beta.sh report
```

Po návratu na dvojku nahraď `check3` příkazem `./beta.sh check2`.
Každý příkaz ověří konkrétní instalaci, počká až 120 sekund na připravenost
a poté změří minutu. Celkový čas může být delší kvůli čekání na čerstvé
vzorky. Kontroluje aktivní izolovaný režim, profil, UUID, stejnou relaci,
kalibraci a oprávnění workeru. Sleduj také `native_start` a `native_end`.

- `passed` znamená, že měřený interval prošel. Při nulovém počtu zápisů
  výsledek neověřuje regulaci pod zátěží ani obnovu WAN.
- `inconclusive` znamená například čekání na WAN, kalibraci nebo výměnu
  workeru. Ověř `onehealth` a při stabilním stavu měření zopakuj.
- `review` vyžaduje kontrolu pole `alerts` a reportu. Příčinou může být
  méně než 50 vzorků za minutu, přes 5 % jednoho jádra pro broker,
  chybějící údaje o limitech nebo přechod na náhradní měření.
- `STOP` vyžaduje kontrolu skutečného stavu a výpisu chyby. Při neshodě
  revize, profilu či relace nepovažuj výsledek za platné srovnání.
  Žádná z těchto kontrol nemění limity, službu ani verzi.

Obnov přehled bez cache a zkontroluj označení sestavení a hodnoty. Verze
základního jádra 1.22.0-rc13 je pro obě Bety stejná. Rozlišuj je podle
`installed` a názvu kanálu.

## 5. Návrat na dvojku

Nejprve zopakuj kontrolu plánu a krok 2. U čisté trojky očekávej
`action=beta2`. Se zastavenou službou proveď jen následující příkaz
a potom zopakuj krok 4.

```tcsh
./beta.sh beta2
```

Vznikne záloha trojky. Návrat zachová poslední uložené nastavení, včetně
změn z trojky. U instalace s webem se použije Beta 2 Editor s přehledem
cards-v2 i při původně starším vzhledu. Instalace bez webu zůstane bez webu.
Původní záloha RC40, historie, účty, vazby, konfigurace WAN a binárka
workeru zůstávají na místě. Teprve ze zastavené ověřené dvojky lze použít
[samostatný návrat na RC40](beta-checkout-cs.md#později-v-servisním-okně).
Ten obnoví původní nastavení RC40 a zahodí pozdější změny profilu.

## Přerušení nebo chyba

Po ztrátě SSH se nejdřív znovu připoj a zjisti skutečný stav. Nepouštěj
výměnu souběžně s původním procesem. Odpojení samo nepotvrzuje selhání.

```tcsh
cd /root/AdaptiveSQM
service adaptive_sqm onestatus
./beta.sh plan3
./beta.sh status
```

U dokončené instalace zkontroluj `installed`. Plán vždy ukazuje další
možný směr. Pokud je cílová verze už na místě, pokračuj kontrolou v kroku 4.
Pokud služba již běží, neopakuj start. Při přerušené výměně ponech službu
zastavenou.
U neúplné operace status správně odmítne potvrdit instalaci. Pokud plán
vrátí `interrupted=true` a `recovery=beta2`, ověř na konzoli, že služba
neběží. Spusť `./beta.sh beta2` a krok 4. Při obnově správce vyžaduje
odpovídající záznam a známé soubory. Z neúplné instalace novou zálohu
nevytváří. Počítej s původní zálohou v /root. Při neshodě nic ručně
nepřepisuj a nemaž žurnál, zámky ani PID. Použij konzoli a externí zálohu.
