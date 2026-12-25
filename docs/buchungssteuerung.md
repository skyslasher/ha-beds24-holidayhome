# Buchungssteuerung für Home Assistant

Zwei Integrationen und zwei Automationsvorlagen:

| Teil | Aufgabe |
|---|---|
| `custom_components/beds24_calendar` | Modul 1: holt Buchungen aus Beds24 und zeigt sie als Kalender |
| `custom_components/booking_control` | Modul 2: macht daraus Ereignisse und Zeitfenster je Wohneinheit |
| `blueprints/automation/buchungssteuerung` | Vorlagen, um damit Aktionen auszulösen |

**Voraussetzung:** Home Assistant 2026.12.2 oder neuer. Ältere Versionen haben eine [kritische Sicherheitslücke](https://www.home-assistant.io/blog/2026/12/11/critical-security-update-in-home-assistant-2026-12-2/) bei der Verarbeitung fremder Daten, und Buchungen enthalten Texte von Gästen. Technisch laufen die Module ab 2026.2.

Getestet mit Home Assistant 2026.2.3, 2026.10.4 und 2026.12.3 gegen ein nachgebautes Beds24. Der Kalender läuft auch mit einem echten Beds24-Konto.

## Installation

1. Lege in Home Assistant eine Sicherung an und aktualisiere auf 2026.12.2 oder neuer.
2. Installiere die Dateien nach der [Anleitung im README](../README.md#installation) und starte Home Assistant neu.
3. Erstelle in Beds24 unter Einstellungen > Marktplatz > API einen Invite-Code mit den Leserechten `bookings`, `bookings-personal` und `properties`. Für [QR-Codes in Mailings](qr-webspace.md) kommt das Schreibrecht `bookings` dazu. Für Preisfelder brauchst du zusätzlich `bookings-financial`. Rechte lassen sich später nicht ändern, dafür ist ein neuer Code nötig. Ihn trägst du beim Beds24-Konto im Menü über **Neu konfigurieren** ein, Kalender und Einstellungen bleiben erhalten.
4. Füge unter Einstellungen > Geräte & Dienste die Integration **Beds24 Kalender** hinzu und gib den Code ein.
5. Lege dort über **Kalender hinzufügen** deine Kalender an.
6. Füge die Integration **Buchungssteuerung** hinzu. Lege zuerst Wohneinheiten an, danach Zeitfenster.

Beide Integrationen lesen von sich aus nur aus Beds24 und schalten nichts. Andere Module können über `beds24_calendar.api.async_set_info_code` einen Info-Code schreiben.

## Felder und Info-Codes wählen

Im Kalender stehen alle Buchungsfelder und die in deinen Buchungen gefundenen Info-Codes zur Auswahl. Eigene Eingaben sind möglich:

| Eingabe | Ergebnis |
|---|---|
| `lang` | Schlüssel `lang` mit der Sprache der Buchung |
| `info:TUERCODE` | Schlüssel `tuercode` mit dem Text des Info-Codes |
| `pin=info:TUERCODE` | derselbe Text unter dem Schlüssel `pin` |
| `info:*` | alle Info-Codes der Buchung |

Groß- und Kleinschreibung der Info-Codes ist egal. Leere Werte entfallen. Kommt ein Code mehrfach vor, gilt der neueste Eintrag. Fehlt er bei einer Gruppenbuchung, gilt der Wert der Hauptbuchung.

Die Paare stehen im Langtext des Kalendereintrags, eine Zeile je Paar:

```
buchung: 12345678
status: confirmed
lang: de
pin: (geheim)
```

Automationen müssen diesen Text nicht zerlegen. Sie bekommen dieselben Daten strukturiert im Feld `data`.

**Blindbuchungen** (in Beds24 gesperrte Zeiträume) erscheinen im Kalender, wenn du dort **Blindbuchungen übernehmen** einschaltest. Auslösen tun sie zunächst nichts. Sollen sie wie eine Gästebuchung wirken, schalte in der Wohneinheit **Blindbuchungen wie Gäste behandeln** ein.

**Abweichende An- und Abreisezeiten** einzelner Buchungen kommen aus einem Info-Code oder Feld, das du je Kalender auswählst, zum Beispiel `info:ARRIVAL-TIME`. Beginn und Ende des Kalendereintrags richten sich danach, und damit auch alle Zeitfenster und Ereignisse. Lesbar sind Angaben wie `11:00`, `11.30`, `11 Uhr` oder `2 pm`. Fehlt die Angabe, gilt die normale Zeit. Ist sie nicht lesbar, gilt ebenfalls die normale Zeit, und im Langtext steht ein `hinweis`.

**Vergangene Buchungen** bleiben 90 Tage nach der Abreise im Kalender. Die Zahl ist je Kalender einstellbar, von 0 bis 1095 Tagen. So lange speichert Home Assistant auch die zugehörigen Gästedaten. Ausgelöst wird durch vergangene Buchungen nichts.

**Geheime Schlüssel** erscheinen weder im Kalender noch in Ereignissen, weil beides in der Datenbank von Home Assistant landet. Andere Integrationen lesen sie über die Schnittstelle unten. Der Buchungsstand selbst liegt unverschlüsselt in `.storage`, wie alle Zugangsdaten in Home Assistant, und ist damit auch in Sicherungen enthalten. Mit `info:*` musst du geheime Codes einzeln als geheim eintragen.

## Sofortige Aktualisierung (optional)

Ohne Webhook werden Änderungen alle 5 Minuten abgeholt. Für sofortige Aktualisierung öffne **Konfigurieren** beim Beds24-Konto und trage die gezeigte Adresse in Beds24 als Buchungs-Webhook ein. Home Assistant muss dafür aus dem Internet erreichbar sein. Beds24 meldet nicht jede Änderung, der regelmäßige Abruf läuft deshalb weiter.

## Von Hand abgleichen

Auf der Geräteseite des Beds24-Kontos (Einstellungen > Geräte & Dienste > Beds24 Kalender) startet der Knopf **Jetzt abgleichen** sofort einen Abruf. Er lädt auch neue Räume und geänderte An- und Abreisezeiten.

## Wenn eine Buchung fehlt

Öffne **Entwicklerwerkzeuge > Aktionen**, wähle **Buchung prüfen** (`beds24_calendar.check_bookings`) und gib die Buchungsnummer oder einen Tag im Zeitraum an. Die Antwort nennt je Kalender den Grund. Sie enthält keine Gästedaten.

## Schnittstelle

### Zustände

Für alles, was an oder aus sein soll:

| Entität | Bedeutung |
|---|---|
| Wohneinheit: Belegt | eine Buchung läuft |
| Wohneinheit: Nächste Anreise, Nächste Abreise | Zeitpunkte |
| Zeitfenster: Aktiv | mindestens eine Buchung braucht das Zeitfenster; Attribute `bookings`, `next_start`, `active_until` |

Ein Zeitfenster kann mehrere Wohneinheiten umfassen. Es bleibt an, bis keine davon es mehr braucht. Das ist der richtige Weg für gemeinsame Heizkreise und Warmwasserbereiter.

Ein Zeitfenster kann auf bestimmte Buchungen beschränkt sein. Du wählst einen Schlüssel, danach die Werte, bei denen es gilt. Ohne Werte reicht es, dass der Schlüssel ausgefüllt ist und nicht `0`, `nein`, `no`, `false`, `off` oder `aus` lautet.

Der Beginn darf aus einer Entität kommen, die den Vorlauf in Minuten liefert. Ein begonnenes Zeitfenster bleibt an, auch wenn der Vorlauf danach sinkt.

### Ereignisse

Für alles, was einmal je Buchung passieren soll. Alle Ereignisse heißen `booking_control_event`:

| `type` | Wann | Zusätzliche Felder |
|---|---|---|
| `booking_created` | Buchung ist neu | `initial`: true bei der ersten Einrichtung |
| `booking_changed` | Zeit, Status, Titel oder ein Feld hat sich geändert | `changed`, `previous` |
| `booking_cancelled` | storniert, gelöscht oder nicht mehr dieser Wohneinheit zugeordnet | `reason` |
| `arrival`, `departure` | An- und Abreisezeit | `reason` |
| `window_started`, `window_ended` | Zeitfenster dieser einen Buchung | `window`, `window_id`, `reason` |

Immer enthalten: `booking_id`, `unit`, `unit_id`, `start`, `end`, `status`, `summary`, `data`, `secret_keys`.

`reason` ist `time`, `cancelled`, `rescheduled` (verschoben), `extended` (nach dem Ende verlängert), `no_match` (Filter passt nicht mehr) oder `unit_removed`.

Eine Buchung über mehrere Wohneinheiten erzeugt je Wohneinheit ein Ereignis. Der Schlüssel ist also immer `unit_id` und `booking_id` zusammen.

Nach einem Neustart werden verpasste Übergänge nachgeholt, sobald Home Assistant läuft. Ein Zeitfenster, das währenddessen ganz begonnen und geendet hat, wird übersprungen. Stürzt Home Assistant genau beim Auslösen ab, kann sich ein Ereignis wiederholen.

### Aktion

`booking_control.get_bookings` liefert laufende und kommende Buchungen, wahlweise nach `unit` oder `booking_id`. Mit `include_secrets: true` sind geheime Werte dabei. Angemeldete Personen brauchen dafür Administratorrechte.

### Für eigene Integrationen

```python
from custom_components.booking_control.api import (
    async_get_stays,
    async_get_windows,
    async_subscribe,
)
```

`async_get_windows` liefert je Zeitfenster `id`, `name`, `unit_ids`, `lead_entity` und unter `active` die gerade laufenden Aufenthalte.

Zielsysteme mit eigenem Bestand, wie UniFi Access, sollen nicht nur auf Ereignisse reagieren. Sie gleichen den ganzen Bestand ab: beim Start, bei jedem Aufruf von `async_subscribe` und zusätzlich regelmäßig. So heilt sich auch ein Ausfall des Zielsystems. Liefert eine der beiden Abfragen den Wert `None`, ist der Stand unbekannt und es darf nichts gelöscht werden. Ab Version 0.1.1 ist der Stand schon beim ersten Signal nach dem Laden abrufbar.

## Verhalten bei Störungen

- Ist Beds24 nicht erreichbar, gilt der letzte bekannte Stand weiter, auch nach einem Neustart. Der Sensor "Letzter Abgleich" zeigt sein Alter.
- Fehlt eine Buchung in der Antwort, fragt das Modul sie einzeln nach. Erst wenn Beds24 Storno oder Löschung bestätigt, gilt sie als entfernt.
- Fehlt ein Kalender, meldet Home Assistant das unter Reparaturen. Bestehende Buchungen bleiben.
