# LSC DJ Sync 5.3.0

Laat je LSC Smart Connect lampen live meebewegen met je DJ-set. Alles gaat automatisch op basis van het geluid; er zijn geen knoppen. De lampen worden **lokaal via wifi** aangestuurd, zonder cloud.

## Wat het doet

| In de muziek | Licht |
|---|---|
| **Rustig stuk** (zang, pads, intro, breakdown, geen kick) | geen beat-licht; een zachte lichtgolf in de maat over de lampen, in één kleur |
| **Groove** (kick loopt) | fel óp elke kick, daarna snel terug naar gedimd (niet uit). Volgt ook hoe hard de muziek is. Valt de kick weg, dan stopt het meteen |
| **Bas eruit gedraaid, beat loopt door** | middelste lamp ademt zacht, buitenste lampen tikken mee op de beat |
| **Buildup** | één kleur die steeds feller en witter wordt; in de laatste maat aftellen 3-2-1-donker |
| Stilte vlak voor de drop | blackout |
| **Drop** | inslag: alle lampen keihard aan, 2 maten lang alles samen op de kick, daarna dikke patronen. De kleur loopt in 5 s naar een nieuwe kleur. Alleen de drop gaat naar 100% |
| Kick komt terug na een breakdown | zacht feller in de eigen kleur |
| Low-pass filter van de mixer | 'tunnel': het licht trekt zich terug naar de middelste lamp |

**Geen strobe.** Het licht reageert op de kick en de drop, en flitst niet zomaar.

**Op de beat, niet ertussen.** Het licht wordt fel óp de beat en zakt daarna terug naar gedimd. Tussen de beats gebeurt er niets schokkerigs (geen flitsjes op hi-hats, geen kleurwissels per maat). Met `--stijl rustig` wordt het in plaats daarvan een vloeiende golf: fel op de beat, zacht ertussen.

**Drie niveaus, zoals een lichtontwerper.** Het programma deelt de muziek in op energie: LAAG, MIDDEN en HOOG (vergelijkbaar met de 'Mood' van rekordbox). Hoe hoger, hoe feller en hoe meer beweging. De groove blijft onder het maximum (55 / 72 / 85%); alleen de drop krijgt 100%. Daardoor voelt de drop groter.

**Kleur past bij de stemming, en verandert altijd langzaam.** De kleur verandert alleen bij een nieuw deel van de muziek (drop, kick terug na een breakdown, nieuw nummer), en nooit ineens: een gewone kleurwissel duurt 8 seconden, bij een drop 5 seconden. Alleen de helderheid reageert snel op de beat. De kleur volgt de stemming: mineur + veel energie = rood, mineur rustig = paars of diepblauw, majeur + veel energie = oranje/goud, majeur rustig = teal/cyaan.

**Bewegingen** (wisselen per 8 maten, altijd in dezelfde volgorde, afhankelijk van het niveau):

| Patroon | Wat je ziet |
|---|---|
| `frequentie` | middelste lamp zwelt op de bas/kick, één buitenlamp volgt zang en synths, de andere de hi-hats |
| `samen` / `klap` | alle lampen zwellen samen aan op de kick |
| `golf` | een helderheidsgolf rolt vloeiend over de lampen |
| `wissel` | middelste en buitenste lampen om de beurt fel, per beat |
| `loop` | de felle lamp springt per beat heen en weer over de rij |
| `uitwaaier` | elke kick knalt vanuit het midden naar buiten |
| `offbeat` | house: middelste lamp op de kick, buitenste lampen pulseren zacht op de offbeat (hi-hat) |

**Dikke effecten.** In de laatste maat vóór een nieuwe frase doet het licht één maat iets anders (om de beurt): `stop` (2½ beat knallen, dan donker tot de 1 van de nieuwe frase), `rol` (licht rolt per halve beat over de lampen), `trap` (op elke beat rent het licht van links naar rechts), `dubbel` (dubbele tijd: buiten op de beat, midden ertussen) en `opbouw` (per beat een lamp meer aan). Bij HOOG en in de drop elke 8 maten, anders elke 16. Effecten veranderen alleen helderheid en beweging, nooit de kleur.

