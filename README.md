# Beds24-Buchungen für Home Assistant

Buchungen einer Ferienimmobilie aus [Beds24](https://beds24.com) steuern das Haus: Heizung und Warmwasser laufen rechtzeitig an, Gäste bekommen ihren Türzugang, und nach der Abreise geht alles wieder zurück.

Das Repository enthält sieben Integrationen und drei Automationsvorlagen. Jede Integration wird einzeln eingerichtet. Kalender und Buchungssteuerung sind die Grundlage, alles andere ist wählbar.

| Teil | Version | Aufgabe | Anleitung |
|---|---|---|---|
| `beds24_calendar` | 0.3.2 | Buchungen aus Beds24 als Kalender | [Buchungssteuerung](docs/buchungssteuerung.md) |
| `booking_control` | 0.2.0 | Ereignisse und Zeitfenster je Wohneinheit | [Buchungssteuerung](docs/buchungssteuerung.md) |
| `booking_access` | 0.4.0 | Türzugang per PIN und QR-Code in UniFi Access | [Türzugang](docs/tuerzugang.md) |
| `booking_qr_web` | 0.1.2 | QR-Codes auf Webspace für Mailings aus Beds24 | [QR-Codes](docs/qr-webspace.md) |
| `booking_heating` | 0.1.1 | Heizung und Warmwasser mit Vorlauf und Legionellenlauf | [Heizung und Warmwasser](docs/heizung-warmwasser.md) |
| `booking_wifi` | 0.1.1 | neues WLAN-Passwort je Buchung in UniFi, mit QR-Code | [WLAN-Passwort](docs/wlan-passwort.md) |
| `booking_display` | 0.1.0 | Sprache und Eigentümermodus der Displays | [Displays](docs/sprache-eigentuemermodus.md) |
| Vorlage `musikanlage.yaml` | | Musikanlage einschalten und zurücksetzen | [Musikanlage](docs/musikanlage.md) |
| Vorlagen `buchungsereignis.yaml`, `zeitfenster_schalten.yaml` | | eigene Automationen auslösen | [Buchungssteuerung](docs/buchungssteuerung.md) |

`booking_qr_web` braucht zusätzlich `booking_access`.

**Stand:** Alle Teile sind automatisch gegen nachgebaute Dienste und Geräte getestet. Mit echten Diensten laufen bisher der Kalender und das Anlegen von Gastnutzern in UniFi Access. Was noch zu prüfen ist, steht in der jeweiligen Anleitung.

## Voraussetzung

Home Assistant 2026.12.2 oder neuer. Ältere Versionen haben eine [kritische Sicherheitslücke](https://www.home-assistant.io/blog/2026/12/11/critical-security-update-in-home-assistant-2026-12-2/).

## Installation

1. Lege in Home Assistant eine Sicherung an.
2. Lade das Repository über **Code > Download ZIP** herunter und entpacke es.
3. Kopiere die Ordner `custom_components` und `blueprints` in den Konfigurationsordner von Home Assistant (dort liegt `configuration.yaml`). Nicht benötigte Integrationen kannst du weglassen.
4. Starte Home Assistant neu.
5. Richte zuerst [Kalender und Buchungssteuerung](docs/buchungssteuerung.md) ein, danach die übrigen Teile nach ihrer Anleitung.

**Aktualisieren** geht genauso: Ordner überschreiben, neu starten. Die Einstellungen bleiben erhalten.

Über HACS lassen sich die Teile nicht gemeinsam installieren, denn HACS verwaltet nur [eine Integration je Repository](https://hacs.xyz/docs/publish/integration/).

## Aufbau

| Ordner | Inhalt |
|---|---|
| `custom_components` | die Integrationen |
| `blueprints` | die Automationsvorlagen |
| `docs` | Anleitungen |
| `examples` | Beispiel für ein Dashboard |
| `tests` | Tests für alle Teile |

## Tests

```
uv venv -p 3.14 .venv
uv pip install -p .venv -r requirements_test.txt
.venv/bin/python -m pytest
```

Eigene Integrationen können auf der [Schnittstelle der Buchungssteuerung](docs/buchungssteuerung.md#schnittstelle) aufbauen.
