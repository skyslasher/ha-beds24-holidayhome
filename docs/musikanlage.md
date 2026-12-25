# Musikanlage

Eine Automationsvorlage, die auf Modul 1 und 2 aufbaut. Sie

- schaltet die Anlage zu Beginn eines Zeitfensters ein,
- setzt sie für jede Buchung einmal auf deine Standardeinstellungen zurück,
- schaltet sie am Ende aus, auch bei Storno oder verkürzter Buchung.

Getestet mit Home Assistant 2026.2.3 und 2026.10.4 und nachgebauten Geräten. Ein Test mit deiner echten Anlage steht aus.

## Voraussetzungen

- Modul 1 und 2 sind installiert, die Wohneinheiten sind angelegt.
- Die Anlage ist in Home Assistant als Mediaplayer (`media_player`) eingebunden, zum Beispiel Sonos, Denon, Yamaha oder WiiM.

## Einrichtung

1. Installiere die Dateien nach der [Anleitung im README](../README.md#installation).
2. Lade unter Entwicklerwerkzeuge > YAML die Automationen neu.
3. Lege in der **Buchungssteuerung** ein Zeitfenster "Musik" an. Vorschlag: Beginn 60 Minuten vor Anreise (`-60`), Ende zur Abreise (`0`). Nutzen mehrere Wohneinheiten dieselbe Anlage, wähle sie alle aus.
4. Erstelle unter Einstellungen > Automationen > Vorlagen eine Automation aus **Buchung: Musikanlage einschalten und zurücksetzen**. Wähle den Sensor "Aktiv" des Zeitfensters und deine Geräte.
5. Teste mit **Aktionen ausführen** im Menü der Automation. Das schaltet sofort ein und setzt zurück, unabhängig von Buchungen. Nicht nutzen, solange Gäste da sind.

Brauchen Räume verschiedene Lautstärken oder Quellen, lege je Gruppe eine eigene Automation an. Alle dürfen dasselbe Zeitfenster nutzen.

## Standardeinstellungen

| Einstellung | Vorgabe |
|---|---|
| Lautstärke | 25 %, Stummschaltung aus |
| Quelle, Klangmodus | unverändert |
| Zufallswiedergabe, Wiederholung | aus |
| Wiedergabe stoppen, Warteschlange leeren | ja |
| Gruppen auflösen | ja; ausschalten, wenn Lautsprecher fest gruppiert sind |

Was ein Gerät nicht kann, wird übersprungen. Fehlen Lautstärke, Quelle oder Klangmodus, erscheint ein Hinweis.

Bass, Höhen und Ähnliches sind je nach Gerät eigene Entitäten. Speichere sie in einer Szene und rufe diese unter **Weitere Aktionen beim Zurücksetzen** auf. Dort passt auch ein Radiosender zur Begrüßung.

Die Vorlage löscht keine Konten, die Gäste an der Anlage angemeldet haben, zum Beispiel Spotify. Home Assistant hat dafür keinen allgemeinen Befehl.

## Verhalten

| Fall | Was passiert |
|---|---|
| Neustart von Home Assistant während des Aufenthalts | nichts, die Einstellungen des Gastes bleiben |
| Abreise, während Home Assistant aus war | Ausschalten wird nach dem Start nachgeholt |
| Gemeinsame Anlage, andere Gäste sind noch da | kein Zurücksetzen und kein Ausschalten |
| Zeitfenster des nächsten Gastes beginnt vor der Abreise des letzten | Zurücksetzen erst bei der Abreise |
| Aufenthalt nach dem Ende verlängert | Einschalten ohne Zurücksetzen |
| Gerät nicht erreichbar | nach 3 Minuten (einstellbar) Hinweis; die übrigen Geräte werden eingestellt |

Ein nicht erreichbares Gerät wird später nicht automatisch nachgeholt. Hinweise erscheinen als Benachrichtigung in Home Assistant; unter **Aktionen bei Problemen** lässt sich das ändern, etwa auf eine Nachricht ans Handy.

## Stromversorgung schalten

Schaltsteckdosen vor der Anlage kannst du unter **Stromversorgung** eintragen. Sie gehen zuerst an und zuletzt aus. Nimm das nur für Geräte, die ein Trennen vom Strom vertragen. Netzwerklautsprecher wie Sonos bleiben besser am Strom.