**Gemaakt voor kleur-modus.** In kleur-modus faden veel Tuya-lampen zelf kort naar elke nieuwe kleur. Daarom blijft de klap op de beat even vol staan voordat hij terugzakt, en springen de patronen per beat in plaats van te glijden.

Buildups gebruiken om de beurt: `opbouw` (puls per beat, later per halve beat, steeds feller), `versnellen` (een fel punt kaatst over de lampen, steeds sneller), `vullen` (lampen gaan één voor één aan), `sirene` (zwelt steeds sneller aan), `snareloop` (snare-tikken schuiven het licht een lamp op, maximaal 3 keer per seconde) en `ademen`. Niets flitst sneller dan 3 keer per seconde met vol contrast.

**Drops worden herkend** als de bas hard terugkomt na een buildup, na een breakdown van 4 s of langer, of na een kick-roll. Na een kick-roll (kicks steeds sneller, zonder pauze) is de drop soms pas één beat later zeker.

## Installatie (eenmalig)

**1. Python 3.10+ en packages**
```
pip install -r requirements.txt
```

**2. Lampen in de Smart Life-app zetten**
De LSC Smart Connect-app kan niet gekoppeld worden aan het Tuya-ontwikkelaarsplatform, maar de lampen werken gewoon met de gratis **Smart Life**-app. Verwijder ze uit de LSC-app en voeg ze toe in Smart Life.

**3. Lokale sleutels ophalen** (nodig om lokaal te mogen schakelen)
1. Maak een gratis account op https://platform.tuya.com
2. *Cloud → Development → Create Cloud Project*: kies "Smart Home" en data center **Central Europe**.
3. In het project: *Devices → Link App Account* → scan de QR-code met Smart Life (Ik → scan-icoon).
4. Noteer **Access ID** en **Access Secret** (tabblad Overview).
5. Draai in deze map:
   ```
   python -m tinytuya wizard
   ```
   Vul ID/Secret in, regio `eu`, en zeg **ja** op de netwerkscan. Dit maakt `devices.json`.

> Opnieuw koppelen in de app geeft een nieuwe sleutel. Draai dan de wizard opnieuw.

**4. Lampenlijst maken**
```
python lsc_dj.py setup
```
Dit maakt `lampen.json`. Hierin kun je lampen uitzetten (`"enabled": false`), een IP invullen dat ontbreekt, of de volgorde aanpassen. **De volgorde telt.** Bij 3 lampen op een rij zet je de **middelste** lamp als tweede in de lijst: die doet de bas, de buitenste twee de midden- en hoge tonen.

**5. Testen**
```
python lsc_dj.py test
```
Daarna stel je één keer de timing af, zie hieronder.

## Nieuw in 5.3.0: de kamer beweegt mee

Kijk je recht in een lamp, dan zie je alleen helderheid. Op de muren en het plafond zie je pas beweging als de drie lampen **onderling verschillen**. Daarom is er een ruimte-laag bijgekomen die de hele tijd onder de beat-reactie meeloopt:

- **Kleurgolf:** de tint rolt door de rij lampen (één rondje per 8 maten, hooguit ±25° per seconde). De lampen hebben dus net iets andere kleuren, zoals rood-oranje-geel naast elkaar. Daardoor krijg je kleurverloop op de muren dat langzaam door de kamer schuift. Het verschil is klein bij rustige muziek (±18°) en groter bij HOOG en in de drop (±44°).
- **Lichtzwaai:** de felste plek schuift langzaam heen en weer over de lampen (4 maten per kant). Daardoor wandelt het licht door de kamer. De zwaai dimt alleen tússen de beats; de klap op de kick blijft op alle lampen vol.
- **Verzadigd:** in groove en drop blijven de kleuren verzadigd (minimaal 86%), want wit of pastel zie je op een muur nauwelijks.
- **Schokgolf bij de drop:** de inslag gaat van de middelste lamp naar buiten, de buitenste lampen krijgen hem 80 ms later. De eerste 2 maten van de drop blijven wel alle lampen samen, zonder zwaai.
- **Rustige stukken:** ook daar loopt de kleurgolf, zacht.

