# Přechod z RC40 na Rust Betu přes SSH

Balíček ASQM-switch obsahuje původní jádro z c981364, ověřenou Betu
eba5b07 a nástroj pro výměnu souborů při zastavené službě. Oba zdrojové
stromy jsou jen podklady. V systému poběží vždy jen jedna služba.
Příkazy spouštěj jako root v /bin/sh ze složky ASQM-switch rozbalené
přes tar -xzpf do nového soukromého adresáře pod /root. Před rozbalením
zkontroluj SHA-256 z nezávislého předání. Adresář si nech pro návrat.
Nevkládej do něj logy ani jiné soubory. Nepoužívej běžný install.sh.

## 1. Za běhu RC40

    sh beta.sh check
    service adaptive_sqm onestatus

Kontrola pouze čte soubory. Vyžaduje FreeBSD 15.1 amd64, nainstalovaný
kód odpovídající 1.21.0-rc40, aktivní režim isolated s intervalem 1 s,
uloženou vazbu a servisní identitu. Ověř v onestatus i skutečný režim.
Jestli kontrola selže, nech RC40 běžet. Nepřepisuj soubory ručně.
Na nezatíženém stroji můžeš provést místní test v dočasném adresáři.

    sh beta.sh test

Očekávej 18 testů výměny a PASS z 11 scénářů s virtuálním shaperem.
Test vyžaduje volné místo v /tmp a krátce zatíží CPU. Nespouští druhou
službu. Před odstávkou dokonči případné měření RC40, ulož výsledek,
zálohu konfigurace OPNsense a snapshot systému. Měj funkční konzoli
nezávislou na WAN. Při jediném přístupu přes vzdálenou WAN zůstaň u kontroly.

## 2. Během odstávky

Poznamenej si nastavené statické rychlosti a stav front. Následující
zastavení vynechává automatické uložení naučených rychlostí do XML.

    /usr/local/etc/rc.d/adaptive_sqm onestop without-promotion
    service adaptive_sqm onestatus
    service adaptive_sqm onedoctor
    ipfw pipe show
    ipfw sched show

Očekávej stopped (návratový kód 1), čistou diagnostiku a návrat obou
rychlostí na nastavené hodnoty. Při nejistotě zastav postup. Nemaž žurnál
ani PID. Po ověření spusť jednotlivě a vyžaduj u každého kroku úspěch.

    sh beta.sh apply
    sh beta.sh verify
    service adaptive_sqm onedoctor

Apply získá zámky instalátoru, správy, dohledu a zápisů. Ověří servisní
identitu a dvakrát porovná živý shaper s konfigurací. Nevytváří účty,
nezapisuje do IPFW ani config.xml a samo službu nespouští. Dočasně
vypne autostart. Původní rc fragment, metadata a volba měření se uloží
do soukromého /var/db/adaptive_sqm/rc40-switch.json. Otisky identity a
vazby chrání proti záměně. Přesná původní verze programů je součástí sady.
Profil, limity, sondy a vazby zůstanou. Historie a naučené hodnoty
zůstávají na místě a mohou se za běhu dál vyvíjet. Návrat je nepřetáčí
v čase. Web zůstává z RC40, během pokusu ho používej jen ke čtení.
Integrační vrstva Bety hlásí 1.22.0-rc13. Výběr Bety ověř přes onestatus
a sh beta.sh verify.

Původní souhlas s rychlým měřením platí jen pro RC40. Bez nové volby
Beta používá standardní měření. Pokud chceš rychlý režim, ověř ho před
startem na zastaveném stroji. Při chybě nepokračuj.

    /usr/local/bin/python3 -B AdaptiveSQM-Beta/scripts/native_light_policy.py --enable-fast

## 3. Ruční start a kontrola

Aktivní služba již může měnit skutečné rychlosti. Spusť ji pouze po
úspěšných kontrolách a s dostupnou nezávislou konzolí.

    service adaptive_sqm onestart
    service adaptive_sqm onestatus
    pgrep -x asqm-worker
    service adaptive_sqm onehealth
    /usr/local/bin/python3 -B AdaptiveSQM-Beta/scripts/native_trial_report.py --brief --expect-commit eba5b074e13f887158b8c95875e56e8f52faa4ca

Po kalibraci požaduj čerstvá data, kvórum, ready a jediný asqm-worker.
Zkontroluj procstat -s PID a procstat -f -C PID (servisní UID, příznak C,
jen FD 0 až 2). Při problémech ulož souhrnný report. Během testu
neměň nastavení, vazby, účty ani verzi. Po restartu se Beta sama nespustí.

## 4. Návrat na RC40

Je-li Beta spuštěná, nejdřív ji korektně zastav stejným příkazem
onestop without-promotion jako v bodě 2. Zkontroluj zastavení a IPFW.
Při nevyřešeném žurnálu nepřepisuj jádro. Nejdřív vyřeš obnovu
odpovídající verzí nebo použij konzoli a snapshot celého systému.

    sh beta.sh rollback
    sh beta.sh check
    service adaptive_sqm onedoctor

Rollback obnoví jádro, původní soubory nastavení včetně autostartu
a volby měření a odstraní přidaný Rust worker. Použij ho i po přerušené
výměně souborů. Přijme pouze známou kombinaci souborů a vlastní platný
záznam rozpracované výměny. Při změnách mimo tento postup skončí chybou.
Neodstraňuj ručně upgrade-pending.json. Po potvrzení RC40 a správných
rychlostí se služba opět spouští ručně.

    service adaptive_sqm onestart
    service adaptive_sqm onestatus
    service adaptive_sqm onehealth
