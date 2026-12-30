# AdaptiveSQM 2.0 – co zbývá před vydáním

**Doporučení pro Betu 2 je pokračovat v měření.** Na produkční vydání
zatím chybí zejména ověření obnovy na skutečném firewallu, testy oprávnění,
porovnání kvality linky a podepsaný instalační balíček.

## Co už máme ověřené

- Uživatel na OPNsense s FreeBSD 15.1-RELEASE-p8 amd64 doložil přechod
  z migrované Bety 1 na jádro `95bf6df2bd5d`. Kontrola po instalaci,
  kalibrace, zobrazení webu, diagnostika a dvojí uložení profilu prošly.
  Správce z `b1c1ac2` už čte pořadí polí uložené webem.
- Krátké měření potvrdilo Capsicum na obou koncích intervalu, tři
  deskriptory a aktivní nativní měření. V intervalu nedošlo ke změně
  limitů. Výsledek proto nevypovídá o bezpečnosti zápisu pod zátěží.
- Web `cards-v2` mění přehled a jeho manifest. Nemění řídicí algoritmus,
  API, oprávnění ani podmínky ukládání kapacity. Počítačová simulace testuje
  přechod ze starších přehledů včetně zachování nastavení. Ověření nového
  vzhledu na cílovém OPNsense patří do příštího servisního okna.
- [Offline výsledky](rust-beta.md) zahrnují simulovanou ztrátu kvora v obou
  směrech. Simulace neověří skutečné chování IPFW při výpadku linky.

## Nejbližší krok bez přerušení relace

Po 24, 48 a 72 hodinách ve výchozím shellu OPNsense zaznamenej tyto výstupy.
Během měření vynech aktualizaci, změny profilu i restart.

```tcsh
cd /root/AdaptiveSQM
./beta.sh status
service adaptive_sqm onehealth
./beta.sh monitor
./beta.sh report
```

Porovnej stejnou revizi jádra, profil a dobu relace. Sleduj
`soak.alerts`, `reached_hours`, zotavení po přepnutí na záložní čtení,
růst paměti, výměny workeru a mezery v záznamech. Hodnoty pod 50 vzorků
za minutu a nad 5 % jednoho jádra pro broker po zahřátí vyžadují
prověření. Rozlišuj průměry relace a poslední minutu. Přičti pouze události
aktuální relace. Starší události mohou zůstat v logu.

Po 72 hodinách vyžaduj `ready_for_72h_review=true` a prohlédni výpisy.
[Přesná kritéria](../scripts/native_trial_report.py) zahrnují také shodu
revize, funkční nativní měření a dostatek nedávných oken. Samotné
uplynutí 72 hodin neprokazuje stabilitu. Pokud během testu chyběla
zátěž, test zápisů a obnovy zůstává otevřený.

## Co ověřit odděleně

Následující scénáře se změnami sítě a služby patří na samostatné testovací
OPNsense s konzolí a ověřenou obnovou. Neprováděj je během běžícího měření.

| Priorita | Co chybí | Jak poznáme úspěch |
| --- | --- | --- |
| 1 | [#6 – ztráta kvora během nepotvrzeného zvýšení](https://github.com/Boubik/AdaptiveSQM/issues/6) | U downloadu i uploadu se bez kvora nic nezapíše. Po návratu čerstvých údajů proběhne právě jeden ověřený návrat. Při změně identity nebo rychlosti se cizí shaper nepřepíše. |
| 2 | Obnova a životní cyklus | Změna IP při PPPoE, noční reload, přerušení zápisu či upgradu, reboot a čisté zastavení zachovají vazby, žurnál a nesouvisející nastavení. Ověřit i obnovu ze skutečné zálohy a návrat na RC40. |
| 3 | [Bezpečnostní matice](security.md#mandatory-native-security-acceptance-tests-pending) | Samostatné role, přístup bez přihlášení, ochrana proti CSRF a oprávnění configd odpovídají zamýšleným právům. Ověřit UID/GID, omezení deskriptorů a odmítnutí nepovolených operací. |
| 4 | [Přínos proti statickému FQ-CoDel](validation.md) | Opakovaná párová měření při stejných podmínkách pro oba směry i souběh. Porovnat užitečnou propustnost, P95/P99 dodatečného RTT, ztráty, dobu ustálení a resety front při stálé i měnící se kapacitě. |
| 5 | Distribuce | Sjednotit označení verze, výběr Rust workeru a verzi webu. Sestavit a podepsat balíček pro podporovaný cíl. Ověřit původ, čistou instalaci, aktualizaci, downgrade, odebrání a obnovu konfigurace. |

Běžný [release workflow](../.github/workflows/release.yml) vytváří
archivy se záznamem původu. [Samostatné sestavení Bety](../rust/beta/package.py)
vybírá Rust worker a upravuje metadata. V repozitáři zůstává
`RELEASE_VERSION=1.22.0-rc13`. Čistá instalace a migrace existující RC40
mají odlišné postupy. Před vydáním je potřeba ověřit přímo artefakt, který
dostane uživatel, včetně vazby na správnou verzi GUI.

## Rozsah první stabilní verze

Doporučuji nejdřív uzavřít výše uvedené body pro ověřenou platformu, jednu
WAN a IPv4. U nastavení rozhodnout, který zdroj je autoritativní a jak se
obnoví ze zálohy. Dnešní editor zapisuje do rc souboru, takže samotný export
OPNsense config.xml neobsahuje všechna nastavení Bety. Autostart je v tomto
testu vypnutý. Pokud má stabilní verze automaticky startovat, musí projít
ověřením startu po rebootu a obnovy.

Průvodce prvním spuštěním, widget, IPv6 a více WAN bych řešil samostatně.
Viz [roadmapa](../ROADMAP.md#20-migration-to-rust) a [otevřené úkoly](TODO.md#current-work).
