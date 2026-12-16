# Musikquiz Plus für Music Assistant

Ein Community-Plugin für [Music Assistant](https://music-assistant.io), das neben dem
eingebauten **Music Quiz** läuft und es erweitert. Es ersetzt das Original nicht und wird
getrennt von Music Assistant aktualisiert.

## Funktionen

| Funktion | Stand |
| --- | --- |
| **Begleitbildschirm** für den Fernseher: Runde, Countdown, wer schon geantwortet hat, Punktestand. Nie Titel, Cover oder Antwortoptionen vor der Auflösung. | 0.2 |
| **Intelligenter Ausschnitt:** Songs starten an einer gut erkennbaren Stelle (meist dem ersten Refrain) statt am Intro. Auch für das eingebaute Quiz. | 0.2 |
| **Jahr raten:** Song hören, auf dem Handy das Erscheinungsjahr wählen, Punkte nach Abstand. | 0.2 |
| **Hintergrundfragen:** Song hören, danach eine KI-Frage zu Song oder Künstler mit vier Antworten. | 0.2 |
| **Wer singt das?** Eine Coverversion läuft, gesucht ist der Interpret des Originals. | 0.3 |
| **Intro-Blitz:** 2, dann 5, dann 10 Sekunden vom Songanfang, früher richtig gibt mehr Punkte. | 0.3 |
| **Verfremdet:** rückwärts, doppelt so schnell, Zeitlupe, Mickymaus, tiefe Stimme, nur Bass oder ohne Gesang. | 0.3 |
| **Lyrics ergänzen:** Die Musik stoppt vor einer Zeile, alle tippen die nächsten Worte. | 0.3 |
| **Teams** (2 bis 4) für alle Spielarten, mit Teamwertung auf dem Fernseher. | 0.3 |
| **Themenrunden:** Jahrzehnte, Genres, eigene Lieblingssongs, Meistgespielt, One-Hit-Wonder (KI). | 0.3 |
| **Echo Dots:** Ringlicht zeigt die Spielphase, eine Taste löst den nächsten Schritt aus (über Home Assistant). | 0.3 |

## Begleitbildschirm

Das eingebaute Quiz hat schon einen Präsentationsmodus. Bei *Guess the Song* zeigt er aber
während der Antwortphase alle Antwortoptionen, und das sind die Songtitel. Der
Begleitbildschirm zeigt stattdessen:

- **Lobby:** QR-Code zum Mitmachen und die Spielerliste
- **Antwortphase:** großer Countdown, „x von y haben geantwortet“, Punktestand. Bei *Title
  Reveal* den maskierten Titel, bei *Music Timeline* die Jahre der schon gelegten Songs
- **Auflösung:** Titel und Künstler, Cover, wer richtig lag, Punkte der Runde
- **Ende:** Siegertreppchen

Er folgt automatisch dem gerade laufenden Quiz, man startet das Quiz wie gewohnt in Music
Assistant.

### Adresse

Der Bildschirm läuft auf dem Stream-Server von Music Assistant, den der Fernseher ohne
Anmeldung erreicht:

```
http://<IP von Music Assistant>:8097/quizplus/tv
```

Mit gesetztem Zugangscode (Plugin-Einstellungen) lautet sie `.../quizplus/<Code>`. Die genaue
Adresse und ein QR-Code stehen im Menü der Music-Assistant-App unter „Musikquiz Plus: TV
screen“.

Am LG-Fernseher die Adresse im Webbrowser öffnen und als Lesezeichen speichern.

### Damit der Fernseher den Titel nicht selbst verrät

Spielt der Fernseher die Musik selbst ab (z. B. per DLNA), blendet er Titel und Cover ein.
Deshalb im Quiz den **Venue-Modus** mit einem anderen Player wählen, zum Beispiel den
AV-Receiver per AirPlay, und auf dem Fernseher nur den Begleitbildschirm zeigen.

### Einstellungen

- **Zugangscode** (optional): nur Buchstaben und Ziffern. Ohne Code ist die Adresse `/tv`.
- **Antwortoptionen auf dem Bildschirm zeigen** (Standard: aus), nur fürs eingebaute Quiz.
- **Intelligenter Ausschnitt im eingebauten Quiz** (Standard: an).
- **KI**: für Hintergrundfragen, Wer singt das? und das Thema One-Hit-Wonder.
- **Ringlichter** (optional): Licht-Entitäten aus Home Assistant, durch Kommas getrennt. Blau
  Lobby, Lila Zuhören, Orange Antworten, Grün Auflösung, Weiß Endstand, aus ohne Spiel.
- **Knöpfe** (optional): Entitäten, deren Zustandswechsel den nächsten Schritt auslöst (Start,
  Auflösen, Weiter), z. B. eine `event.*`- oder `binary_sensor.*`-Entität der Echo-Dot-Taste.
  Beides braucht den Home-Assistant-Provider in Music Assistant.

## Eigene Spiele

**Spiel anlegen:** In der Music-Assistant-App im Menü **Musikquiz Plus** öffnen. Dort Spielart,
Player (z. B. den Receiver), Playlists, Rundenzahl und Zeiten wählen und „Spiel anlegen“
tippen. Die Seite zeigt auch die Adresse für den Fernseher und steuert das Spiel (Starten,
Auflösen, Weiter, Beenden).

**Mitspielen:** Der Fernseher zeigt in der Lobby einen QR-Code, der auf
`http://<IP>:8097/quizplus/tv/play` führt. Dort Namen eingeben, fertig. Ein neu geladenes Handy
bleibt derselbe Spieler.

**Jahr raten:** Erst das Jahrzehnt, dann das Jahr wählen und abgeben. Punkte: genau 10, ±1 Jahr
7, ±2 5, ±3 3, ±5 2, ±10 1. Es kommen nur Songs mit verlässlichem Erscheinungsjahr dran
(Sampler, Live-Alben und Soundtracks zählen nicht, weil dort oft das Jahr der Zusammenstellung
steht).

**Hintergrundfragen:** Der Song läuft erst eine Weile (Hörzeit), dann erscheint die Frage. Die
KI schreibt die Fragen schon beim Anlegen des Spiels. Weil KIs bei unbekannteren Songs gern
Fakten erfinden, schätzt sie selbst ein, wie sicher sie ist. Unsichere Fragen fliegen raus und
der nächste Song kommt dran. Punkte: 10 für richtig plus bis zu 5 für Schnelligkeit. Dafür in
den Plugin-Einstellungen eine KI wählen (dieselben, die Music Assistant auch sonst nutzt, z. B.
über Home Assistant).

**Ohne Titel am Fernseher:** Während geraten wird, spielt das Plugin den Ausschnitt als eigene
kurze Audiodatei („Musikquiz“) ab. Receiver und Fernseher zeigen deshalb keinen Titel und kein
Cover. Erst bei der Auflösung läuft der echte Song weiter.

**Wer singt das?** Die KI prüft die Songs der Quellen und nimmt nur sichere Coverversionen.
Am besten eine Playlist mit Coversongs wählen. Punkte wie bei Hintergrundfragen.

**Intro-Blitz:** Erst 2, dann 5, dann 10 Sekunden vom Songanfang, dazwischen je 4 Sekunden
Pause. Richtig in Stufe 1 gibt 10, in Stufe 2 6, in Stufe 3 3 Punkte.

**Verfremdet:** Effekte beim Anlegen auswählen, sie wechseln sich ab. Gesucht ist der Song.

**Lyrics ergänzen:** Braucht synchronisierte Liedtexte, die Music Assistant über einen
Lyrics-Anbieter wie LRCLIB holt. Songs ohne solche Texte werden übersprungen. Groß- und
Kleinschreibung, Akzente, Satzzeichen und kleine Tippfehler zählen nicht. Alle Wörter richtig
gibt 10 Punkte, sonst anteilig bis 8.

**Teams:** Beim Anlegen 2 bis 4 Teams wählen. Mitspieler wählen ihr Team beim Beitreten (sonst
kommen sie ins kleinste) und können es in der Lobby wechseln. Ein Team hat die Summe der Punkte
seiner Mitglieder.

**Themenrunden:** Statt oder zusätzlich zu Playlists Themen und Genres der Bibliothek ankreuzen.
„Meine Lieblingssongs“ sind die Likes des Nutzers, der das Spiel anlegt; die Likes anderer Nutzer bleiben privat. One-Hit-Wonder sucht die KI aus zufälligen
Songs der Bibliothek.

## Intelligenter Ausschnitt

Music Assistant analysiert Songs (Lautstärke- und Gesangsverlauf, Taktanfänge), wenn eine
Audio-Analyse wie *Sonic Analysis* oder *Smart Fades* aktiv ist. Daraus wählt das Plugin den
Startpunkt: laut im Vergleich zum Rest des Songs, mit Gesang, am Beginn eines neuen Abschnitts,
lieber früh als spät, und dann zurück auf den Taktanfang davor. Ohne Analyse startet der Song
bei etwa einem Drittel. Kurze Songs starten am Anfang.

Im eingebauten Quiz springt das Plugin kurz nach Rundenstart an diese Stelle (Einstellung
„Smart snippet in the built-in Music Quiz“). Dafür liest es eine interne Angabe des eingebauten
Quiz; ändert Music Assistant die, passiert einfach nichts und das Quiz läuft wie gewohnt.

## Installation

Music Assistant installiert Community-Plugins nur aus seinem
[Community-Katalog](https://github.com/music-assistant/server/tree/dev/music_assistant/controllers/community_catalog),
und dort muss das Plugin erst eingetragen werden. Bis dahin läuft es in einer
Entwicklungsinstanz von Music Assistant, zum Beispiel in Docker auf einem eigenen Rechner oder
einer VM (nicht auf demselben Host wie das Home-Assistant-Add-on, sonst kollidieren die Ports):

```bash
git clone https://github.com/dwilke99/music-assistant-quiz-plus.git
docker run -d --name ma-quizplus --network host \
  -e PYTHONDEVMODE=1 \
  -v "$PWD/ma-data:/data" \
  -v "$PWD/music-assistant-quiz-plus:/quizplus:ro" \
  ghcr.io/music-assistant/server:latest \
  --dev-providers-dir /quizplus
```

Danach in Music Assistant unter Einstellungen → Plugins „Musikquiz Plus“ hinzufügen (und für
den Begleitbildschirm des eingebauten Quiz auch „Music Quiz“).

## Entwicklung

Voraussetzung ist Python 3.14 und ein Checkout von
[music-assistant/server](https://github.com/music-assistant/server) in einer virtuellen
Umgebung. Die Tests starten einen echten Music Assistant, der dieses Plugin lädt:

```bash
pip install -e ../server pytest pytest-asyncio segno
pytest
```

- `music_quiz_plus/companion.py`: was der Bildschirm zeigen darf (Whitelist, ohne Abhängigkeit
  von Music Assistant testbar)
- `music_quiz_plus/__init__.py`: der Provider, folgt den Events des eingebauten Quiz und
  liefert Seite, Zustand (JSON) und Server-Sent-Events aus
- `music_quiz_plus/snippet.py`: Wahl des Startpunkts aus der Audio-Analyse
- `music_quiz_plus/game.py`: Spiel-Engine aller Spielarten und Teams
- `music_quiz_plus/effects.py`, `lyrics.py`, `themes.py`: Effekte, Lyrics-Runden, Themen
- `music_quiz_plus/ai_questions.py`: Prompt und Prüfung der KI-Fragen
- `music_quiz_plus/scoring.py`: Punkte
- `music_quiz_plus/web/`: Fernseher (`companion.html`), Handy (`play.html`), Spielleitung
  (`host.html`)

## Symbole

Die Symbole der Oberfläche stammen von [Lucide](https://lucide.dev) (ISC-Lizenz, Copyright Lucide Icons and Contributors).
