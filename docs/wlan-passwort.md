# WLAN-Passwort je Buchung

Modul 3.5 der Buchungssteuerung. Es setzt nach jeder Abreise ein neues Passwort für das WLAN der Wohneinheit, zum Beispiel `schwalbe-erdbeere-brokkoli`, und stellt den passenden QR-Code als Bild in Home Assistant bereit.

Getestet mit Home Assistant 2026.2.3 und 2026.10.4 gegen ein nachgebautes UniFi. Ein Test mit einer echten Konsole steht noch aus.

## Voraussetzungen

- Modul 1 und 2 (`beds24_calendar`, `booking_control`) sind eingerichtet, mit mindestens einer Wohneinheit.
- UniFi Network ab Version 10 auf einer UniFi-Konsole. In Version 10.0 und 10.1 ist die nötige Schnittstelle dokumentiert, ältere wurden nicht geprüft.
- Das Gäste-WLAN nutzt WPA2 oder WPA3 Personal mit genau einem Passwort.
- **Im Gäste-WLAN hängt kein Gerät, das dauerhaft verbunden sein muss.** Displays, Heizungsregler und Lautsprecher verlieren sonst bei jedem Wechsel die Verbindung. Sie gehören in ein eigenes WLAN.

## Installation

1. Installiere die Dateien nach der [Anleitung im README](../README.md#installation) und starte Home Assistant neu.
2. Erstelle in UniFi Network unter Einstellungen > Integrationen einen API-Schlüssel.
3. Füge unter Einstellungen > Geräte & Dienste die Integration **Buchungs-WLAN** hinzu und gib Adresse und Schlüssel ein.
4. Wähle dort **WLAN hinzufügen** und ordne dem WLAN seine Wohneinheiten zu.

Zum Ausprobieren eignet sich ein eigenes Test-WLAN: hinzufügen, Taste **Neues Passwort** drücken, QR-Code scannen. Prüfe danach in UniFi, ob die übrigen Einstellungen des WLANs unverändert sind.

Beim Einrichten bleibt das bisherige Passwort bestehen. Es wechselt nach der nächsten Abreise oder über die Taste.

## Was je WLAN entsteht

| Entität | Zweck |
|---|---|
| Bild "QR-Code" | nur der Code |
| Bild "QR-Code mit Passwort" | Code mit WLAN-Name und Passwort darunter |
| Taste "Neues Passwort" | wechselt sofort und trennt verbundene Geräte |
| Sensor "Letzter Passwortwechsel" | Zeitpunkt |

## QR-Code auf Displays

Zeigt das Display ein Dashboard von Home Assistant, genügt eine Bildkarte:

```yaml
type: picture-entity
entity: image.gast_eg_qr_code_mit_passwort
show_name: false
show_state: false
```

Braucht das Display eine Datei, speichert diese Automation sie nach jedem Wechsel:

```yaml
triggers:
  - trigger: state
    entity_id: image.gast_eg_qr_code
    not_to: [unavailable, unknown]
actions:
  - action: image.snapshot
    target:
      entity_id: image.gast_eg_qr_code
    data:
      filename: /media/wlan_eg.png
```

Der Medienordner ist ab Werk freigegeben, andere Ordner brauchen einen Eintrag unter `allowlist_external_dirs`. Dateien unter `/config/www` kann jeder ohne Anmeldung abrufen, der Home Assistant erreicht.

## Wann das Passwort wechselt

- 30 Minuten nach der Abreise. Die Wartezeit ist einstellbar. Reist vorher der nächste Gast an, wechselt es bei dessen Anreise.
- Teilen sich mehrere Wohneinheiten ein WLAN, wechselt es erst, wenn niemand mehr da ist, der das aktuelle Passwort kennt. Sind sie durchgehend belegt, wechselt es nie von selbst. Dann hilft nur ein WLAN je Wohneinheit.
- Eine Stornierung vor der Anreise löst keinen Wechsel aus.

## Verhalten bei Störungen

- Antwortet UniFi nicht, folgt alle 5 Minuten ein neuer Versuch. Nach drei Fehlschlägen erscheint eine Meldung unter Reparaturen. Der QR-Code zeigt weiter das gültige alte Passwort.
- Klappt der Wechsel erst mehr als eine Stunde nach der nächsten Anreise, unterbleibt er, damit der Gast nicht getrennt wird. Auch das wird gemeldet.
- Ist der Buchungsstand unbekannt, ändert das Modul nichts.
- Ändert jemand das Passwort direkt in UniFi, zieht der QR-Code innerhalb von 5 Minuten nach.

## Sicherheit

- Drei Wörter aus einer Liste von 720 ergeben rund 370 Millionen Möglichkeiten. Gegen Raten am Gerät reicht das. Wer den Verbindungsaufbau eines WPA2-WLANs aufzeichnet, kann es mit einer schnellen Grafikkarte aber in kurzer Zeit durchprobieren. Reines WPA3 verhindert das, schließt jedoch ältere Geräte aus. Halte das Gäste-WLAN in jedem Fall vom Hausnetz getrennt.
- Das Passwort steht nicht in Zuständen, Ereignissen oder im Protokoll von Home Assistant. Es liegt mit dem API-Schlüssel unverschlüsselt in `.storage` und damit auch in Sicherungen.
- Die Schnittstelle von UniFi kennt nur das Ersetzen eines ganzen WLANs. Das Modul liest es deshalb unmittelbar vorher, ändert nur das Passwort und schreibt eine Warnung ins Protokoll, falls sich danach etwas anderes unterscheidet.

## Schrift

Die beigelegte Schrift DejaVu Sans steht unter einer freien Lizenz, siehe `custom_components/booking_wifi/DejaVuSans-LICENSE.txt`.
