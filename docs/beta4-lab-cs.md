# AdaptiveSQM Beta 4 – offline příprava

Správce v `/root/AdaptiveSQM` dál nabízí Betu 3. Archiv pro laboratoř vzniká
přes `rust/beta/package.py`. Použij výhradně spravovanou výměnu při zastavené službě.
Záloha RC40, uložené profily a spravované archivy se nemění.

## Kde se šetří CPU

Při úplné kontrole IPFW vyhledáme začátky bloků plánovačů podle konců
řádků. Celý výpis se stále ověřuje. Nativní čtečka dvou pravidel opakovaně
používá argumenty pro stejnou neměnnou šablonu. Před každým čtením zneplatní
počet a všech deset polí. Částečně vyplněná odpověď nestačí. Intervaly kontrol,
počet příkazů, limity IPC, rozhodování a oprávnění zůstávají stejné.

## Offline měření

Spusť stejný soubor `scripts/virtual_beta4_cost.py` z kořene každého
checkoutu přes `python3 -B /cesta/k/virtual_beta4_cost.py`. Srovnání
32877c3 a 655defe na Linuxu, medián sedmi sérií, procesorový čas v µs na volání.

| Syntetický vstup | Beta 3 | Beta 4 |
| --- | ---: | ---: |
| 0 toků na směr | 124,81 | 114,60 |
| 64 toků na směr | 305,10 | 128,14 |
| 1 024 toků na směr | 2 324,99 | 274,82 |
| Dvě pravidla, simulované rozhraní C | 3,76 | 2,59 |

Jde o zpracování textu a režii Pythonu. Test neměří volání jádra, spouštění
IPFW ani celkovou spotřebu CPU. Kontrolní součty výstupů se shodují.
Změna otisku adaptive_sqm.py v rust/reference.sha256 pokrývá pouze
rozdělení výpisu. Všech 27 scénářů a 946 událostí z rust/replay.py má
bajtově shodné vstupy i očekávané výstupy. Otisk scénářů zůstává stejný.

## Srovnání na zařízení

Pro Betu 3 lze z aktualizovaného checkoutu použít `./beta.sh check3`.
Pole `interval_costs` rozlišuje externí příkazy a čas vlákna brokeru
v jednotlivých částech adaptéru. Nezapočítávej tento čas podruhé do
celkového CPU. Overview v balíčku Beta 4 zobrazuje průměry za celou relaci.
Chybějící údaje nejsou nula.

[Postup přechodu z Bety 3 a návratu](beta3-to-beta4-cs.md) zahrnuje zálohu i obnovu.
Po přechodu porovnej opakovaně na stejném profilu klid, download, upload
a obousměrnou zátěž. Zaznamenej počet vzorků, CPU, provoz, podíl lehkých
měření, změny limitů, RTT a přechody na záložní cestu. Provozní ověření
zahrnuje výpadek a návrat PPPoE, restart služby a kontrolu po 24 a 72 hodinách.
