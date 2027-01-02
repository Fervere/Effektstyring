# Effektstyring

[![Validate](https://github.com/Fervere/Effektstyring/actions/workflows/validate.yml/badge.svg)](https://github.com/Fervere/Effektstyring/actions/workflows/validate.yml)
[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)

Home Assistant-integrasjon for norske hjem som holder strømforbruket under grenser du selv setter.
Den slår på de kaldeste varmeovnene først innenfor en effektgrense, styrer Easee-laderen etter ledig kapasitet og beskytter
hovedsikringen ved å koble ut laster etter prioritet.

## Siden i menyen

Integrasjonen legger til **Effektstyring** i sidemenyen. Siden oppdateres fortløpende og trenger verken YAML
eller kort fra HACS:

- **Nå:** forbruk mot tillatt effekt og hva som begrenser, strøm mot sikringen, timesforbruk og estimat,
  kapasitetstrinn og hvorfor timen tåler det den tåler
- **Billading:** lademodus, batterinivå mot mål, **ferdig ca. kl.**, kWh igjen, kostnad, ladestrøm, økten,
  og om planen rekker avreise. Avreise, «Lad til» og maks ladestrøm kan endres direkte.
- **Ovner:** listen sortert etter avvik, med temperatur, settpunkt, avvik og effekt per ovn, merket utkoblet eller avvik
- **Komfort og bereder:** status, driftstid og komfortplanen på en tidslinje
- **Faner etter tema** øverst: Oversikt, Strøm, Varme, Bil, Ventilasjon og Ferie (⚙ til høyre er innstillinger).
  På mobil får alle fanene plass, med ikonet over navnet.
- **Underfaner** på hver fane, med **Oppsett** sist, så hver visning har noen få kort i stedet for én lang side. Hver underfane
  har sin egen adresse, så den kan bokmerkes. Gamle lenker går til underfanen de hører til: `/trinn` → Strøm ›
  Kapasitetsledd, `/kostnad` → Strøm › Kostnad, `/grafer` → Strøm › Grafer, `/laering` → Varme › Lært, `/lading` → Bil.
- **Grafer som kan leses:** hver graf tegnes i bredden den faktisk får, så tall og tekst har samme størrelse på
  mobil, nettbrett og PC. Aksene har enheter (kW, kWh, kr, °, A), klokkeslettene tilpasses bredden, og søylene
  har tallet over seg når det er plass. Hold over en graf, eller trykk og dra på mobil, for verdiene.
- **Oversikt:** brannalarm øverst når den er utløst, **Nå** (forbruk, strøm mot sikring og denne timen), og ett
  kort per tema som åpner fanen:
  - **Strøm:** denne timen mot det timen tåler, med stolpe, og trinnet
  - **Varme:** utetemperaturen, varmestolpen (ovner, gulvvarme og bereder nå mot mest mulig, med snittet i dag og
    de siste døgnene), ovner med avvik og berederen. «Slå på alle ovner» når automatikken er av.
  - **Bil:** batteriet mot målet, hva som skjer (lader, starter kl., ferdig ca., rekker avreise), lademodus, avreise
    og «Lad til», som kan endres rett på kortet
  - Under: forbruksgrafen, siste døgn, ukestatistikk og de siste endringene i det som er lært
- **Problem øverst til høyre:** ett merke samler alt som er galt: sensorer som er borte, målefeil, laderen som ikke
  svarer, ovner med avvik, brannfare eller uten kontakt. Trykk for å se hva og hvorfor, hold inne for sensoren.
- **Strøm** (`/effektstyring/strom`):
  - **Nå:** nøkkeltall (regningen, trinnet, spart med Norgespris, denne timen), **hva bruker strøm akkurat nå**,
    timeforbruket i dag og i går, prisen nå og et kort sammendrag av kapasitetsleddet
  - **Kapasitetsledd** (`/strom/kapasitet`): trinnene, trinnet ved månedsslutt og høyeste time per døgn
  - **Kostnad** (`/strom/kostnad`): regningen, hva hver forbruker koster, hva som kan spares, Norgespris mot spot
    og hva hver dag kostet
  - **Grafer** (`/strom/grafer`): effekt, strøm mot sikringen og utkoblingstrinn
  - **Lært** (`/strom/laert`): utkobling, huset, effektsensoren mot måleren og husprofilen
- **Varme** (`/effektstyring/varme`):
  - **Rom:** ovnene med styring per ovn og gulvvarmen, komfortplanen og tips
  - **Bereder** (`/varme/bereder`): status og plan, **Fikk berederen nok?** (varmetid per natt), varmetid per blokk,
    sjekkrunder, effektgrafen og det som er lært
  - **Grafer** (`/varme/grafer`): av og på, ovnenes effekt stablet (toppen er summen), temperatur og settpunkt per
    rom, og utetemperaturen
  - **Lært** (`/varme/laert`): hvor varmen forsvinner raskest, gulvvarmen, ovnenes merkeeffekt med «Glem det
    lærte», og alle endringer
- **Bil** (`/effektstyring/bil`):
  - **Lading:** billadingen med lademodus, avreise, «Lad til» og planen, og ladestrømgrafen
  - **Statistikk** (`/bil/statistikk`): traff planen, justeringer av laderen og loggen
  - **Lært** (`/bil/laert`): det som er lært om bilen, automatisk justering og batteristørrelsen
- **Tips** på Strøm og Varme, regnet ut fra dine egne tall (se under)
- **Ukestatistikk** med ovner som ikke klarer settpunktet

**Innstillinger** (tannhjulet øverst til høyre, eller `/effektstyring/innstillinger`) er en egen side med alle
innstillingene fra integrasjonen, i de samme seksjonene og med de samme forklaringene: ovner, grenser,
kapasitetsledd, billading, bereder, komfortplan og nattsenk, og varsler (mottakere velges med avkrysning).
Bryterne for ovnsstyring, komfortplan og nattsenk ligger i
seksjonen de hører til. Endringer kontrolleres med de samme grensene som i innstillingsdialogen og lagres når du
forlater feltet. Siden er delt i temaer (Strøm og priser, Sikring og grenser,
Ovner, Varmepumpe, Bereder, Billader, Ventilasjon, Ferie, Varsler og brann). Øverst i hvert tema velger du ovner,
sensorer og enheter under **Utstyr og sensorer**. De endringene samles til du trykker **Lagre og start på nytt**.

De samme innstillingene står også under **Oppsett** på fanen de hører til: Strøm (Strøm og priser, Sikring og
grenser), Varme (Ovner, Varmepumpe, Bereder), Bil, Ventilasjon og Ferie. Varsler og brann står under Oppsett på
Oversikt. Det er de samme verdiene, så det spiller ingen rolle hvor du endrer dem.

Trykk på en ovn eller et problem for å åpne detaljene i Home Assistant. Siden følger temaet ditt (lyst/mørkt)
og fungerer på mobil. Grafene bruker historikken i Home Assistant (recorder).

For å spare databasen skrives en sensor straks når verdien endres, men høyst én gang i minuttet når bare
attributtene er endret. Summer (energi, kostnad, driftstid) skrives også én gang i minuttet. Sensorer du ikke
trenger, kan slås av under Innstillinger → Enheter og tjenester → Effektstyring → entiteten → Aktivert. Da lagres
ingenting for dem.

## Slik prioriteres effekten

1. **Bilen tar støyten.** Laderen får det som er til overs under grensen, ned til 6 A, og pauser deretter.
   Unntak: en bereder som *må* varme, går foran bilen.
2. **Lav prioritet** kobles ut når huset *uten bil* fortsatt er over grensen (etter ventetiden), **én og én last**:
   bare så mange som trengs for å komme under grensen (anslått ut fra effekten, pluss 300 W). Ovner over
   settpunktet går først og de kaldeste sist. Soverom der noen sover går aller sist, også etter medium
   prioritet og berederen.
3. **Medium prioritet** kobles ut på samme måte, 15 sekunder senere, når alle i lav som står på er ute
   (bortsett fra soverom der noen sover).
4. **Berederen** kobles ut sist, siden varmt vann er viktigst. Kan endres til *før ovnene* i innstillingene.
5. **Gjeninnkobling** én og én last, med soverom der noen sover og de kaldeste først. Den første kommer
   når det har vært plass til lasten pluss en margin i ventetiden, de neste etter 2 minutter.
   Bilen holder av plass til lastene som venter, så den ikke spiser opp plassen deres.

Ved nødstopp (over sikringen) kobles fortsatt hele trinn ut med en gang. Panelet viser hva som er ute og
de neste i køen. Lastene som er koblet ut, hoppes over i listen. Slår noe annet på en av dem (tidsplan
eller manuelt), slås den av igjen.
Ved innkobling slår listen selv på ovnene som trenger varme; ovner uten temperatur kobles inn som før.

### Ovnene: én liste etter avvik

Ovnene med størst avvik under settpunktet slås på først, én om gangen (minst 60 s imellom), til summen av
merkeeffekten deres når **Effektgrense for ovnene** (W). En ovn slås på når den er minst «Trenger varme under»
(standard 0,3°) under settpunktet.

**Grense for listen** velger hva som stopper listen:

| Grense | Virkning |
|---|---|
| Effekt (W) | Summen av merkeeffekten når **Effektgrense for ovnene** (standard) |
| Antall ovner | De N kaldeste står på, satt med **Antall ovner på** (standard 3) |
| Begge | Den grensen som nås først |

**Type effektgrense** velger hvordan grensen i W settes:

| Type | Virkning |
|---|---|
| Fast | En grense i W |
| Andel | En prosent av ovnenes samlede, lærte merkeeffekt |
| Automatisk | Det timen tåler minus resten av huset, mellom «minst» og «mest» (%). Ned når komfyr eller bereder tar plassen |
| Lært | Starter på andelen. Opp 5 % når mange ovner er kalde i over en time av tre, ned 5 % etter et døgn uten kulde. Står i ro på ferie |

Er flere ovner mer enn 1° for kalde, kan grensen økes med en prosent av merkeeffekten: når komfyr, bereder og
billader har vært av i 5 minutter, og mens huset varmes opp etter ferie og bilen ikke lader. Den høyeste gjelder, og
aldri mer enn timen tåler. Starttidene til hjemkomst regner med den høyere grensen, så varmen kan starte senere.

| Bytte i listen | Virkning |
|---|---|
| Til settpunktet er nådd | En ovn står på til den er 0,2° over settpunktet, så får den med størst avvik plassen |
| Bytt til den med størst avvik | Som over, men en ovn byttes også ut når en annen har minst «Bytt ved avvik større enn» grader mer avvik |

Hver ovn står minst 10 minutter på og av før den byttes, og ovner over settpunktet slås ikke på. Går ovnene over
grensen, slås de varmeste av først. Merkeeffekten læres fra hver ovns effektsensor og huskes ved omstart, eller
settes per ovn under Innstillinger → Ovner. Effektsensoren hentes fra samme enhet som ovnen, eller velges i
oppsettet. Laststyringen og sikringsvernet ligger over listen og kan koble ut alt.

**Fast på eller av per ovn:** knappen foran hver ovn på siden veksler mellom **Auto** (listen styrer),
**Alltid på** og **Alltid av**. Det samme gjør `select.effektstyring_<ovn>_styring`, og valget huskes ved omstart.
En ovn som alltid er på teller ikke med i grensen, så de andre får like mye plass. Slå på
**«Alltid på» teller med i grensen** hvis du vil at den skal ta plass fra de andre. Laststyringen kan likevel koble
den ut hvis den har etiketten lav eller medium. En ovn som alltid er av, slås av igjen hvis noe annet slår den på.

### Automatikk per gruppe

Under ⚙ → Ovner kan automatikken slås av og på for hver gruppe for seg: **Ovner**, **Gulvvarme**, **Bereder**,
**Billader** og **Laststyring** (bare gruppene du har satt opp vises). **Alle** slår alle av eller på, så du kan slå
av alt og bare slå på det du vil at integrasjonen skal styre. En gruppe som er av, styrer seg selv:

- Ovner: termostatene får vanlige settpunkter tilbake.
- Gulvvarme: gulvene som venter slippes inn, og de bytter ikke lenger på.
- Bereder: slås på og står på, så termostaten i berederen holder vannet varmt.
- Billader: laderen får full strøm (maks ladestrøm), og integrasjonen sender ikke nye grenser.
- Laststyring: alt som er koblet ut kobles inn igjen, og ingenting kobles ut.

Brannalarm og nødstopp over sikringen virker alltid. Statusen viser «Delvis på» når noen grupper er av.

Bryteren **Automatikk** nederst i Ovner-kortet slår listen av og på. Når den er av, vises **Alle på**, som slår på
alle ovner unntatt de som er alltid av eller utkoblet av laststyringen.

### Lager mat

Slå på **Lager mat** (`switch.effektstyring_lager_mat`) når komfyren trenger plassen. Da holdes 3 kW ledig til neste
plate eller stekeovnen, og bil, bereder og ovner deler det som er igjen under strømgrensen og det timen tåler. **Er
forbruket lavt, slås ingenting av.**

- **Bilen** lader med det som er til overs, og stopper når det er for lite.
- **Berederen** slås av når den ikke får plass ved siden av komfyren, med en gang, også mens den varmer.
- **Ovnene** trappes ned én etter én: de varmeste rommene først, og bare så mange som trengs. Rekkefølgen mellom
  bereder og ovner følger **Berederen kobles ut**.
- Alt kommer tilbake når det er plass igjen. Det høyeste resten av huset har brukt de siste 10 minuttene gjelder, så
  ovnene ikke går av og på i takt med termostaten i stekeovnen.
- **Tiden** velges med `number.effektstyring_lager_mat_tid` (15–180 minutter, standard 60). Endres den underveis,
  flyttes slutten. Slås bryteren på igjen, begynner tiden på nytt.
- Rom som er kaldere enn **Grense for kaldt avvik**, og soverom der noen sover, varmes likevel. Ovner som er «alltid på»,
  gulvvarme og varmepumpe røres ikke, og heller ikke grupper der automatikken er av.
- **Egen måling av komfyren** (valgfritt): velg effektsensor eller enhet for komfyr, platetopp og stekeovn under
  Konfigurer på nytt → **Måling, priser og forbrukere**. Da vises den som «Komfyr» i `sensor.effektstyring_komfyr_effekt`,
  i oversikten over hva som bruker strøm, i kostnadene og i varslene. Uten måling virker «Lager mat» likevel, ut fra
  husets samlede forbruk.
- **Automatisk start** (krever måling av komfyren): slå på `switch.effektstyring_lager_mat_automatisk`. Da starter «Lager
  mat» når komfyren har trukket over 300 W i 30 sekunder, og slutter når den har vært av i 20 minutter, uansett valgt tid.
  Avslutter du selv, starter det ikke igjen før komfyren har vært av i 20 minutter. Varer høyst 3 timer i strekk.
- **Statistikk:** `sensor.effektstyring_lager_mat_siste_7_dager` viser hvor mange ganger det er brukt, med tid, snitt, lengste,
  hvor mange komfyren startet, hvor ofte noe måtte vike, og hvor lenge bil, bereder og ovner ventet, for 7, 30 og 365
  dager. Siden viser det samme med de siste 10 gangene, og ukesoppsummeringen får en egen linje. Under ett minutt
  telles ikke.
- Overlever omstart. Laststyringen, brannalarm og nødstopp over sikringen virker som ellers.

### Varmtvannsbereder

| | Med temperatursensor | Uten temperatursensor |
|---|---|---|
| **Må varme** (går foran bilen) | Under 55 °C | Færre enn 4 driftstimer i døgnet (fra kl. 12), i billige timer, eller når resten av døgnet så vidt rekker |
| **Kan varme** | Billige timer, under 70 °C, når det er plass etter bilen | Billige timer når det er plass etter bilen |
| **Av** | Over 70 °C, eller ved overlast | Ved overlast |

**Tidsplan** (velg under **Konfigurer → Varmtvannsbereder**) gjør det samme som «VVB – sparing»: av i
periodene `03:00-05:00,17:00-22:00` på arbeidsdager, på ellers og hele døgnet på fridager. Med temperatursensor
slås den likevel på i av-periodene hvis vannet blir under minimum.

**Bil foran bereder** (kan slås av): I *Klar til avreise* og *Lad nå* tar berederen pause når bilen ikke får
nok strøm, til bilen er ferdig eller slutter å lade. Trenger vannet varme (under minimum, eller for få timer i
automatisk modus), går berederen likevel foran.

**Myk innkobling:** Berederen slås ikke på innen 60 sekunder etter at en ovn eller et
trinn er slått på, og listen venter på samme måte etter berederen. Berederen slås bare på når det er
plass til den pluss marginen (1500 W), med mindre vannet trenger varme.

**Releet skånes:** Berederen slås aldri av mens den trekker strøm, unntatt ved overlast. Den venter til
termostaten har brutt (under 40 W), i høyst én time. Releet skiftes høyst hvert 5. minutt, unntatt ved overlast. Holder det å koble ut berederen, kobles ingen ovner
ut i samme runde. Uten måling slås berederen av. Effekten læres fra effektsensoren (ellers 2000 W).
Berederens egen termostat og legionellaprogram virker som før: integrasjonen kobler bare strømmen inn og ut.


**Smart** (anbefalt uten spotpris) lærer hvor lenge berederen må varme. Når termostaten bryter (effekten faller
under «ferdig under»), er tanken full; tiden den faktisk varmet brukes neste gang (snitt av de siste 7, pluss 30 min
margin). Ble den ikke full, blir blokken 30 min lengre. Tid den er koblet ut av laststyringen telles ikke. Var den
allerede varm (termostaten brøt innen ett minutt), læres ingenting av den økten.

- **Natt:** én blokk i billig periode, så sent som mulig, men i timene huset ellers bruker minst (lært fra
  timeloggen, uten berederen). Lader bilen 22–02, legges berederen etter.
- **Dag** (valgfri): en kort sjekk/påfylling som er ferdig før **Varmt vann klar kl.** (standard 15, f.eks. før
  dusjen etter jobb). Er vannet varmt, bryter termostaten med en gang og den slår seg av; ellers lærer den hvor mye
  som trengs. Etterpå står den av til natten, så den ikke går i kveldstoppen.
- Med temperatursensor (gjerne en billig føler tapet på varmtvannsrøret og isolert) lærer den hva sensoren viser
  ved full tank, og varmer ekstra når den har falt **Varm når den har falt** grader under det.

**Lært tidsplan** (vannet er alltid varmt): på fra kl. 22 til tanken er mettet, så av. En påfylling er ferdig
kl. 06, så tanken er full før dagprisen. Om dagen sjekkes den med sjekkrundene og fylles på ved behov, også i
travle timer. På hverdager står den av de siste timene før kl. 22. Hvor lenge læres fra hvor lenge den må
varme kl. 22: over 60 min gir en halvtime kortere av-periode, under 20 min en halvtime lengre (1–8 t, start
5 t). Releet brytes bare når berederen er mettet (under «ferdig under»), aldri mens den trekker strøm.

**Spotpris** legger det samme behovet (driftstid per døgn) i de billigste timene, og unngår timer der huset
pluss berederen ville gått over timesgrensen. Prisen er hele prisen per time etter avtalen din: energi
(spot fra `raw_today`/`raw_tomorrow`, Norgespris eller fastpris), påslag, nettleie dag/natt, avgifter og
strømstøtte. Med Norgespris eller fastpris er det nettleien som skiller, så natten blir billigst. Sammenhengende timer blir én
blokk, og panelet viser snittprisen for hver. Uten timepriser oppfører den seg som Smart.

Forbruket per time per forbruker lagres i 31 døgn; det brukes til husprofilen og til analysen som kommer.

**Så vannet aldri blir kaldt:**

- I av-perioder og travle timer (f.eks. hverdagskvelden etter dusjen) sjekkes den når den ikke har varmet på
  5 timer. Tiden læres som sjekkrundene: kortere når den trengte varme, lengre når den var full (3–12 timer). Er
  vannet alltid varmt da, går den mot 12 timer og sjekken faller bort av seg selv.
- Har berederen verken varmet eller vist seg varm på 12 timer (Smart/spot med effektsensor), sjekkes den uansett: også
  i av-perioder, i travle timer og når bilen lader.
- Er strømmåleren borte i 30 minutter, slås berederen på igjen og står på til målingen er tilbake.
- Slås integrasjonen av eller fjernes, slås berederen på, så termostaten i den styrer. Ved omstart av Home Assistant
  står releet som det var.
### Strømpris

Integrasjonen regner ut hele prisen per kWh, som på regningen:

    pris = energi + påslag + energiledd + forbruksavgift + Enova − strømstøtte (alt med mva)

Satsene ligger i egne seksjoner under ⚙, så de er lette å oppdatere når et selskap endrer priser. Hos strømselskap og
nettselskap skriver du inn beløpene **med mva**, slik de står på nettsiden (kan slås av per seksjon). Beløp per kWh skrives i **øre** (32, ikke 0,32), månedsbeløp i kr. Ved oppdatering fra 3.14 regnes tallene du har lagt inn om automatisk.

| Seksjon | Innstillinger | Standard (eksempel, endre til ditt) |
|---|---|---|
| **Strømselskap** | navn, avtale (Norgespris / Spotpris / Fastpris), påslag, fast beløp per måned, fastpris | Lyse: 5,90 øre/kWh og 55 kr/mnd |
| **Nettselskap** | navn, energiledd dag (hverdager 06–22) og natt/helg, fastledd, kapasitetstrinn og pris per trinn | L-nett 2026: 32 / 17 øre/kWh, trinn 150 / 250 / 400 / 650 / 900 / 1150 kr |
| **Staten** | Norgespris og tak, forbruksavgift, Enova, mva, strømstøtte (terskel, andel, tak) | 2026: 40 øre/kWh og 5000 kWh; 7,13 og 1,0 øre/kWh uten mva; 25 %; 90 % over 77 øre/kWh, 5000 kWh |
| **Nye priser** | datoen de gjelder fra, trinnpriser, energiledd, Norgespris, forbruksavgift og terskel for strømstøtte | 1. januar 2027: L-nett 34,5 / 19,5 øre/kWh og trinn 165 / 275 / 440 / 715 / 990 / 1265 kr; 45, 7,32 og 79 øre/kWh uten mva |

**Nye priser** tar over av seg selv ved midnatt den datoen og flyttes til de vanlige feltene. Forrige måned regnes
fortsatt med de gamle. Tomme felt endrer ingenting. Satsene for 2027 er kjent på forhånd og trenger ikke fylles inn;
nettleien bare når nettselskapet heter L-nett. Datoen gjelder nettleien og det du fyller inn selv: satsene fra staten
gjelder fra 1. januar 2027 uansett, også når nettleien endres en annen dag eller datoen er tom.

Spotpris-sensoren skal være den rå Nord Pool-prisen (velg om den er med mva); er den allerede totalpris, slå på
**Spotpris-sensoren er totalpris**. En valgfri **Norgespris totalpris**-sensor går foran utregningen. Norgespris over
taket per måned koster spot uten strømstøtte.

Sensorer: `sensor.effektstyring_strompris` (din avtale, oppdeling i attributter, kan brukes som pris i
Energi-dashbordet), `_strompris_norgespris` og `_strompris_spot`. Strøm-fanen viser **Pris nå** gruppert på
strømselskap, nettselskap og staten, og estimatet for strømregningen tar med alt, også kapasitetsledd, fastledd og
fast beløp.

### Norgespris mot spotpris

Velg en spotpris-sensor (kr/kWh eller øre/kWh, f.eks. fra Nord Pool) under **Konfigurer på nytt**. Hvert minutt
regnes forbruket fra husets effektsensor med Norgespris og med spotprisen akkurat da, så 15-minutterspriser blir
riktige. Strøm-fanen viser i dag, denne og forrige måned, hva du har spart (eller tapt) per døgn, og prisen nå.

| Innstilling (⚙ → Kapasitetsledd) | Standard |
|---|---|
| Norgespris | 0,5625 kr/kWh med mva (45 øre + mva i 2027) |
| Tak for Norgespris per måned | 5000 kWh. Forbruk over taket koster spotpris i begge regnestykkene |

Med bare spotpris og fast Norgespris sammenlignes selve strømprisen. Vil du ha hele prisen, velg sensorer med alt
inkludert (nettleiens energiledd, avgifter, påslag og strømstøtte) både for **Spotpris** og **Norgespris (valgfritt)**
under Konfigurer på nytt. Da blir estimatet for strømregningen nesten hele regningen; legg inn **Fastledd i
nettleien** (kr/mnd) under ⚙ → Kapasitetsledd for resten. Statistikken starter når husets effektsensor er valgt.

### Hva bruker mest

Strøm-fanen viser kWh og kr per forbruker i dag, denne og forrige måned, sortert etter kr eller kWh. Ovner
(med effektsensor), bereder og billader tas med automatisk; flere apparater velges under Konfigurer på nytt →
**Forbrukere å følge** (effektsensorer i W, f.eks. en smartplugg på vaskemaskinen). «Resten av huset» er husets
forbruk minus forbrukerne. Hver forbruker får samme pris per kWh som huset hadde det minuttet. Bilens egen
måling av ladingen telles ikke når laderen har effektsensor, for det er den samme strømmen.

Sensorene `sensor.effektstyring_stromkostnad_i_dag` og `_stromkostnad_maned` har kostnad per forbruker som
attributter, og `_spart_norgespris_maned` viser hva Norgespris har spart denne måneden (krever spotpris).
`_stromkostnad_spot_i_dag` er hva døgnet så langt ville kostet med spotpris (med strømstøtte), og
`_spart_norgespris_i_dag` forskjellen mot det du betaler (krever spotpris).
### Målerens tall i kapasitetsleddet

Med **Målerens kWh-teller** valgt får hver hele time målerens kWh når HAN melder like etter timeskiftet. Døgntoppene,
snittet og trinnet blir da det samme som på fakturaen, og på døgntopp-grafen (Strøm-fanen) står det om døgnets topp er «målt av
måleren» eller «estimert». Kostnaden rettes også: avviket mot estimatet legges i riktig time og døgn, til timens
snittpris, under «Resten av huset». **Måleren oppdaterer** er «Hver time (HAN)» for Aidon, Kaifa og Kamstrup; velg
«Løpende» bare hvis leseren (f.eks. AMS-leser) regner ut telleren fortløpende.

Timen hver døgntopp var i, lagres også: den vises på døgntopp-grafen («kl. 11–12») og i `top_days` på
kapasitetsledd-sensoren og forrige måneds oppsummering.

Integrasjonen varsler hvis telleren ikke har oppdatert seg på over to timer, og hvis effektsensoren og måleren er
uenige med mer enn 5 % et døgn.

### Husets energi til Energi-dashbordet

HAN-måleren sender timens total noen sekunder etter timeskiftet, så Home Assistant legger forbruket i timen etter.
Da stemmer ikke strømnettet med pluggene time for time. `sensor.effektstyring_husets_energi` (kWh, total_increasing)
teller i sanntid fra husets effekt og havner i riktig time. Velg målerens kWh-teller under Konfigurer på nytt →
**Målerens kWh-teller**, så rettes den hver time: målerens total sammenlignes med vår verdi ved timeskiftet. Er
måleren foran, hopper telleren opp; er telleren foran, teller den med halv fart til måleren har tatt den igjen (den
går aldri baklengs). Attributtene `ahead_kwh` og `corrected_kwh` viser hvor mye den er foran nå og hvor mye den
har hoppet opp totalt. Etter en omstart fylles tiden Home Assistant var nede med snittet av effekten før stopp og
etter start, fordelt på riktig time (også for kapasitetsleddet). Bruk den som **Strømnett** i Energi-dashbordet, og pluggenes egne
kWh-sensorer under Individuelle enheter.

**Kostnad:** velg `sensor.effektstyring_stromkostnad_total` som «entitet som sporer totalkostnad» for Strømnett. Den
teller kroner med prisen du faktisk har (strøm, påslag, energiledd, avgifter og mva), og rettes etter måleren som
forbruket. Kapasitetsleddet og månedsbeløpene er ikke med, fordi dashbordet regner per kWh; de står på Strøm-fanen.

### Av og på

Varme-fanen viser grafen **Av og på**: én rad per ovn og en for berederen, med periodene de har stått på. Ovner med
effektsensor regnes som på når de trekker strøm, ellers når termostaten står på. Under står hvor stor andel av tiden
hver har vært på.

### Styring per ovn

Knappen **Temp** ved siden av Automatikk på Ovner-kortet viser − og + ved hver ovn, så du kan stille temperaturen der
(steg på 0,5°). Trykk igjen for å skjule. Innstillinger-siden er en liste du åpner og lukker per seksjon; det du har
åpent huskes i nettleseren.

Øverst i Innstillinger velger du for hver ovn:

| Valg | Virkning |
|---|---|
| **Temperatur** (egen tabell øverst) | «Gjelder nå» viser settpunktet akkurat nå, med «dag» eller «natt» for ovner med natt-temperatur. «Dag» er temperaturen utenfor natten og kan endres når som helst, også om natten (da gjelder den fra morgenen). Er ovnen senket eller løftet nå, flyttes det like mye |
| **Av og på** (standard) | Effektstyring slår termostaten av og på |
| **Senk settpunkt** | Termostaten står alltid på varme. Når listen vil ha ovnen av, senkes settpunktet med «Senk» (standard 2°); når den skal på, settes det vanlige tilbake. Termostaten melder temperatur hele tiden og styrer releet selv |
| **Temperatursensor** | Listen, avviket, ferien og brannfaren bruker sensoren i stedet for termostatens føler. Når listen vil ha varme, løftes settpunktet med «Løft» (standard 2°), så termostaten varmer selv om dens egen føler synes det er nok. Det løftede settpunktet er en øvre sperre |
| **Søvnsensor** | En sensor eller bryter som er «på» når noen sover i akkurat dette rommet, f.eks. «Baby sover» fra TTS-soner, «Sover på gjesterommet», leggetidsmodus på klokka eller en input_boolean. Mens den er på, får ovnen varme først, beholder plassen og kobles ut sist. Har ovnen egen søvnsensor, gjelder ikke de felles «Noen sover»-signalene for den (f.eks. «Baby sover» på dagtid gjelder ikke et annet barnerom), bare nattvinduet |
| **Natt** | Egen natt-temperatur med egne tider for ovnen, f.eks. 18° fra 22:00 til 06:00. Når natten starter, får ovnen natt-temperaturen, og om morgenen settes dagtemperaturen tilbake. Endrer du temperaturen på termostaten om natten, gjelder det til morgenen. Endrer du natt-temperaturen om natten, gjelder den med en gang. Tomt felt: ingen natt-temperatur. Erstatter en egen tidsplan-automasjon for ovnen, så ikke to styrer samme termostat |

Brannfare, brannalarm, åpen dør, «alltid av» og ferie med «Av» slår alltid termostaten helt av. Endrer du settpunktet på
termostaten, blir det nytt vanlig settpunkt. Slås automatikken av, settes de vanlige settpunktene tilbake.

**Tilbake til slik det var:** sett ovnen til «Av og på» og «Termostaten», så settes det vanlige settpunktet tilbake.
Gjør det før du eventuelt installerer en eldre versjon, så ingen termostat blir stående senket eller løftet.

### Nedkjøling per rom

Når en ovn har vært av i 10 minutter, måles hvor mange grader rommet faller i timen, til ovnen slår seg på igjen
(høyst 3 timer, minst 30 minutter). Perioder der rommet blir varmere (peis, sol), med åpen dør, ferie eller
brannalarm teller ikke. Ovner-kortet viser tallet (f.eks. «−0,8°/t»), og Varme-fanen rangerer rommene i
**Hvor varmen forsvinner raskest**. Mister et rom varmen dobbelt så fort som snittet, kommer et tips om å sjekke dør,
vindu, ventil eller tetting. Tallene avhenger av utetemperaturen, så sammenlign rommene med hverandre.

**Dør eller vindu åpent?** For rom uten dørsensor: faller rommet minst 2,5 ganger så fort som ventet (og
minst 1,5°/t mer, og minst 1,5° på en halvtime), kommer et varsel (type «dør»). Ventet fall regnes fra
utetemperaturen når varmetapet er lært, ellers fra snittet. Den målingen læres ikke. Termostaten i ovnen blir
varmet av ovnen og viser for høyt en stund etter at den slår seg av. Etter en kort oppvarming (under 3 timer)
måles fallet derfor fra temperaturen rommet hadde før ovnen startet, så en termostat som bare kjøles ned igjen
ikke gir varsel. Samme rom varsler høyst én gang på 6 timer.

**Ovnen er trolig for liten:** Står en ovn på over 85 % av tiden en uke og rommet er under settpunktet, sier
tipset om rommet mister varmen fort (sjekk dør, vindu, tetting) eller holder den som de andre (da er det trolig
ovnen som ikke rekker), med utetemperaturen.

**Utetemperatur:** Med en utetemperatur lærer den også hvor fort hvert rom faller per grad forskjell inne–ute
(målinger med under 3 °C forskjell telles ikke). Etter 5 slike målinger viser Varme-fanen hva rommet vil falle ved
−10 °C ute. Før det gjelder det vanlige snittet. Utetemperaturen velges under **Konfigurer på nytt → Bereder,
komfort og nattsenk**. Er ingen valgt, brukes uteluftsensoren til ventilasjonen.

### Gulvvarme

Gulvvarme på badene (termostater lagt inn under Konfigurer på nytt → **Ferie**, med effektsensor) regulerer seg
selv. Effektstyring har én fast temperatur per gulv: den du velger på siden eller på termostaten. Når et gulv skal
vente, senkes termostaten 2 grader (ikke under termostatens minste), og den settes tilbake til den faste temperaturen
etterpå. Vårt eget senkede settpunkt blir aldri den nye faste temperaturen, også om tilbakesettingen ikke kom fram
eller Home Assistant startet på nytt midt i.

- **Hver sin tur** (minst to gulv): varmer ett gulv og et annet starter, venter det siste. Med tre eller flere varmer
  bare ett om gangen. Den som har ventet, går først neste gang; har flere ventet, går den som slapp inn sist.
  Forrangen gjelder bare om gulvet faktisk vil varme innen 10 minutter etter at det slapp inn.
- **Vent ved effekttopp** (også med ett gulv): ser timen ut til å gå over timesgrensen (den laststyringen bruker),
  venter gulvet som startet sist. Billadingen telles ikke med, fordi laststyringen struper bilen når huset trenger
  plassen; gulvet venter bare på resten av huset. Det regnes med gulvets lærte varmetid, så et gulv som bare trenger 20 minutter,
  ikke teller hele timen. Det slipper inn når det er plass (ofte neste time), med 0,1 kWh margin så det ikke går av
  og på.
- Begge slipper inn når gulvet har ventet så lenge at det ventes å ha falt en halv grad (lært nedkjøling, 15–60 min),
  eller når det er mer enn **største fall** under den faste temperaturen. Justerer du for hånd, gjelder det, og
  gulvet senkes ikke før det har varmet ferdig.

Varmetid, pause og nedkjøling per gulv, minutter samtidig og minutter ventet (også for effekttopp) vises på
Varme-fanen.

### Ferie

Fanen **Ferie** senker huset mens dere er borte og varmer det opp til dere er hjemme.

- **Turer:** legg inn avreise og hjemkomst på fanen, eller la kalenderen gjøre det: hendelser med nøkkelordet
  (standard «ferie») i tittelen blir turer av seg selv. Heldagshendelser får avreise kl. 10 første dag og hjemkomst
  kl. 12 siste dag (endres under Innstillinger → Ferie). Sett hjemkomst til det tidligste dere kan komme.
  Endres hendelsen mens dere er borte, følger hjemkomsten med. En tur som er avsluttet eller slettet, kommer ikke
  tilbake selv om hendelsen fortsatt ligger i kalenderen.
- **Termostater:** ovnene i listen er med, og flere termostater (varmepumpe, gulvvarme på bad) legges til under
  **Oppsett** på fanen. Per termostat velger du type (ovn, gulvvarme eller varmepumpe), hva som skjer (senk, av eller
  ikke endre) og bortetemperatur (standard 16° for ovner, 20° for gulvvarme, 17° for varmepumpe). Endrer du
  bortetemperaturen mens dere er borte, gjelder den med en gang.
- **Kalender, nøkkelord, personer og Proximity** velges også under Oppsett (eller Konfigurer på nytt → Ferie).
  Endringene samles til du trykker «Lagre og start på nytt». Lar du personer og Proximity stå tomme, følger ferien
  bare kalenderen.
  Effektstyring starter på nytt i noen sekunder når du endrer dem. En ferie som pågår, fortsetter.
- **Ned:** ovnene ved avreise. Gulvvarmen slås av før, fordi den holder på varmen: så lenge før at rommet faller
  omtrent 1 grad (lært), standard 8 timer.
- **Opp:** hver termostat starter når (settpunkt − temperatur nå) / oppvarming per time + en halv time er igjen til
  hjemkomst. Oppvarmingen læres per termostat; før det brukes 12 timer for gulvvarme og 3 timer for ovner. Ovnene
  varmes gjennom listen innenfor effektgrensen, så hjemkomsten ikke gir ny topp. Starttidene regner med at de deler på
  den. Blir det ledig effekt før neste starttid, starter neste ovn med en gang.
- **Varmepumpen først:** kryss av «Får varme fra pumpen» for ovnene i rommene varmepumpen når. Ved planlagt hjemkomst
  starter pumpen 3 timer (kan endres) før den første av dem. Ovnene starter senere jo varmere rommet er blitt, og tar
  bare resten. Kommer dere hjem før planen, er det ikke noe forsprang.
- **Hjem før:** er noen (valgte personer) hjemme i 10 minutter, avsluttes ferien. En
  telefon eller bil som ble igjen hjemme, teller ikke.
- **På vei hjem:** med avstandssensorer fra Proximity starter oppvarmingen når en av dere er innenfor 35 km i luftlinje
  og har kommet minst 10 km nærmere på 20 minutter. Telefonene og bilene du velger, får et varsel med
  knappen «Avslutt ferien». Ferien avsluttes
  av seg selv når dere har vært fremme i 10 minutter. Snur dere (ikke nærmere på 30 minutter), senkes varmen igjen.
  Regelen gjelder fra 2 timer etter avreise. Står en telefon plutselig som hjemme uten å ha kommet nærmere først, teller
  den ikke her.
- **Ovner som er av** tar ofte ikke imot en ny temperatur. Da styrer listen etter bortetemperaturen likevel, og den
  sendes på nytt når ovnen slås på. Det samme gjelder den vanlige temperaturen ved hjemkomst.
- **Aldri varmere:** et rom som vanligvis står lavere enn bortetemperaturen, beholder den lave temperaturen.
- **Én og én:** alle kommandoer til termostatene går med et halvt sekunds pause mellom, så Zigbee-nettet ikke får alt
  på en gang. Det gjelder også listen til vanlig. Brannalarm, brannfare og utkobling av laster venter ikke.
- **Svarer ikke en termostat** når temperaturen skal settes tilbake, prøves den hvert minutt til den svarer.
- **Komfortplan og nattsenk** venter mens ferien har senket varmepumpen. Den får temperaturen planen sier når
  ferien er over.
- **Bereder:** «Av, varm før hjemkomst» står av og fylles helt før dere kommer hjem (standard 6 timer før), og
  varmes helt opp hver 7. dag mot legionella. «Bare billige timer» lar den gå i den billige perioden (natt, også i
  helgene) med Norgespris eller fastpris, og i de billigste timene i døgnet (standard 5) med spotavtale. Er tanken
  ikke blitt full det siste døgnet, fylles den likevel før hjemkomst. «Som vanlig» lar den være.
- **Merket «ferie»** står på ovner, gulvvarme, varmepumpe og ventilasjon som ferien har endret, med det som er vanlig.
  Ovner som holdes av, vises uten avvik. Komfortplanen vises som ventende til ferien slipper varmepumpen.
- **Borte nå:** knappen på fanen, eller `switch.effektstyring_ferie`, for turer som ikke er planlagt.
- **Sparing:** forbruket per døgn mot det huset vanligvis bruker de samme timene, i kWh og kroner, også mens dere er
  borte, og hvilke forbrukere sparingen kommer fra. «Vanlig» er døgnene før avreise, og er ikke justert for vær.
  Etter hjemkomst telles oppvarmingen med til rommene er omtrent som før, i høyst ett døgn. Billading, vask og annet
  med egen måler holdes utenfor da.
- **Grafer:** romtemperaturene og forbruket, med ferien skravert.
- **Lært:** oppvarming og nedkjøling per termostat, med kurve og logg.
- **Vanlig forbruk påvirkes ikke:** timene dere er borte, holdes utenfor husprofilen, tipsene, prognosene og planene
  for bereder og bil. Mens dere er borte, regner prognosen med det lave forbruket fram til hjemkomst. Grafer over
  målt forbruk og kostnad viser det huset faktisk brukte. Er det mindre enn åtte døgn uten ferie i timeloggen, brukes
  alle døgnene.
- **Tidligere turer:** døgn, kWh og kroner spart, og om alle rom var varme ved hjemkomst.

Settpunktene huskes av integrasjonen, så egne input_number-hjelpere og ferie-automasjoner kan slettes.

Hver seksjon i innstillingene og hvert kort på Ferie-fanen har et **ⓘ** som forklarer hvordan det virker (hold over,
eller trykk på mobil).

### Dører og vinduer

Under Konfigurer på nytt → **Dører, vinduer og brannalarm** velger du dør- og vindussensorer per ovn. Står en åpen i
over 2 minutter, slås ovnen av og tar ikke plass i listen (også om den står «alltid på»), og avviksvarselet holdes
tilbake. Når den har vært lukket i 1 minutt, styres ovnen som vanlig igjen. Står den åpen i over 30 minutter, kommer
ett varsel (varseltypen «Dør eller vindu åpent»), med navnet og rommet til sensoren. Siden viser «dør åpen» på ovnen.

### Brannalarm

Velg røykvarslerne i samme steg (valgfritt). Går en av dem: laderen stoppes, alle ovner (også «alltid på») og berederen slås av,
og alle trinn kobles ut. Du får en alarm med hvilken varsler og hvilket rom (området til sensoren eller enheten). Det
holdes slik til du trykker **Gjenopprett etter brannalarm** på siden (eller
`button.effektstyring_gjenopprett_brannalarm`), og det går først når røykvarslerne er stille. «Alle på» og
«Gjenopprett laster» virker ikke under brannalarm.

**Med brannalarm i TTS-soner** (TTS-soner 0.17 eller nyere, røykvarslere valgt under *Alarm*): Effektstyring bruker
de samme røykvarslerne, så du velger dem bare ett sted (de du har valgt her, gjelder også). Selve alarmen, med alle
høyttalere, kritisk push og kvittering, kommer fra TTS-soner. Herfra kommer bare en kort info, uten tale, om at
strømmen er koblet ut og at du må trykke Gjenopprett. En røykvarsler som mister kontakten, meldes av enhetsvakten i
TTS-soner når den er på, og vises da bare her på siden.

**Brannfare i ett rom:** måler en termostat 40 °C eller mer i over et minutt (Innstillinger → Ovner → «Brannfare
over», 0 slår av), slås bare ovnen i det rommet av, og du får en alarm med rom og temperatur. Den styres igjen når
rommet har vært 5 grader under grensen i 10 minutter. Resten av huset går som før.

### Varsler

Varslene sendes med [TTS-soner](https://github.com/Fervere/ha-tts-soner) (se [TTS-soner](#tts-soner)). Under ⚙ → Varsler
velges mottakere og høyttalere per prioritet, og **Hva som varsles**: kapasitetstrinn, utkobling, sikring, måling,
sensorer og måleravvik, lader, nattsenk, varmepumpens temperatur, varmepumpe som ikke varmer, ukesoppsummering og månedsrapport. Alt logges på siden uansett.
Rett etter månedsskiftet kommer en **månedsrapport** med trinn, toppdøgn, strømregning, spart med Norgespris og hva
som brukte mest.

### Analyse og tips

Integrasjonen ser på forbruket per time per forbruker (31 døgn), døgntoppene og det den har lært, og viser bare tips
som gjelder deg nå:

- **Hva lager toppene:** hvilke forbrukere som gikk i timen med månedens toppdøgn, og hva trinnet hadde blitt uten
  de flyttbare (bereder, lader, egne apparater)
- **Nær neste trinn:** hvor lite som skal til, og hva det koster
- **Kveldstoppen:** når døgnets topp ofte kommer kl. 16–21 mens berederen eller bilen går
- **Dyre timer:** flyttbart forbruk i timer som var dyrere enn den billigste samme døgn, med anslått besparelse
  (eller andel utenfor billig periode med fast pris)
- **Lading:** hvor mye som skjer i billig periode
- **Ovner:** ovner som står på nesten hele tiden uten å nå settpunktet, og ovner som slås av og på mye
- **Bereder:** forslag om Smart, og varsel hvis tanken ikke blir full om natten
- **Måler:** hvis effektsensoren avviker fra målerens teller

De tre viktigste kommer også i månedsrapporten. Første tips kommer etter tre døgn med timelogg.

### Tidslinje og av/på-statistikk

Kortet **Siste døgn** viser hva styringen har gjort, med tid og grunn: utkoblinger og innkoblinger, nødstopp,
ladestart og -stopp, bereder av/på og ovner som slås på og av av listen. De
siste 200 hendelsene lagres, og kortet kan filtreres.

Hver ovn viser hvor mange ganger den er slått på i dag (↻). Ukesoppsummeringen tar med hvor ofte styringen har
slått på ovner, og nevner ovner som er slått på mer enn 12 ganger på ett døgn, med forslag til hva som kan justeres.

### Kapasitetsledd

Integrasjonen regner ut trinnet ditt, månedskostnaden og hvor mye **inneværende time tåler**. Trinnet er snittet av
månedens tre høyeste timer fra tre ulike døgn. Ved oppstart hentes månedens timer fra Home Assistant-statistikken
for husets effektsensor, så trinnet er riktig også rett etter installasjon. Begrunnelsen står i sensoren og på siden,
for eksempel:

> Trinn 5–10 kWh, snitt 8,10 kWh (topp 3 av 29 døgn). Denne timen tåler 10,00 kWh.

**Timesgrense** (under ⚙ → Grenser) har tre valg: **Av**, **Fast** (en fast kWh-grense) og **Etter kapasitetstrinn**. Med Etter kapasitetstrinn brukes dette som timesgrense. Én time får aldri bruke mer enn
trinngrensen minus **bufferen** (standard 0,5 kWh), siden huset har forbruk som ikke styres. Den kan få mindre
hvis månedens topper ellers ville løftet snittet over grensen.

**Maks kapasitetstrinn** velger hvilket trinn timesgrensen holder seg innenfor:

| Valg | Virkning |
|---|---|
| Automatisk | Bli i trinnet måneden allerede er i. De første tre døgnene: forrige måneds trinn |
| Et trinn, f.eks. 5–10 kWh | Timen får bruke opptil 10 kWh minus bufferen, også om måneden er lavere nå. Er måneden allerede over, holdes dagens trinn. |

Ved månedsstart er snittet kunstig lavt (døgn som mangler teller som 0), så **Automatisk** holder deg innenfor
forrige måneds trinn til måneden har tre døgn. **Høyeste trinn for Automatisk** setter et tak: med 2–5 sikter
Automatisk aldri høyere enn 5 kWh i timen, heller ikke ved månedsstart. Er måneden allerede over taket, holdes
dagens trinn. Er forrige måned ukjent, venter timesgrensen og varslene om at timen
gir nytt trinn til da. Trinngrenser og
priser legges inn under **Konfigurer → Kapasitetsledd** (standard 2, 5, 10, 15, 20 kWh og 170–1215 kr).

### Prognoser

Etter en uke med timelogg regner integrasjonen fremover ut fra hvordan du bruker strøm (arbeidsdager og fridager
hver for seg):

| Hvor | Hva |
|---|---|
| Strøm-fanen og Nå-kortet | **Trinnet ved månedsslutt** med sannsynlighet, f.eks. «2–5 kWh 72 % · 5–10 kWh 28 %». Resten av måneden simuleres 2000 ganger med døgntopper fra de siste 31 døgnene. |
| Timeforbruk | **Resten av dagen** som svake søyler og forventet topp, f.eks. «forventet topp 3,8 kWh kl. 17». Knappen **Prognose** skjuler den. |
| Strøm-fanen | **Strømregningen for hele måneden**: forbruket så langt pluss resten av måneden time for time, med prisen du har hatt samme klokkeslett. Kapasitetsleddet er veid etter sannsynligheten for hvert trinn, og spennet viser hva det trolig ender på. |
| Strøm-fanen | **Norgespris-taket**: hvor mange kWh måneden ligger an til mot taket. |
| Nå-kortet (spotavtale) | **I morgen**: de billigste tre timene og den dyreste timen. |

Toppene i historikken er allerede styrt av automatikken, så prognosen regner med at den holder som før.
Med arbeidsdag-sensor fra Workday-integrasjonen hentes arbeidsdag og fridag for hver dato (også helligdager som
25. og 26. desember) med `workday.check_date`. Uten den regnes mandag–fredag som arbeidsdager.

Strøm-fanen viser også **Timeforbruk** for i dag og i går: hver time som søyle, døgnets topp (den som teller),
timen nå som estimat og streken for det timen tåler. De første tre døgnene i måneden viser kortet og Nå-kortet
hvilket trinn du **ligger an til** (snittet av døgnene så langt), i tillegg til trinnet så langt.

Du får varsel når timen ligger an til å gi nytt trinn (fra 20 minutter ut i timen, så en
kort topp tidlig i timen ikke varsles), og når trinnet endres.

### Klar til avreise

Lademodus **Klar til avreise** lader til *Lad til* % innen `time.effektstyring_avreise`:

- kWh som trengs = (mål − batterinivå) × batterikapasitet / 0,9
- lader i de billigste kvarterene før avreise, regnet med hele prisen med avtalen din (spot, Norgespris eller
  fastpris) pluss nettleie dag/natt. Med Norgespris er energiprisen lik, så alle nattkvarterene koster det samme
  og ladingen spres jevnt over natten fra kl. 22. Med spotpris velges de billigste kvarterene fra Nord Pool-sensoren
- kvarter som er innenfor **Like priser innenfor** (Innstillinger → Billading, standard 5 øre/kWh) av det dyreste
  som trengs, tas med. Da lades det med lavere strøm over lengre tid, som gir lavere timetopper (kapasitetsleddet)
  for noen få øre ekstra. 0 gir lading bare i de aller billigste kvarterene
- med timesgrense regner planen bare med plassen grensen (minus bufferen) gir etter husets vanlige forbruk den
  timen. Husets forbruk er lært uten berederen og uten bilen selv
- rekker ikke de billige kvarterene, tas de nest billigste med, så bilen blir klar til avreise
- **så lav og jevn strøm som mulig**: den laveste strømmen som blir ferdig en halvtime før avreise, med 10 %
  margin. Timer der huset bruker mye og grensen gir mindre, får det de kan, og resten tas igjen i de andre. Trengs
  bare noen prosent, lades det med 6 A hele veien. Andelen av grensen bilen faktisk trekker (lært) er regnet med
- marginen gjør at bilen ligger litt foran planen, så strømmen **trappes ned** underveis og mot slutten: ned bare
  i trinn på minst 2 A med minst en halvtime imellom. Henger den etter (minst 2 A), går den opp med en gang
- bilen melder batterinivået i hele prosent. Mellom meldingene regnes det som er ladet siden med (høyst 0,9 %),
  så planen ikke tror den henger etter og øker strømmen i små hopp mot slutten
- et kvarter som er påbegynt, lades ferdig

Panelet viser periodene, snittprisen, når ladingen starter, når den blir ferdig etter planen og en stripe fra nå
til avreise med periodene planen lader i.

**Traff planen?** Bil-fanen har en tabell med én rad per tur med *Klar til avreise* (fra bilen er koblet til i
planmodus til avreise, til den kobles fra eller til lademodus endres): batterinivå før og etter mot målet, kWh, snittprisen
ladingen faktisk kostet, snittprisen om den hadde ladet for fullt med en gang («straks»), kostnad, hva planen sparte og
om bilen var klar (med klokkeslett den ble ferdig). Øverst står hvor mange turer som var klare, og sum spart. De siste 30
turene lagres, og tidslinjen får en linje ved hver avreise.

Laststyringen kan fortsatt ta ned strømmen, men en lav og jevn plan ligger som regel godt under det som er
ledig. Uten kjent batterinivå lader den som i Smart-modus.

**Batterikapasiteten læres** (Innstillinger → Billading → Batterikapasitet automatisk, på som standard): etter hver
lading der batteriet steg minst 20 % regnes kWh fra nettet delt på økningen, ganget med 0,9. Batterinivået fra bilen
kommer ofte sent, så økningen måles 10 minutter etter at ladingen stoppet. Snittet av de 5 siste brukes. Bil-fanen
viser hver lading (dato, fra → til %, kWh, per 100 % og resultat) og hvordan verdien har endret seg.

**Hvem lagde toppen:** når laster kobles ut, sikringen er truet eller bilen strupes, viser varselet og ladeloggen hvem
som brukte mest akkurat da, f.eks. «varmepumpe 2,1 kW, bereder 2,0 kW».

### Komfortplan og nattsenk

**Komfortplan:** Varmepumpen får tre temperaturer per døgn (standard 05:00 22°, 08:00 20°, 15:00 22°).
Deaktiver din egen forvarmingsautomasjon når du slår dette på.

Varsler for varmepumpen i komfortplanen (velges under *Hva som varsles*, bare push, ingen høyttaler):

- **Temperaturen er endret** (info): når planen eller slutten på nattsenkingen stiller varmepumpen, og når noe annet
  endrer settpunktet i Home Assistant (manuelt eller en automasjon). Endringer med fjernkontrollen til en IR-styrt
  varmepumpe ser ikke Home Assistant.
- **Varmepumpen varmer ikke** (advarsel): rommet er minst 0,5° under settpunktet og har steget under 0,4° på
  30 minutter etter at planen stilte den, eller har vært så kaldt i 45 minutter. Nyttig for IR-styrte varmepumper, som
  kan være av selv om Home Assistant viser at de varmer. Du får beskjed når rommet blir varmere igjen.

**Nattsenk under lading:** Begynner bilen å lade etter kl. 22, senkes de valgte enhetene 2°. Temperaturen settes
tilbake når bilen har fått 10 kWh, når bilen har stått uten lading i 10 minutter, eller senest kl. 04:30, før
morgenvarmen. Det skjer høyst én gang per natt. Har noen endret temperaturen underveis, røres den ikke.
Er en enhet av eller utilgjengelig når senkingen slutter, settes den tilbake så snart settpunktet er synlig igjen.
Velg helst bare varmepumpen. Noen panelovner slår seg på når temperaturen endres.

### Sikringen (eksempel 50 A)

| Måling | Handling |
|---|---|
| Over *Maks strøm* (45 A) | Bilen ned. Ovner kobles ut etter 10 s hvis huset alene er over. |
| Over sikringen (50 A) | Bilen ned straks. Ovner kobles ut uten ventetid hvis huset alene er over, eller etter 20 s hvis bilen ikke tar ned. |
| Over *Maks strøm* i 2 min selv om bilen er bedt om å ta ned | Ovner kobles ut (laderen eller skyen svarer ikke). |
| Over 1,1 × sikringen (55 A), målt strøm eller effekt delt på spenning | Nødstopp: bilen stopper, og alle trinn kobles ut straks. Alarm. |
| Over sikringen (50 A) sammenhengende i 5 min | Nødstopp som over. Kommer bare når utkoblingen etter prioritet ikke greier å få strømmen ned, f.eks. med stekeovn og annet som ikke styres. |
| Ingen måling i 30 s | Billadingen stopper. Ovnene blir stående som de er. |
| Ingen måling i 30 min | Utkoblede ovner slås på igjen. Billadingen er fortsatt stoppet. |

Korte topper rett over sikringen (et ovnselement som slår inn) gir ikke nødstopp: en automatsikring tåler
1,13 × merkestrømmen i minst en time. Er strømmen over sikringen i 10 sekunder, kommer en advarsel uten høyttaler (høyst
hvert 10. minutt) og beskjed når den er under igjen. Bare nødstoppen gir alarm. Hver periode over sikringen telles i ukestatistikken (antall,
tid til sammen, lengste og høyeste strøm) og vises på kortet **Nå**: rød ramme og tid over sikringen mens det
pågår, ellers ukens perioder med de siste fem.

Grensen som brukes, er den laveste av **Maks strøm**, **Effektgrense** (W) og det **Timesgrensen** (kWh, minus
en buffer på 0,5 kWh) tåler resten av timen, regnet over minst 10 minutter. Timesgrensen holder kapasitetsleddet
i nettleien nede.

Mot sikringen brukes den høyeste av strømmålingen (A) og effekt ÷ spenning (W/V). Den som oppdateres
raskest, slår derfor gjennom først.

## Oppgradere fra 2.x

Versjon 3.0 har bare én liste med ovner. Ved oppgradering slås gruppe A og B sammen til «Ovner», og disse
forsvinner: intervall, pause, «Bytt nå», behovsstyring, sperrer, egne effektsensorer per gruppe, «Merkeeffekt
bereder» (læres nå alltid), handlingene `effektstyring.rotate_now` / `set_active_group` / `generate_dashboard`
og sensorene for aktiv gruppe, neste/forrige bytte, bytter i dag, ovnsbudsjett, ekstra ovner og per gruppe.
Automasjoner og dashbord som bruker dem må oppdateres. Siden i menyen erstatter det genererte dashbordet.

## Konfigurer på nytt

Alt her kan også endres på **Innstillinger**-siden i Effektstyring. Menyen er en reserve.

Effektstyring → ⋮ → **Konfigurer på nytt** er en meny: Ovner og effektsensorer · Måling, priser og forbrukere ·
Sikring og utkobling · Billader · Bereder, komfort og nattsenk · Dører, vinduer og brannalarm · Ferie. Endringene lagres når du velger **Lagre og start på
nytt**.

## Installasjon

Krever Home Assistant 2026.3 eller nyere.

1. HACS → ⋮ → **Custom repositories** → `https://github.com/Fervere/Effektstyring`, type **Integration**.
2. Last ned **Effektstyring** og start Home Assistant på nytt.
3. **Innstillinger → Enheter og tjenester → Legg til integrasjon → Effektstyring**.

Uten HACS: kopier `custom_components/effektstyring` til `config/custom_components/` og start på nytt.

### Bytte fra egne automasjoner

Integrasjonen erstatter disse. **Deaktiver dem samme dag**, ellers styrer to ting de samme ovnene og laderen:

- blueprinten *Ovner rotasjon 50/50* og `input_select.ovner_rotasjon_retning`
- *Sikkerhet: Trinnvis Laststyring (50A Sikring)*
- *Smart EV Charging* og skriptet *Car Charger - Set Current Safe*
- forvarmingsautomasjonen for varmepumpen, hvis du bruker komfortplanen
- automasjoner som styrer varmtvannsberederen
- template-sensorene *Charging Target Raw*, *Stable Charging Target*, *Notnode Smart Ladestrøm* og *Charging Debug*
- hjelpere som bare brukes av disse: `input_boolean.sikkerhet_effekttopp_aktiv`, `input_number.sikkerhet_laststyring_trinn`,
  `input_number.sikkerhet_bil_lade_tak`, `input_number.car_charger_limit`, `input_number.car_charger_adjustment_threshold`,
  `input_number.car_min_battery_level`, `input_number.target_soc`, `input_number.charger_hourly_kwh_limit`, `input_number.charger_energy_buffer_kwh`, `input_number.charger_hold_seconds`, `input_number.charger_ema_alpha`, `input_number.charger_baseline_load` og `input_select.car_charging_mode`


**Strømpris og kostnad** (fra 3.9). Integrasjonen regner ut hele prisen selv, så disse trengs ikke lenger:

- template-sensorene for totalpris: *Totalpris inkludert grid, el_company og Strømstøtte*
  (`sensor.nordpool_calculated_price`) og *Totalpris Norgespris-modell* (`sensor.totalpris_norgespris_modell`),
  med `raw_today`/`raw_tomorrow`-attributtene. Erstattes av `sensor.effektstyring_strompris`, `_strompris_norgespris`
  og `_strompris_spot`
- prishjelperne: `input_number.energiledd_dag`, `input_number.energiledd_natt_helg`, `input_number.stroemselskap_paslag`,
  `input_number.norgespris_kwh`, `input_number.enovaavgift`, `input_number.forbruksavgift_jan_mar` / `_apr_sep` /
  `_okt_des`, `input_number.stromstotte_prosent`, `input_number.stromstotte_terskel`, `input_number.vat_percent`,
  `input_number.nettleie_fastledd` og bryterne `input_boolean.include_grid`, `include_el_company`, `include_vat` og
  `include_government_support`. Verdiene legges i stedet under ⚙ → Strømselskap, Nettselskap og Staten
- nettleie- og kapasitetsledd-maler som bruker `sensor.average_peak_hour_energy`; bruk
  `sensor.effektstyring_kapasitetsledd`, `_kapasitetstrinn` og `_kapasitetsledd_kostnad`
- Node-RED-flyter som teller kWh og kostnad per minutt (f.eks. fanene «Strøm» og «Vaskemaskin»): kostnad per
  forbruker ligger i `sensor.effektstyring_stromkostnad_i_dag` / `_maned` (attributter) og på Strøm-fanen
- Integral-hjelperen for husets kWh: bruk `sensor.effektstyring_husets_energi` som Strømnett i Energi-dashbordet,
  og `sensor.effektstyring_strompris` som pris

Behold selve Nord Pool-sensoren (spotprisen), arbeidsdag-sensoren og HAN-sensorene; integrasjonen leser dem.
Integrasjonen *energytariff* kan også fjernes hvis du bare brukte den til kapasitetsleddet.

Ikke slett noe før integrasjonen har gått noen dager og tallene stemmer (sammenlign `sensor.effektstyring_strompris`
med den gamle totalpris-sensoren, og kapasitetsleddet med nettselskapets side).

## Oppsett

**Steg 1 – ovner:** navn og ovnene som skal styres (`climate`).

**Steg 2 – sensorer:** husets totale effekt (`sensor.aidon_active_power_import`).
Sperren `input_boolean.sikkerhet_effekttopp_aktiv` trengs ikke lenger.

**Steg 3 – effektsensor per ovn:** hentes automatisk fra ovnens enhet. Steget vises bare hvis noen ovner mangler
sensor, og da bare for dem. `sensor.effektstyring_ovner_effekt` er summen av ovnenes sensorer.

Mangler noen ovner sensor etter oppsettet, står det på siden under Ovner, og det kommer et varsel under
**Innstillinger → Reparasjoner** der du kan legge dem til. Varselet forsvinner når alle har sensor. Har ovnene ingen
sensor, kan du ignorere det. Uten sensor brukes merkeeffekten.

**Steg 4 – sikring og prioritet:**

| Felt | Eksempel |
|---|---|
| Strøm (A) | `sensor.aidon_current_l1` |
| Spenning | `sensor.aidon_voltage_l1` (ellers 230 V) |
| Hovedsikring | 50 A |
| Etikett lav / medium | `prioritet_lav` / `prioritet_medium` |

Etikettene kan ligge på entiteter eller enheter. Fra en enhet tas bare vanlige entiteter med (ikke innstillinger),
av typene climate, switch, input_boolean, water_heater, fan og light.

**Steg 5 – billader (valgfritt):**

| Felt | Eksempel |
|---|---|
| Easee-lader | enheten i Easee-integrasjonen |
| Laderstatus | `sensor.garasje_status` |
| Laderens effekt | Easee-laderens effektsensor |
| Batterinivå | `sensor.polestar_2_battery_charge_level` |
| Arbeidsdag | `binary_sensor.arbeidsdag_sensor` |
| Ekstra ladetak | valgfri sensor eller tall i ampere |
| Strømpris (valgfritt) | En totalpris-sensor i kr/kWh eller øre/kWh. Uten den brukes prisen integrasjonen regner ut |

Laderen styres med `easee.set_circuit_dynamic_limit` på fase 1, slik som i skriptet ditt. Det sendes ingen kommando når bilen ikke er koblet til (laderstatus `disconnected`), og når statusen er ukjent (oppstart, Easee-skyen nede) kan grensen bare gå ned. Tidslinjen viser «Lading startet» først når laderen faktisk lader.

Kall til Easee holdes nede, siden skyen kan svare «429 Too Many Requests» og stenge ute en stund ved for mange:

| Regel | Verdi |
|---|---|
| Økning | Høyst én per 60 s, og til 1 A under det som er ledig, så små svingninger ikke gir nye kall |
| Små senkinger (under 4 A, under sikringen) | Høyst én per 15 s |
| Store senkinger, stopp, over sikringen, nødstopp | Med en gang |
| Over 30 kall siste time | Ingen økninger, så kallene spares til å gå ned |
| Svar 429 fra Easee | 5 minutters pause for vanlige kall (nødstopp sendes likevel) |

`sensor.effektstyring_kommandoer_til_laderen` viser antall kall siste time, og det står også i Billading-kortet.

### Grafer

Ikonet ved tannhjulet (eller `/effektstyring/grafer`) åpner en egen side med grafer for 6 timer, 24 timer eller 7 døgn:

- **Effekt:** hus uten bil, billader, totalt og tillatt grense.
- **Ladestrøm** med hver justering markert nederst (grønn opp, gul ned).
- **Timeforbruk:** kWh per time mot timesgrensen eller trinngrensen, rødt over grensen, og månedens døgntopper mot trinnene.
- **Strøm mot sikring** med sikringen og maks strøm som streker.
- **Utkoblingstrinn** over tid, og **bereder** med effekt og når den var på.
- **Ovner:** temperatur mot settpunkt per ovn med når den var på, og effekt per ovn.

### Stabil lading

Bilen er regulatoren, men den skal ikke flytte seg for hver lille topp:

- **Sikring og maks strøm** reagerer straks på faktisk måling (ampere fra HAN og W/V, høyeste av dem).
- **Timesgrensen** regnes i kWh: brukt så langt pluss husets snitt og bilen for resten av timen. Bilen endres bare når
  estimatet går over grensen minus bufferen, eller er mer enn **Stabiliseringsbuffer** (standard 1 kWh) under. Da settes
  den midt i båndet. De siste 10 minuttene er båndet halvparten.
- **Husets forbruk** jevnes over **Snitt for husforbruk** (standard 2 min).
- **Rett etter en ny ladestrøm** oppdateres HAN og laderen ikke samtidig. I opptil 90 s regnes bilen med det den er satt
  til, og huset aldri lavere enn snittet, så bilen ikke settes for høyt. Når laderen viser det den ble satt til (etter
  minst 20 s), brukes målingene igjen.
- **Grense satt i bilen**: tar bilen fast minst 2 A mindre enn den har fått i 15 minutter (under 90 % batteri), er
  grensen satt i selve bilen. Da kommer en advarsel på push (én gang per lading), andelen av grensen bilen trekker læres
  ikke av det, og ladeplanen regner med det bilen faktisk tar (`car_cap` på `sensor.effektstyring_ladeplan`), så
  «Rekker avreise» stemmer. Laderen får fortsatt full strøm, så det merkes straks grensen i bilen skrus opp.

**Ladestatistikk** (ikonet i Billading-kortet, eller `/effektstyring/lading`) viser justeringer siste minutt, siste
time og i dag, søyler per time for siste døgn, hvor ofte en endring ble holdt igjen og hvorfor, og en logg med fra → til,
årsak, husets forbruk og timeestimatet. `sensor.effektstyring_ladejusteringer` har det samme.

### Automatisk justering

Tre verdier lærer integrasjonen selv etter hver hele time der bilen har ladet i minst 30 minutter med timesgrense
(timer med nødstopp eller målefeil telles ikke):

| Verdi | Opp når | Ned når | Grenser |
|---|---|---|---|
| Stabiliseringsbuffer | Flere justeringer enn **Mål for justeringer per time** (standard 6): +0,2 kWh | Halvparten av målet eller færre, og ubrukt plass i timen: −0,1 kWh | 0,3–3 kWh |
| Minste endring | Over målet og de fleste justeringene var små: +1 A | En tredjedel av målet eller færre: −1 A | 1–4 A |
| Buffer timesgrense | Timen gikk over grensen: +0,2 kWh | Et døgn uten at det skjedde: −0,05 kWh | 0,2–1,5 kWh |

Hver har en bryter «… automatisk» (på som standard). Av: tallet du har satt brukes. Det som er lært og hvorfor står
under **Automatisk justering** i Ladestatistikk og i tidslinjen. Sikring, maks strøm og nødstopp justeres aldri
automatisk.

**Steg 6 – bereder og varmepumpe (valgfritt):** berederens bryter, effektsensor og temperatursensor,
varmepumpen for komfortplanen, enhetene som skal senkes om natten og utetemperaturen (valgfri).

## Ventilasjon

Under **Konfigurer på nytt → Ventilasjon** velger du viftetrinnet til aggregatet (en `select` med trinn), en effektsensor og hvem som må være ute. Under **Andre tegn på at noen er hjemme** kan du velge brytere og sensorer som også teller som at noen er hjemme, for eksempel Gjester, Barnevakt, `switch.tts_soner_baby_sover` eller en sensor for tilstedeværelse. Er én av dem på, settes ikke viften ned. I neste steg velger du trinnet hjemme og borte, og sensorer for ute, tilluft, avtrekk, gjenvinner, ettervarmer og filteralarm. De foreslås fra samme enhet som viften.

- Når alle valgte personer har vært ute en stund (15 min, ⚙ → Ovner), settes viften fra hjemme-trinnet til borte-trinnet, og tilbake når noen kommer hjem. Ukjent posisjon teller som hjemme. Under ferie står den på borte-trinnet.
- Bare hjemme-trinnet endres. Står viften forsert (for eksempel av en dusjautomasjon) eller er satt for hånd, røres den ikke. Settes den om mens den er senket, gjelder det nye valget. Det gjelder også om den settes tilbake til hjemme-trinnet: da står den til noen kommer hjem.
- Fanen **Ventilasjon** viser trinnet, temperaturene, gjenvinneren, ettervarmeren og effekten, med grafer for hver av dem. Ettervarmeren får egen rad i «Av og på», og forbruket kommer med i «Hva bruker mest».
- Filteralarmen gir varsel én gang per dag.

## Kontroller i dashbordet

| Entitet | Funksjon |
|---|---|
| `number.effektstyring_maks_strom` | Strømgrense (standard 45 A) |
| `number.effektstyring_effektgrense` | Grense i W (0 = av) |
| `number.effektstyring_timesgrense` | kWh per klokketime (standard 10, 0 = av) |
| `select.effektstyring_lademodus` | Av / Smart (billige timer) / Klar til avreise / Lad nå |
| `time.effektstyring_avreise` | Avreise for ladeplanen |
| `select.effektstyring_maks_kapasitetstrinn` | Automatisk eller høyeste trinn timesgrensen holder seg innenfor |
| `number.effektstyring_buffer_timesgrense` | Hvor langt under grensen timen skal holde seg |
| `switch.effektstyring_komfortplan` / `_nattsenk_under_lading` | Varmepumpens plan og nattsenk |
| `button.effektstyring_send_oppsummering` | Send ukesoppsummeringen nå |
| `number.effektstyring_maks_ladestrom` | Øvre ladestrøm |
| `number.effektstyring_lade_til` | Stopper ved dette batterinivået, starter igjen 2 % under |
| `number.effektstyring_min_batteri` | Smart-modus lader uansett under dette batterinivået |
| `button.effektstyring_gjenopprett_laster` | Koble inn alle trinn nå |
| `switch.effektstyring_lager_mat` | Holder av plass til komfyren. `until` er når det er over, `paused` er det som viker nå |
| `sensor.effektstyring_lager_mat_siste_7_dager` | Hvor ofte «Lager mat» er brukt, med tid og hva som måtte vike |
| `switch.effektstyring_lager_mat_automatisk` | Komfyren starter «Lager mat» selv, når måling er valgt (av som standard) |
| `sensor.effektstyring_komfyr_effekt` | Komfyr, platetopp og stekeovn til sammen (W), når måling er valgt |
| `number.effektstyring_lager_mat_tid` | Hvor lenge «Lager mat» varer (15–180 minutter) |
| `switch.effektstyring_automatikk` | Automatikk for alle grupper: på når minst én står på, slår alle av eller på |
| `switch.effektstyring_automatikk_ovner` | Automatikk for ovnene (listen og settpunktene) |
| `switch.effektstyring_automatikk_gulvvarme` | Automatikk for gulvvarmen (bytte på, vente ved effekttopp) |
| `switch.effektstyring_automatikk_bereder` | Automatikk for berederen. Av: står på, termostaten styrer |
| `switch.effektstyring_automatikk_billader` | Automatikk for laderen. Av: full strøm, integrasjonen sender ingen nye grenser |
| `switch.effektstyring_automatikk_laststyring` | Laststyringen. Av: ingen trinn kobles ut |
| `button.effektstyring_alle_pa` | Slå på alle ovnene (unntatt alltid av) |
| `select.effektstyring_<ovn>_styring` | Auto / Alltid på / Alltid av per ovn |

Smart-modus lader på fridager og mellom 22 og 06 (endres i innstillingene). Uten kjent batterinivå venter den.
Ukjent arbeidsdag regnes som arbeidsdag.

## Sensorer

| Entitet | Innhold |
|---|---|
| `sensor.effektstyring_tillatt_effekt` / `_ledig_effekt` | Grensen nå og hvor mye som er ledig |
| `sensor.effektstyring_laststyring_trinn` | 0, 1 (lav ute) eller 2 (lav og medium ute) |
| `binary_sensor.effektstyring_laststyring_aktiv` | Laster ute eller bilen strupet |
| `binary_sensor.effektstyring_effekttopp_fare` | Timen ligger an til å gå over grensen laststyringen bruker. Tidligst 20 minutter ut i timen, og når det har vart i ett minutt |
| `binary_sensor.effektstyring_malefeil` | Måleren svarer ikke |
| `sensor.effektstyring_ladestrom` / `_ladestatus` | Satt ladestrøm og hvorfor |
| `sensor.effektstyring_kapasitetsledd` | Snitt av månedens tre høyeste timer (ulike døgn). Kan brukes i stedet for `sensor.average_peak_hour_energy` i nettleie-templaten din. |
| `sensor.effektstyring_trinngrense` | Trinngrensen timesgrensen holder seg innenfor (kWh), med buffer og hva timen tåler som attributter |
| `sensor.effektstyring_kapasitetsledd_forrige_maned` | Sluttsnittet for forrige måned, med trinn, kostnad og de tre toppdagene |
| `number.effektstyring_<ovn>_merkeeffekt` | Merkeeffekt per ovn i W. 0 = lær fra effektsensoren |
| `sensor.effektstyring_kapasitetstrinn` / `_kapasitetsledd_kostnad` | Trinn og kr per måned |
| `sensor.effektstyring_timen_taler` | kWh timen tåler før nytt trinn, med begrunnelse |
| `sensor.effektstyring_ligger_an_til_trinn` | Trinnet måneden ligger an til (prognosen når det er 7 døgn med data, ellers snittet så langt) |
| `sensor.effektstyring_stromregning_prognose` | Hele månedens regning i kr: strøm, kapasitetsledd og faste beløp |
| `binary_sensor.effektstyring_god_tid_for_strom` | På når nettleien har nattpris, timen har minst 1,5 kWh igjen og ingenting er koblet ut. Fin til oppvaskmaskin og andre ting som kan startes senere |
| `sensor.effektstyring_ladeplan` | kWh som trengs til avreise, timer og planlagt strøm |
| `sensor.effektstyring_ferdig_ladet` | Beregnet ferdig ladet (rundet til 5 min), med `ready_by_departure` |
| `sensor.effektstyring_lading_kwh_igjen` / `_lading_kostnad` | kWh fra nettet til målet, og hva det koster med prisen nå |
| `sensor.effektstyring_bereder_status` / `_bereder_timer` | Berederens tilstand og driftstimer i døgnet |
| `binary_sensor.effektstyring_nattsenk` | Temperaturen er senket mens bilen lader |
| `sensor.effektstyring_ukestatistikk` | Utkoblinger, nødstopp, perioder over sikringen, billading, bereder, høyeste time og ovner som sliter |
| `sensor.effektstyring_timesforbruk` / `_estimat` | kWh denne timen |
| `sensor.effektstyring_status` / `_ovner_pa` | Styringen går / er avslått, og antall ovner på |
| `sensor.effektstyring_snittemperatur` / `_snittavvik` | Snitt for alle ovnene |
| `sensor.effektstyring_<ovn>_temperatur` / `_settpunkt` / `_avvik` | Per ovn |
| `sensor.effektstyring_ovner_oppstarter` / `_ovner_tid_pa` | Oppstarter og timer på i dag for alle ovnene (nullstilles ved midnatt), med tallet per ovn i detaljene. Verdien ligger i HAs langtidsstatistikk: velg «endring» per dag i statistikkgrafen, gjerne sammen med utetemperaturen |
| `binary_sensor.effektstyring_<ovn>_avviksvarsel` | For kaldt over grensen lenge nok mens ovnen ikke varmer (ovn som ikke trekker strøm, eller holdt av for lenge), eller for varmt mens ovnen står på (termostat eller rele som ikke slår av). Kaldt mens ovnen varmer (kulde, vind) og for varmt med ovnen av (peis, sol) gir ingen alarm. «Kaldt avvik bare når ovnen ikke varmer» i Innstillinger → Ovner slår av det første, og grensen 0 slår av varselet helt |
| `sensor.effektstyring_ovner_effekt` / `_ovner_energi` | Alle ovnene (krever effektsensorer) |
| `sensor.effektstyring_strompris` | Din strømpris nå, alt inkludert (kr/kWh), med oppdeling som attributter |
| `sensor.effektstyring_strompris_norgespris` / `_strompris_spot` | Samme pris med Norgespris og med spot (med strømstøtte) |
| `sensor.effektstyring_husets_energi` | kWh i sanntid, rettet etter målerens teller (Energi-dashbordet) |
| `sensor.effektstyring_stromkostnad_i_dag` / `_stromkostnad_maned` | Kostnad, med kostnad per forbruker som attributter |
| `sensor.effektstyring_spart_norgespris_maned` | Hva Norgespris har spart mot spot denne måneden |
| `sensor.effektstyring_stromkostnad_total` | Løpende kroner til Energi-dashbordet (nullstilles aldri) |
| `button.effektstyring_gjenopprett_brannalarm` | Tilbake til vanlig styring etter brannalarm |
| `select.effektstyring_<ovn>_styring` | Auto / Alltid på / Alltid av per ovn |

## Innstillinger (Konfigurer)

| Innstilling | Standard |
|---|---|
| Grense for listen | Effekt (W) |
| Effektgrense for ovnene / Antall ovner på | 2000 W / 3 |
| Økning når huset ellers er rolig / ved oppvarming etter ferie | Av / 50 % |
| «Alltid på» teller med i grensen | Av |
| Kaldt / varmt avvik, forsinkelse | 2,0° / 3,0° / 45 min |
| Ventetid før utkobling | 10 s |
| Ventetid før innkobling | 10 min |
| Margin ved innkobling | 1500 W |
| Minste / største ladestrøm | 6 A / 32 A |
| Minste endring ladestrøm | 1 A |
| Billige timer | 22–06 |
| Buffer timesgrense | 0,5 kWh |
| Trenger varme under | 0,3° under settpunkt |
| Batterikapasitet | 78 kWh |
| Bereder: minste driftstid / min / maks temperatur | 4 t / 55 °C / 70 °C (effekten læres, ellers 2000 W) |
| Trinngrenser / priser | 2,5,10,15,20 / 170,290,465,715,965,1215 |
| Komfortplan | 05:00 22°, 08:00 20°, 15:00 22° |
| Nattsenk / til bilen har fått / senest til | 2° / 10 kWh / 04:30 |
| Varsler | Via TTS-soner, ingen push-mottakere, høyttaler og kvittering ved alarm |

Innstillingene er delt i seksjoner. Ovner, sensorer, lader, bereder og varmepumpe endres på Innstillinger-siden
i Effektstyring, eller med **Konfigurer på nytt**.

## Varsler

Alle varsler vises på **Effektstyring-siden** under bjella øverst, med prioritet og tid. Det gjelder også når
ingen mottakere er valgt. Bjella viser antall uleste, og de siste 50 varslene lagres. `sensor.effektstyring_siste_varsel`
har siste varsel med `message`, `priority`, `time` og `unread`.

Prioritetene er `alarm` (nødstopp, måling borte), `advarsel` (utkobling, nytt trinn, over sikringen, sensor
mangler, laderen svarer ikke) og `info` (innkobling, lading ferdig, sensor tilbake, nattsenk, ukesoppsummering).

### TTS-soner

Varslene sendes med `tts_soner.varsle` fra [TTS-soner](https://github.com/Fervere/ha-tts-soner), som tar seg av push
til Android og iPhone, høyttalere etter reglene for babyrom, gjester og natt, nattkøen, varselloggen og alarmer som må
kvitteres. TTS-soner må være installert og satt opp med push-mottakere. Uten TTS-soner vises varslene bare på siden.

Under **⚙ → Varsler** (eller **Konfigurer → Varsler**):

| Valg | Hva det gjør |
|---|---|
| Varsle med TTS-soner | Av og på (også bryteren `switch.effektstyring_varsler_til_tts_soner`) |
| Send fra | Laveste prioritet som sendes |
| Push for info / advarsel / alarm til | Mottakerne fra TTS-soner per prioritet. Ingen valgt: ingen push for den prioriteten |
| Spill på høyttalere | Prioritetene som sendes med `varsle_tts` (advarsler spilles alltid av TTS-soner) |
| Ignorer søvn og nattkø | Prioritetene som spilles med en gang selv om noen sover |
| Må kvitteres | Prioritetene som gjentas til noen trykker **Kvitter** eller **Stille**. Samme problem er én alarm (`alarm_id: effektstyring_<gruppe>`) |
| Kvitter automatisk når problemet er løst | Alarmen kvitteres og push fjernes når f.eks. målingen er tilbake |
| Gjenta hvert / Gi opp etter | Minutter. Tomt: som i TTS-soner |
| Høyttalere ved alarm | Som i TTS-soner, alle, etter reglene, valgte alarmhøyttalere eller ingen |
| Lagre i varselloggen | Prioritetene som lagres i loggen og kalenderne i TTS-soner |
| Vis type som undertittel | «Effektstyring · Kapasitetstrinn» |
| Trykk på varselet åpner Effektstyring | Lenke til siden |
| Knapp «Åpne Effektstyring» | Ekstra knapp i push |

Tittelen er hendelsen («🚨 Sikring truet»), meldingen er detaljene, og høyttalerne får teksten uten emoji. Er det
til sammen mer enn 160 tegn, leses bare tittelen opp.

Prioritetene: sikring truet og måler borte er **alarm**; sensor mangler, laderen svarer ikke, nytt trinn og brannfare
er **advarsel**; utkobling og innkobling av laster, nattsenk og oppsummeringer er **info**. Vil du ikke høre info,
tar du info ut av *Spill på høyttalere*.
Et problem og «løst»-varselet har samme `tag`, så «løst» erstatter problemet på mobilen.

Alle varsler sendes også som hendelsen `effektstyring_load` med `type: notification`, `title`, `message` og `priority`.

## Sensoralarm

`binary_sensor.effektstyring_sensoralarm` slår inn når en valgt sensor eller enhet har vært borte
(`unavailable`/`unknown`) i 5 minutter, eller i 30 sekunder for strøm- og effektmåleren. Du får varsel med hva som
mangler og hva det betyr, og et nytt varsel når den er tilbake. Siden viser det samme øverst.

| Mangler | Hva skjer |
|---|---|
| Både strøm og husets effekt | Billadingen stoppes etter 30 s. Etter 30 min slås utkoblede ovner på igjen, og berederen slås av når termostaten har brutt. |
| Én av dem | Den andre brukes. Uten husets effekt stopper timesforbruk, timesgrense og kapasitetsledd. |
| Spenning | Regner med 230 V |
| Laderens effekt | Utilgjengelig: bilens effekt regnes som 0, så bilen kan bli strupet mer enn nødvendig. Bare gammel (Easee melder bare når effekten endres): siste verdi brukes, men aldri mer enn laderen er satt til |
| Laderstatus | Ser ikke om bilen er koblet til: ladingen kan gå ned, men startes ikke og økes ikke før status er tilbake |
| Batterinivå | «Lad til» og «Klar til avreise» virker ikke. Smart venter på billige timer. |
| Arbeidsdag | Alle dager regnes som arbeidsdager |
| Strømpris | Ingen ladekostnad |
| Ekstra ladetak | Billadingen stoppes |
| Easee svarer ikke | Nytt forsøk hvert 30. sekund (5 s ved nød), varsel én gang |
| Bereder (bryter) | Kan ikke styres |
| Berederens effekt | Venter opptil 1 time før av (releet skånes) og bruker lært effekt |
| Vanntemperatur | Styres etter driftstimer |
| Ovn | Hoppes over i listen, vises som problem |
| Ovnens effekt | Listen bruker lært effekt |
| Varmepumpe | Komfortplan og nattsenk venter, og senkingen settes tilbake når den er tilbake |

## Varsler og hendelser

Varsler sendes ved utkobling, innkobling, nødstopp, målefeil, når laderen ikke svarer,
ved nattsenk, ved nytt kapasitetstrinn og når timen ligger an til å gi nytt trinn.

Hver søndag kl. 19 kommer en **ukesoppsummering**: høyeste time, trinn, antall utkoblinger og nødstopp,
kWh til bilen, timer på berederen, og ovner som har varmet for fullt i over 3 timer uten å nå settpunktet
(minst 1° under). Det siste tyder på en for liten ovn, trekk eller et åpent vindu.

For egne automasjoner finnes hendelsene `effektstyring_load` (`type`: `shed`, `restore`, `emergency`,
`sensor_fault`, `sensor_ok`, `sensor_missing`, `sensor_back`, `notification`, `tier`, `setback`, `comfort`, `summary`, `week_closed`) og `effektstyring_deviation`.

## Begrensninger

- Styringen kjører i Home Assistant. Er Home Assistant nede, beskytter ingenting sikringen, bortsett fra sikringen selv.
  Easee har egen lastbalansering (Equalizer) som virker uten Home Assistant, hvis du ønsker et ekstra lag.
- Easee styres via skyen og bruker noen sekunder på å endre strømmen. Kortvarige topper over grensen kan derfor forekomme.
- Ladestrømmen styres på én fase (enfase-anlegg).
- Timesgrensen krever husets effektsensor. Med bare strømsensor brukes kun Maks strøm og Effektgrense.
- Merkeeffekten per ovn og bereder er den høyeste målingen. Hopp på over 50 % fra forrige verdi ignoreres.
- Frigjort effekt per trinn måles som fall i forbruket rett etter utkoblingen og kan påvirkes av andre laster.
- Timesforbruk og kapasitetsledd beregnes fra effektsensoren og kan avvike litt fra nettselskapets tall.
- Integrasjonen er ikke et sikkerhetssystem og erstatter ikke sikringer, termostater eller overopphetingsvern.

## Utvikling

```bash
pip install -r requirements_test.txt ruff
ruff check . && pytest tests
```

Lisens: MIT
