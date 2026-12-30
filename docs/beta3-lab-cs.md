# AdaptiveSQM Beta 3 pro offline zkoušky

Běžící Betu 2 ponech beze změny. Správce v Git checkoutu nadále nabízí
Betu 2 Editor. Archiv z revize `32877c34a7d8370f5848f1a165f98fae05e0ec1b`
je samostatný testovací sestavovací výstup pro FreeBSD 15.1 amd64.
Přechod z Bety 2 zajišťuje [novější správce v Gitu](beta2-to-beta3-cs.md). Nemění verzi základního jádra 1.22.0-rc13.
Používá stejnou binárku Rust jako Beta 2, změny obnovy jsou v brokeru.

## Obnova při výpadku

Při dočasné ztrátě rozhraní nebo IPv4 před odesláním dalšího požadavku
během nepotvrzeného zvýšení se ukončí worker. Broker dál kontroluje
zdroj konfigurace, živou dvojici shaperů a přesný žurnál. Během čekání
neprovádí regulační zápisy. Delší výpadek prodlouží interval z 2 na 5 sekund.
Nový výpadek vynuluje počet úspěšných kontrol. Po dvou čerstvých kontrolách
s alespoň dvěma odpověďmi ze tří a ověření původní trasy, oprávnění,
čítačů a vlastnictví smí běžný postup vrátit zkoušený limit právě jednou.
Původní pokus se nezapočte jako zisk. Worker začne s novým měřením.

Změna identity, trasy nebo generace během nepotvrzeného zvýšení, rozpor
čítačů či nejasný výsledek zápisu neumožňují automatické převzetí.
Zkontroluj žurnál a stav shaperu. Ruční čisté zastavení má samostatná
pravidla pro obnovu výchozích limitů. Výpadek s novou adresou PPPoE
proto vyžaduje samostatný test. Nezaměňuj ho s návratem stejné trasy.

## Ověření archivu

Jen na odděleném testovacím stroji. V Git checkoutu lze před rozbalením
zkontrolovat podpis. Ověř otisk souboru veřejného klíče i nezávislou cestou.
Jednorázový laboratorní klíč neslouží jako důvěryhodný vydavatelský klíč.

```tcsh
cd rust/beta/download
../verify_lab.sh AdaptiveSQM-Beta3-lab.tar.gz Beta3-lab.sig Beta3-lab.pem 2aac02c14da6e0dfa5ff9bcdfecd05a0081ee557c6e5bc5581fa8667041a5920
```

SHA-256 archivu je `547143ad49b25fb0b39645dfb424c876e309276963ce1b8e84b82d2af6c9edc8`.
Po úspěšném ověření spusť pouze offline test v soukromé dočasné složce
na čistém FreeBSD s Pythonem v /usr/local/bin a nástrojem procstat.
Při jakékoli chybě zastav postup.

```tcsh
set lab = `mktemp -d /root/asqm-lab.XXXXXXXX`
tar -xzpf AdaptiveSQM-Beta3-lab.tar.gz -C "$lab"
cd "$lab/AdaptiveSQM-Beta"
/usr/local/bin/python3 -I -S -B scripts/native_boot_capability.py
sh rust/beta/smoke.sh
```

## Výsledky

- FreeBSD 15.1-RELEASE-p8 amd64 v QEMU bez síťové karty. Všech 13 scénářů
  prošlo, oba směry po sedmi kontrolách s jedním návratem. Procstat ověřil
  UID/GID, Capsicum, práva tří deskriptorů a nepřítomnost řídicího terminálu.
  Dvě čtení identifikátoru startu se shodovala. Test v dočasném kořeni zavedl
  64 souborů, odmítl upravený worker a odebral 63 souborů. Metadata verze zůstala.
- Dvě sestavení se stejnou binárkou dala shodný archiv. OpenSSL ověřil
  podpis a odmítl odlišný otisk i pozměněný archiv.
- Linux, Python. Z 1787 testů prošlo 1786, vynechán test změny oprávnění
  vyžadující root. Samostatně prošly dva testy párového porovnání, dlouhá
  obnova WAN, 43 testů správce, 6 kontrol laboratoře a Node testy webu
  včetně blokace startu při nedokončeném uložení.
- Zrychlená simulace publikování za 72 hodin zpracovala 220 320 vzorků,
  1 728 pauz a 432 simulovaných obnov. Neměří stabilitu routeru ani kvalitu WAN.

## Co je v Git checkoutu navíc

Správce po zastavení služby podporuje `./beta.sh backup` i pro ověřenou
Betu 2 Editor po dokončeném uložení. Archiv pod /root obsahuje citlivý
config.xml, RC, soubory instalace, vazby a původní záznam RC40.
Chraň jej jako hesla a nekopíruj do Git. Ověření obnoví obsah a práva do
dočasného adresáře. Nezahrnuje úplnou obnovu firewallu, účtů ani historie.
Při probíhajícím měření zálohu tímto příkazem nespouštěj.

[Porovnání se statickým FQ-CoDel](validation.md#paired-application-measurements)
vyžaduje párová aplikační data. Zatím máme syntetické ověření výpočtu.

## Před přechodem na Betu 3

Zbývá živá zkouška přechodu z Bety 2 i návratu na dvojku,
obnova ze skutečné zálohy, balíček pro pkg a trvalý podpis vydavatele.
Čistá instalace bez migračního záznamu RC40 zatím nemá plnohodnotný editor.
Na samostatném OPNsense ověř role, CSRF, configd, výpadky PPPoE a IPFW pod
zátěží, reload a skutečný reboot. Autostart zůstává vypnutý.
[Kontrolní seznam před vydáním](beta-release-review-cs.md) zůstává v platnosti.
