# Türzugang

Die Integration `booking_access` legt für jede Buchung einen Gastnutzer mit PIN in UniFi Access an. Sie baut auf Modul 1 (`beds24_calendar`) und Modul 2 (`booking_control`) auf.

Getestet mit Home Assistant 2026.2.3, 2026.10.4 und 2026.12.3 gegen ein nachgebautes UniFi Access. An einer echten Konsole werden Gastnutzer angelegt. PIN und QR-Code am Leser, Änderung und Storno sind dort noch nicht bestätigt. Grundlage der Aufrufe ist eine [inoffizielle Aufbereitung](https://unifi-access-api-openapi.pages.dev/api/visitor.html) der Schnittstellenbeschreibung. Die offizielle PDF-Datei war beim Bau nicht erreichbar.

## Verhalten

| In Beds24 | In UniFi Access |
|---|---|
| Buchung kommt herein | Gastnutzer mit Türen, Zeitraum und PIN wird sofort angelegt |
| Zeitraum, Wohneinheit, Name oder PIN ändert sich | Gastnutzer wird angepasst |
| Buchung storniert oder gelöscht | Gastnutzer wird gelöscht |
| Aufenthalt vorbei | Gastnutzer wird gelöscht, die PIN ist wieder frei |

Änderungen wirken, sobald Modul 1 sie abgeholt hat, ohne Webhook also nach etwa 5 Minuten. Zusätzlich gleicht das Modul alle 5 Minuten den ganzen Bestand ab. Wer einen Gastnutzer in UniFi Access von Hand ändert oder löscht, findet ihn danach wieder im Stand der Buchung vor. Andere Gastnutzer rührt das Modul nicht an.

### Ausfall von Home Assistant

Zeitraum, Türen und PIN liegen vollständig in UniFi Access. Fällt Home Assistant aus, öffnen angelegte PINs weiter und enden zur vorgesehenen Zeit. Neue Buchungen, Änderungen und Stornos kommen erst nach dem Neustart an.

Laut [Ubiquiti](https://help.ui.com/hc/en-us/articles/24999589457175-Secure-Reliable-and-UL-294-Compliant-Door-Access-Control-with-UniFi-Access) speichern die Hubs Zugangsdaten auch selbst und öffnen bei Ausfall der Konsole weiter. Kehrt die Konsole zurück, gleichen sich die Hubs von selbst ab. Davon nimmt die Seite Access Ultra und Door Hub Mini wegen ihres kleineren Speichers aus.

## Voraussetzungen

- UniFi Access 1.9.1 oder neuer, nicht auf Identity Enterprise umgestellt.
- Leser mit Tastenfeld. Die PIN muss als Zugangsart am Leser eingeschaltet sein, manche Geräte liefern sie ausgeschaltet.
- Die [PIN-Länge](https://help.ui.com/hc/en-us/articles/29027022553239-Configuring-PIN-Unlock-in-UniFi-Access) in UniFi Access (Einstellungen > Allgemein > PIN) passt zu den PINs in Beds24: 4, 6, 8 Ziffern oder variabel.
- Home Assistant erreicht die Konsole im Netzwerk auf Port 12445.

## Installation

1. Installiere Modul 1 und 2 nach ihrer Anleitung und lege Wohneinheiten an.
2. Installiere die Dateien nach der [Anleitung im README](../README.md#installation) und starte Home Assistant neu.
3. Wähle im Beds24-Kalender das Feld `pin=info:DEINCODE` und trage `pin` als geheimen Schlüssel ein. Kommen Gruppenbuchungen vor, wähle zusätzlich `masterId`.
4. Erstelle in UniFi Access unter Einstellungen > Allgemein > Erweitert ein API-Token mit den Rechten `view:space`, `view:visitor`, `edit:visitor` und `view:credential`. Merke dir das Ablaufdatum.
5. Füge die Integration **Buchungszugang UniFi Access** hinzu.
6. Lege über **Türzuordnung hinzufügen** fest, welche Wohneinheiten welche Türen öffnen.

Das Modul startet im **Testbetrieb** und liest nur. Stimmt die Vorschau, schalte den Testbetrieb unter **Konfigurieren** aus.

## Vorschau

**Auf der Geräteseite** (Einstellungen > Geräte & Dienste > Buchungszugang UniFi Access > Gerät) stehen die sechs nächsten Zugänge als "Zugang 1" bis "Zugang 6", zum Beispiel:

`05.01. 15:00 bis 08.01. 11:00: würde angelegt · Haustür, Wohnung EG`

Ein Klick darauf zeigt Buchungsnummer, Wohneinheit, Türen und den Zustand der PIN einzeln. "Ausstehende Änderungen" zählt, was anzulegen, zu ändern oder zu löschen wäre. Die Seite folgt jedem Abgleich, also spätestens nach 5 Minuten.

**Alle Buchungen** zeigt die Aktion **Zugänge prüfen** unter Entwicklerwerkzeuge > Aktionen. Sie lässt sich auf eine Buchungsnummer oder einen Tag eingrenzen, ändert nichts und nennt auch, warum eine Buchung keinen Zugang bekommt. Beide Anzeigen gibt es auch im echten Betrieb. Gästenamen und PINs erscheinen nirgends.

## Erster Versuch

Für den Anfang eignet sich eine Testbuchung in Beds24: PIN am Leser prüfen, PIN ändern, stornieren.

## QR-Codes

Zu jedem angelegten Zugang erzeugt UniFi Access einen QR-Code, mit dem der Gast statt der PIN öffnen kann. Er gilt für dieselben Türen und Zeiten. Nötig sind UniFi Access 3.3.10, das Recht `view:credential` und ein Leser mit Kamera, an dem QR-Codes als Zugangsart eingeschaltet sind.

**Ablage:** `.storage/booking_access_qr/<Eintrag>/<Buchungsnummer>.png` im Konfigurationsordner. Der Ordner ist nicht über das Netz erreichbar, die Dateien liest nur der Benutzer von Home Assistant. Sie sind in Sicherungen enthalten. Mit dem Zugang wird auch das Bild gelöscht.

**Ansehen:** Auf der Geräteseite gibt es "QR-Code Zugang 1" bis "QR-Code Zugang 6", passend zu den Zeilen der Vorschau. Sie sind ausgeschaltet, denn jede in Home Assistant angemeldete Person kann aktive Bilder sehen, auch ein Display in der Wohnung. Schalte sie nur bei Bedarf ein.

**Für Mailings aus Beds24** stellt das Modul [QR-Codes auf Webspace](qr-webspace.md) die Bilder ins Netz. Andere Integrationen holen das Bild so:

```python
from custom_components.booking_access.api import async_get_qr_code

png = await async_get_qr_code(hass, "12345678")  # None, wenn es keinen gibt
```

`async_get_accesses` nennt alle Zugänge mit Ende und Zeitpunkt des Bildes, `async_subscribe` meldet jeden Abgleich.

Das Bild erst beim Senden abrufen. Wird ein Gastnutzer neu angelegt, etwa weil ihn jemand in UniFi Access gelöscht hat, gilt ein neuer Code. Ob UniFi Access den Code auch bei geänderten Zeiten wechselt, ist nicht dokumentiert. Das Modul holt ihn nach jeder Änderung neu.

Schlägt der Abruf fehl, funktionieren die PINs trotzdem, und unter Reparaturen erscheint eine Meldung.

## Namen der Gastnutzer

Sind im Beds24-Kalender die Felder `firstName` und `lastName` gewählt, übernimmt das Modul sie genau so. Sonst teilt es den Titel des Kalendereintrags: Das letzte Wort wird Nachname, samt Zusätzen wie "van der". Doppelnamen ohne Bindestrich trennt nur die Feldauswahl richtig.

## Türzuordnung

UniFi Access weist Gastnutzern über die Schnittstelle Türen oder Türgruppen zu, keine Zugangsprofile. Eine Türgruppe erfüllt denselben Zweck.

- Mehrere Zuordnungen dürfen dieselbe Tür enthalten, etwa Haustür oder Garage.
- Eine Buchung über mehrere Wohneinheiten bekommt einen Gastnutzer mit allen Türen.
- Beginn und Ende lassen sich gegenüber An- und Abreise verschieben. Ein Gastnutzer hat nur einen Zeitraum. Gelten für eine Buchung mehrere Zuordnungen, zählt der früheste Beginn und das späteste Ende.

## PINs

Eine PIN gehört in UniFi Access immer zu genau einem Gastnutzer. Daraus folgt:

| Fall | Verhalten |
|---|---|
| Gruppenbuchung mit gleicher PIN und gleichem Zeitraum | ein gemeinsamer Gastnutzer, sofern `masterId` gewählt ist |
| Zwei gleichzeitige Buchungen mit gleicher PIN | die zweite bekommt keinen Zugang, Meldung unter Reparaturen |
| Spätere Buchung mit gleicher PIN | wartet, bis die frühere vorbei ist |
| PIN fehlt | kein Zugang, Meldung ab 48 Stunden vor Anreise |
| PIN gelöscht oder ungültig, Zugang besteht schon | die bisherige PIN gilt weiter |
| UniFi Access lehnt die PIN ab | Meldung mit Fehlercode, bisherige PIN bleibt nach Möglichkeit, neuer Versuch stündlich |

Wartende Buchungen sind bei einem Ausfall von Home Assistant nicht abgesichert. Vergib deshalb je Buchung eine eigene PIN.

## Schutz vor falschem Löschen

- Ist der Buchungsstand oder ein Kalender nicht geladen, löscht das Modul keine laufenden oder künftigen Zugänge.
- Verschwindet eine Wohneinheit, bleiben ihre Zugänge, bis du die Zuordnung änderst.
- Beim Entfernen der Integration bleiben alle Gastnutzer in UniFi Access. Nach einer Neuinstallation erkennt das Modul sie an der Bemerkung `home-assistant-buchung:<Nummer>` wieder.

Die PINs liegen unverschlüsselt in `.storage` und damit auch in Sicherungen. In Entitäten und Protokollen stehen sie nicht.
