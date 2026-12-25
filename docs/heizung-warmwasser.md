# Heizung und Warmwasser zu den Buchungen

Dieses Modul fährt Heizung und Warmwasser rechtzeitig vor der Anreise hoch und senkt sie nach der Abreise ab. Es setzt auf `beds24_calendar` und `booking_control` auf.

Getestet mit Home Assistant 2026.2.3 und 2026.10.4 und nachgebauten Geräten. Ein Test an einer echten Anlage steht aus.

## Vor dem Einsatz klären

**Das Absenken des Warmwassers auf 20 °C ist hygienisch heikel.** Bitte sprich es mit deinem Heizungsbauer ab.

- Der DVGW lehnt es ab, die Warmwassertemperatur abzusenken. In Großanlagen muss das Wasser am Ausgang des Speichers mindestens 60 °C haben, in Kleinanlagen gelten 50 °C als untere Grenze ([DVGW](https://www.dvgw.de/medien/dvgw/leistungen/publikationen/energiesparen-warmwasser-dvgw-langfassung.pdf)).
- Als Großanlage gilt eine Anlage mit mehr als 400 Litern Speicher oder mehr als 3 Litern in einer Leitung bis zum Hahn. Ein- und Zweifamilienhäuser zählen nicht dazu. Gibt es dort Duschen und wird vermietet, muss auf Legionellen untersucht werden ([Stadt Bielefeld](https://www.bielefeld.de/sites/default/files/datei/2021/Legionellen-Anzeige-und-UntersuchungspflichtenTVO_0321.pdf), Stand 2021).
- Der Legionellenlauf erhitzt nur den Speicher. Für eine thermische Desinfektion müssen an jeder Zapfstelle mindestens 3 Minuten lang 70 °C ankommen ([Haustechnikdialog](https://www.haustechnikdialog.de/SHKwissen/79/Thermische-Desinfektion)). Der DVGW sieht für die Legionellenschaltung keinen Nachweis, dass sie Legionellen verringert. Das Wasser in den Leitungen wird nur durch Spülen erneuert.
- Nach dem Lauf kühlt der Speicher nur langsam ab. Ohne Mischventil besteht Verbrühungsgefahr. Fällt Home Assistant während des Laufs aus, bleibt der hohe Sollwert bis zum Neustart stehen.

Wenn das Wasser auch bei Leerstand warm bleiben soll, trage als Temperatur bei Leerstand zum Beispiel 50 °C ein.

## Installation

1. Installiere zuerst Modul 1 und 2 (Buchungssteuerung ab Version 0.1.1) und lege die Wohneinheiten an.
2. Lege in Home Assistant eine Sicherung an.
3. Installiere die Dateien nach der [Anleitung im README](../README.md#installation) und starte Home Assistant neu.
4. Füge unter Einstellungen > Geräte & Dienste die Integration **Buchungssteuerung Heizung und Warmwasser** hinzu.
5. Lege dort jede Heizung und jeden Warmwasserbereiter an.
6. Öffne die Integration **Buchungssteuerung** und lege je Anlage ein Zeitfenster an:
   - Wohneinheiten: alle, die diese Anlage versorgt
   - Vorlauf aus Entität: der Sensor **Vorlauf** der Anlage
   - Ende: Abreise, bei Bedarf mit Versatz
7. Beobachte die Sensoren einige Tage. **Bis hierhin wird nichts geschaltet.**
8. Schalte je Anlage die **Automatik** ein. Sie stellt sofort die Temperatur ein, die zum aktuellen Buchungsstand passt.

Schalte vorher andere Zeitprogramme für dieselben Geräte ab, auch das eigene Legionellenprogramm des Speichers.

## So wird gerechnet

| Anlage | Vorlauf |
|---|---|
| Heizung | (Temperatur bei Belegung − kälteste Messung) ÷ Aufheizrate + Reserve |
| Warmwasser | (Mindesttemperatur im Lauf − Messung) ÷ Aufheizrate + Haltezeit + Reserve |

Beispiel Heizung: 16 °C im Raum, 21 °C gewünscht, 1 K/h, 60 Minuten Reserve ergeben 6 Stunden Vorlauf. Der längste Vorlauf ist 72 Stunden.

Die Aufheizrate ist zunächst geschätzt. Nach dem ersten Aufheizen um mindestens 2 Grad zeigt **Gemessene Aufheizrate** den echten Wert. Trage ihn unter "Heizung ändern" ein. Rechne für den Winter eher vorsichtig.

Fällt der Fühler aus, gilt sein letzter Wert 6 Stunden weiter. Danach rechnet das Modul mit der Temperatur bei Leerstand.

## Gemeinsame Anlagen

Lege eine gemeinsame Anlage nur einmal an und wähle im Zeitfenster alle Wohneinheiten. Sie bleibt warm, bis keine mehr sie braucht. Bei mehreren Fühlern zählt der kälteste, auch wenn seine Wohnung gerade leer ist. Dann beginnt das Heizen eher zu früh als zu spät.

Stellt das Gerät die Vorlauftemperatur eines Heizkreises, trage diese als Temperaturen ein und zusätzlich **Raumtemperatur bei Anreise**.

## Legionellenlauf

- Er läuft einmal vor jeder Anreise, aber nur, solange keine versorgte Wohneinheit belegt ist.
- Er gilt als erledigt, wenn die Mindesttemperatur die ganze Haltezeit ohne Unterbrechung gemessen wurde.
- Ist er bis zur Anreise nicht fertig, geht die Anlage auf normale Temperatur zurück. Home Assistant meldet das unter Reparaturen.
- Reicht die Zeit von vornherein nicht, etwa bei einer kurzfristigen Buchung, entfällt er ohne Meldung. **Letzter Legionellenlauf** zeigt, wann der letzte vollständige Lauf war.
- Ist ein gemeinsamer Speicher über Wochen durchgehend belegt, läuft in dieser Zeit keiner.

## Verhalten im Betrieb

- Sollwerte werden nur beim Wechsel der Betriebsart gestellt. Stellt ein Gast die Heizung um, bleibt das bis zur Abreise so.
- Ein ausgeschaltetes Thermostat wird zur Anreise eingeschaltet, auch im Sommer.
- Ist ein Gerät nicht erreichbar, versucht es das Modul jede Minute erneut und meldet es nach 5 Versuchen unter Reparaturen.
- Ist der Buchungsstand unbekannt, bleibt alles, wie es ist. Nur ein laufender Legionellenlauf endet trotzdem.
- Schaltest du die Automatik während eines Laufs aus, stellt das Modul vorher auf normale Temperatur zurück. Bevor du das Modul löschst, schalte die Automatik aus.

## Vorgaben zum Anpassen

| Einstellung | Heizung | Warmwasser |
|---|---|---|
| Belegung / Leerstand | 21 / 16 °C | 55 / 20 °C |
| Aufheizrate | 1 K/h | 10 K/h |
| Reserve | 60 min | 120 min |
| Legionellenlauf | | Sollwert 65 °C, mindestens 60 °C für 60 min |

55 und 20 °C für das Warmwasser waren vorgegeben, alle anderen Werte sind Annahmen.
