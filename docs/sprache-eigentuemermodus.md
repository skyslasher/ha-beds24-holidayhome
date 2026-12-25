# Sprache und Eigentümermodus der Displays

Die Integration **Buchungsanzeige** (`custom_components/booking_display`) setzt je Wohneinheit die Sprache der Displays und meldet, ob gerade der Eigentümer da ist. Sie baut auf Modul 1 und 2 der Buchungssteuerung auf.

**Annahme:** Die Displays zeigen Dashboards von Home Assistant. Für andere Displays gibt es unten einen Weg über Automationen.

Getestet mit Home Assistant 2026.2.3 und 2026.10.4 gegen nachgebaute Buchungen, dazu mit der echten Oberfläche von 2026.10.4 im Browser. Offene Displays wechseln ohne Neuladen. Ein Test mit deinem Beds24-Konto und deinen Displays steht noch aus.

## Vorbereitung

1. Installiere zuerst Modul 1 und 2 der Buchungssteuerung und lege dort die Wohneinheiten an.
2. Trage in Beds24 bei Eigentümerbuchungen einen Info-Code ein, zum Beispiel `EIGENTUEMER` mit dem Text `ja`. Für die Sprache geht das Buchungsfeld `lang` oder ein eigener Info-Code.
3. Nimm beides in die Feldauswahl des Kalenders auf, zum Beispiel `lang` und `eigentuemer=info:EIGENTUEMER`. Für einen eigenen Sprach-Code: `sprache=info:SPRACHE`.
4. Lege unter Einstellungen > Personen je Wohneinheit einen eigenen Benutzer ohne Administratorrechte an und melde die Displays damit an. Home Assistant speichert die Sprache je Benutzer. Teilen sich zwei Wohneinheiten einen Benutzer, haben sie immer dieselbe Sprache.

## Installation

1. Lege in Home Assistant eine Sicherung an.
2. Installiere die Dateien nach der [Anleitung im README](../README.md#installation).
3. Starte Home Assistant neu.
4. Füge unter Einstellungen > Geräte & Dienste die Integration **Buchungsanzeige** hinzu.
5. Lege über **Interface hinzufügen** je Wohneinheit einen Eintrag an.

Sobald du ein Interface mit Benutzern speicherst, stellt die Integration deren Sprache um. Wähle deshalb nie deinen eigenen Benutzer. Zum Ausprobieren kannst du die Benutzer leer lassen, dann entstehen nur die Sensoren.

## Verhalten

| Zeitpunkt | Sprache | Eigentümermodus |
|---|---|---|
| keine Buchung | Standardsprache | aus |
| Vorlauf vor der Anreise (einstellbar) | Sprache der nächsten Buchung, sobald der vorige Gast abgereist ist | aus |
| Anreise bis Abreise | Sprache der Buchung | an, wenn der Schlüssel gesetzt ist |
| Buchung geändert oder storniert | wird nachgezogen | wird nachgezogen |

- Erkannt werden Codes wie `de`, `DE` oder `de-AT` und gängige Namen wie `Deutsch` oder `English`.
- Nennt die Buchung keine Sprache, gilt die Standardsprache. Kennt Home Assistant die Sprache nicht, gilt die Ersatzsprache.
- Stellt ein Gast die Sprache am Display selbst um, bleibt seine Wahl bis zur nächsten Buchung oder Änderung der Sprache.
- Zahlen-, Zeit- und Datumsformat des Benutzers bleiben unverändert.
- Überlappen sich eine Eigentümer- und eine Gastbuchung, gilt der Gästemodus.
- Ist der Buchungsstand unbekannt, ändert sich nichts. Die Sensoren sind dann nicht verfügbar.

## Sensoren

Je Interface entstehen zwei Entitäten. Beim Namen `Display EG` heißen sie:

| Entität | Wert |
|---|---|
| `sensor.display_eg_sprache` | Sprachcode wie `de` oder `en` |
| `binary_sensor.display_eg_eigentumermodus` | `on` oder `off` |

## Dashboard anpassen

Home Assistant übersetzt nur seine eigenen Texte. Deine Überschriften und Kartennamen bleiben, wie du sie geschrieben hast. [examples/dashboard.yaml](../examples/dashboard.yaml) zeigt beides:

- eigene Texte in mehreren Sprachen über eine Markdown-Karte
- Abschnitte, die nur im Eigentümermodus oder nur für Gäste sichtbar sind

Die Sichtbarkeit lässt sich auch ohne YAML einstellen: Abschnitt oder Karte bearbeiten, Reiter **Sichtbarkeit**, Bedingung **Zustand der Entität**.

**Der Eigentümermodus ist kein Zugriffsschutz.** Er blendet nur aus. Was Gäste keinesfalls bedienen dürfen, gehört nicht auf ein Dashboard, das ihr Benutzer öffnen kann.

## Andere Displays

Zeigt ein Display etwas anderes als Home Assistant, reagiert eine normale Automation auf die beiden Sensoren:

```yaml
triggers:
  - trigger: state
    entity_id:
      - sensor.display_eg_sprache
      - binary_sensor.display_eg_eigentumermodus
    not_to: ["unavailable", "unknown"]
actions:
  # Hier die Aktion deines Displays, zum Beispiel eine andere Seite laden.
  - action: ...
```

## Technischer Hinweis

Home Assistant bietet keine offizielle Schnittstelle, um die Sprache eines anderen Benutzers zu setzen. Die Integration nutzt die interne Funktion, mit der auch die Oberfläche selbst speichert. Ändert ein Update diese Funktion, erscheint eine Meldung unter Reparaturen. Die Sensoren arbeiten dann weiter.