Gemeten op je eigen set: het tintverschil tussen de lampen ging van 0° naar ±60° (alleen in groove en drop), de beat-pieken zijn even fel gebleven en er zijn nog steeds geen plotselinge kleurwissels.

## Nieuw in 5.2.0

| | 5.0.1 | 5.1.0 | 5.2.0 |
|---|---|---|---|
| Tempo goed (Creamfields / eigen set)* | 65% / 77% | 95% / 92% | 95% / 94% |
| Grote drops herkend | 29/40 / 17/26 | 31/40 / 20/26 | 32/40 / 20/26 |
| Valse drops | 27 / 24 | 5 / 11 | 5 / 9 |
| Plotselinge kleurwissels per minuut (eigen set) | ±2,7 | ±2,7 | 0 |
| Plotseling wit per minuut (eigen set) | ±2,8 | ±2,8 | 0 |

\* gemeten waar twee onafhankelijke tempometingen het eens zijn (betrouwbaarder dan in 5.1.0).

- **Kleur verandert nooit meer ineens.** Nieuwe kleuren lopen in 8 s in (5 s bij een drop), ook bij patroonwissels. De witte klap bij de drop is vervangen door een inslag in de eigen kleur. Na een buildup (die wit eindigt) kleurt het licht in de drop langzaam weer in.
- **Dikkere effecten:** nieuwe patronen `uitwaaier` en `offbeat`, nieuwe fills `stop`, `trap` en `dubbel`, buildup-effect `versnellen` en aftellen in de laatste maat van een buildup. De eerste 2 maten van een drop knallen alle lampen samen.
- **Strakker op de beat:** het programma herkent een kick ~25 ms na de aanslag (gemeten op beide sets en in de tests). Het licht wordt nu zoveel eerder gestuurd, zodat het op de aanslag van de kick valt. **Stel de timing na deze update opnieuw af** met `kalibreren.bat`.
- **Lows:** low-pass filter = 'tunnel' naar de middelste lamp; bas eruit met de EQ terwijl de beat doorloopt = midden ademt, buiten tikt mee.
- **Drops:** een losse bas-klap in een breakdown die meteen weer weg is, wordt binnen een seconde ingetrokken (kleur gaat rustig terug) en blokkeert de echte drop daarna niet meer. Het tempo ligt aan het begin van een set sneller vast.

## Nieuw in 5.1.0 (afgesteld op echte sets)

Getest en afgesteld op twee echte house-sets van ruim een uur: Luuk van Dijk op Creamfields 2026 (131 BPM) en een eigen set met tempowissels (127-133 BPM).

| | 5.0.1 | 5.1.0 |
|---|---|---|
| Tempo goed (Creamfields / eigen set) | 66% / 69% | 94% / 81% |
| Grote drops herkend | 29/40 / 17/26 | 31/40 / 20/26 |
| Valse drops (bas blijft daarna niet) | 27 / 24 | 5 / 11 |
| Witte klappen per minuut | ±1,4 | ±0,75 |
| Kleurwissels per minuut | ±2,5 | ±1,7 |

