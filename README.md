# Musikquiz Plus für Music Assistant

Ein Community-Plugin für [Music Assistant](https://music-assistant.io), das neben dem
eingebauten **Music Quiz** läuft und es erweitert. Es ersetzt das Original nicht und wird
getrennt von Music Assistant aktualisiert.

## Funktionen

| Funktion | Stand |
| --- | --- |
| **Begleitbildschirm** für den Fernseher: Runde, Countdown, wer schon geantwortet hat, Punktestand. Nie Titel, Cover oder Antwortoptionen vor der Auflösung. | fertig, Version 0.1 |
| Intelligenter Songausschnitt (Start am Refrain statt am Intro) | geplant |
| Jahreszahl direkt raten | geplant |
| KI-Fragen zu Song und Künstler | geplant |

Das Konzept steht im Claude-Projekt „SmartHome“.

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
- **Antwortoptionen auf dem Bildschirm zeigen** (Standard: aus).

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

Danach in Music Assistant unter Einstellungen → Plugins „Music Quiz“ und „Musikquiz Plus“
hinzufügen.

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
- `music_quiz_plus/web/companion.html`: die Seite für den Fernseher