- **Stabieler tempo:** het programma onthoudt het tempo van de laatste minuten en springt niet meer naar 'verkeerde' rasters (zoals 131 → 175 of 98 BPM) door gesyncopeerde bas en percussie.
- **Minder valse drops:** een drop moet nu met kick én doorklinkende bas beginnen. Twijfelgevallen worden een fractie later bevestigd, en de beat-klok wordt daarbij op de echte kick gezet.
- **Na een drop:** valt de bas weg, dan is de drop voorbij en komt hij niet meer 'terug' met een nieuwe witte klap en kleur.
- **Geen echo-effect meer in de groove:** in house werd een doorlopende baslijn bijna altijd voor een echo aangezien.
- **Rustiger:** geen buildup-licht bij buildups van een seconde, geen flip naar ambient bij een korte pauze in de kick, en een nieuwe kleur na een kort break hooguit eens per 30 s.

## Nieuw in 5.0.1

- **Dubbelklik `start.bat`** om de show te starten, en `kalibreren.bat` om de timing af te stellen.
- **Je audio-ingang wordt onthouden.** Eén keer `--input "..."` gebruiken is genoeg; terug naar de standaard met `--input standaard`.
- **Crasht niet meer midden in een set.** Valt de audio weg (kabel, driver), dan loopt het licht rustig door en verbindt het programma vanzelf opnieuw. Fouten in de analyse worden opgevangen en in het logboek gezet.
- **Logboek `lsc_dj.log`.** Daarin staat wat het programma hoorde en deed: BPM en toonsoort, buildups, drops (en waarom), effecten, verbindingsproblemen. Handig om na een set terug te kijken waar een drop of buildup herkend werd.
- **Opname voor analyse:** `python lsc_dj.py run --opname set.wav` neemt op wat het programma hoort. Later kun je precies dezelfde show zonder lampen naspelen met `python lsc_dj.py run --sim --file set.wav` (of het bestand opsturen om het te laten verbeteren).
- **Minder valse drops:** een drop telt alleen als hij op een beat valt (als de kick tot vlak ervoor doorliep) en een kick-roll met een pauze geeft geen drop meer. Getest: bas 1½–2 maten eruit draaien met de EQ of een losse sub-stoot geeft geen drop.
- **Betere BPM- en kick-herkenning** (sinds de vorige versie): op 0,05 BPM nauwkeurig, ook als er kicks gemist worden of als de baslijn tussen de kicks zit.

## Draaien

```
python lsc_dj.py run
```

Dat is alles. Stoppen met **Ctrl+C**. De opgeslagen timing en aanstuurmodus worden automatisch gebruikt.

Andere opties (meestal niet nodig):

| Optie | Wat |
|---|---|
| `--input "DDJ"` | specifieke audio-uitgang/ingang (deel van de naam); `python lsc_dj.py audio` toont ze |
| `--mic` | via een microfoon bij de speakers |
| `--stijl mix` / `wild` / `rustig` | `mix` (standaard): fel op de beat, snel terug. `wild`: nog dieper en sneller. `rustig`: vloeiende golf. Wordt opgeslagen |
| `--no-key` | kleur niet laten afhangen van de toonsoort |
| `--gamma 2` | helderheidscurve voor het oog; probeer 1.8–2.2 als het dimmen 'bovenin' weinig verschil lijkt te maken (wordt opgeslagen) |
| `--sim --file track.wav` | testen zonder lampen |
| `--osc 8000` | optionele rekordbox-koppeling (zie onder) |

**Audio bij DJen:** het programma neemt standaard op wat je pc afspeelt (loopback). Gebruik je rekordbox met een controller (ASIO), zet dan in rekordbox **PC MASTER OUT** aan: de mix gaat dan óók naar een Windows-uitgang die het programma kan afluisteren (kies die met `--input` als het niet je standaarduitgang is). Of gebruik `--mic`.

## Op de beat afstellen (één keer, en opnieuw na deze update)

```
python lsc_dj.py run --kalibreer
```

Zet een nummer op met een duidelijke kick. Alle lampen flitsen nu alleen wit op de beat. De tempo- en kick-herkenning is in deze versie verbeterd, dus stel de timing na het updaten opnieuw af. Alleen in deze modus werken toetsen:

| Toets | |
|---|---|
| `[` / `{` | flits komt **na** de kick: 10 / 50 ms eerder sturen |
| `]` / `}` | flits komt **vóór** de kick: 10 / 50 ms later sturen |
| `m` | andere aanstuurmodus: `colour` → `control` → `music` (kies de strakste) |
| `q` | stoppen en opslaan in `instellingen.json` |

In `colour` laten veel Tuya-lampen zelf een zachte overgang zien, wat als vertraging voelt; `control` en `music` springen direct.

**Lampen lopen niet gelijk?** `python lsc_dj.py test` meet per lamp de reactietijd en stelt een `"delay_ms"` voor in `lampen.json`.

## rekordbox-koppeling (optioneel, experimenteel)

**Wat kan niet:** de Lighting-modus van rekordbox stuurt alleen DMX512 (via een RB-DMX1, DDJ-FLX10 of ENTTEC-interface) en kan dus niet rechtstreeks wifi-lampen aansturen. De frasedata van rekordbox komt ook niet naar buiten via een officiële route zonder SoundSwitch (betaald, apart abonnement).

**Wat wel kan:** het losse open-source programma [rkbx_link](https://github.com/grufkork/rkbx_link) leest de beatgrid en frasedata uit rekordbox en stuurt die door als OSC. Dit programma kan dat ontvangen en gebruikt het om beat, maat en frase *exact* vast te zetten in plaats van te schatten uit de audio. Voor de rest (buildup, drop, effecten, kleur) blijft de audio-analyse gebruikt worden. Komt er geen OSC-data binnen, dan valt alles automatisch terug op alleen audio.

1. Installeer en start rkbx_link volgens zijn eigen README (Windows, werkt met bepaalde rekordbox-versies).
2. Zet in rkbx_link het OSC-doel op `127.0.0.1` poort `8000` en zet de beat-, tijd- en fraseberichten aan (staan standaard uit).
3. Start dit programma met `python lsc_dj.py run --osc 8000`. In de statusregel verschijnt `RBX` zodra er data binnenkomt. Kies met `--osc-deck 1` een specifiek deck (standaard `master`).

**Let op, ongetest:** dit is getest met een nagemaakte rkbx_link-zender, **niet** met echte rekordbox of rkbx_link. rkbx_link is een onofficiële tool die in het geheugen van rekordbox leest; hij werkt alleen met bepaalde rekordbox-versies en kan bij een update stuk gaan. Of rekordbox dit toestaat, valt buiten wat ik kon controleren: lees de voorwaarden zelf en gebruik het op eigen risico. Werkt het niet, draai dan zonder `--osc`; je mist dan niets behalve de exacte maatgrenzen.

## Knippert het toch?

Bij het stoppen (Ctrl+C) toont het programma een **knipper-overzicht**: welke effecten sprongen in helderheid maakten *tussen* de beats, en hoe vaak een lamp opnieuw moest verbinden (wifi). Stuur dat overzicht door als er iets knippert wat niet hoort.

## Goed om te weten

- **Wifi-lampen zijn geen DMX.** Per lamp lukt ongeveer 8 à 12 updates per seconde. Gaan de lampen haperen, probeer dan `--max-rate 7`.
- Geef de lampen een **vast IP** in je router en zorg voor een goed 2.4 GHz-signaal.
- **Toonsoort-kleuren zijn experimenteel.** Bij muziek zonder duidelijke toonsoort kan de kleurkeuze minder logisch zijn; `--no-key` geeft vaste, goed passende kleuren.
- Krijg je op Windows een fout met `fromstring`? Dan helpt `pip install "numpy<2"`.
- Getest is alleen met nagemaakte tracks en een nagemaakt lamp-apparaat; op echte muziek kan het nodig zijn de timing nog eens af te stellen met `--kalibreer`.
