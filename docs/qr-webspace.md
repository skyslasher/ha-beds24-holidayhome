# QR-Codes auf Webspace für Mailings aus Beds24

Die Integration `booking_qr_web` lädt den QR-Code jedes Türzugangs per FTP auf deinen Webspace und schreibt die Adresse des Bildes als Info-Code in die Beds24-Buchung. Beds24 kann das Bild dann in Mailings einbinden. Nach Ablauf der Buchung wird es gelöscht.

Getestet mit Home Assistant 2026.10.4 und 2026.12.3 gegen echte FTP-Server (pyftpdlib und vsftpd, mit und ohne Verschlüsselung) sowie ein nachgebautes Beds24 und UniFi Access. Ein Test mit deinem Webspace und deinem Beds24-Konto steht aus.

## Voraussetzungen

- `beds24_calendar` ab 0.3.3 und `booking_access` ab 0.4.0. Beide sind in diesem Repository enthalten.
- Der Türzugang läuft im echten Betrieb und zeigt QR-Codes als vorhanden.
- Ein eigener Ordner auf dem Webspace, der über das Web erreichbar ist, möglichst mit https.

## Installation

1. Lege auf dem Webspace einen Ordner an, zum Beispiel `/htdocs/qr`, und darin eine leere Datei `index.html`. Sie verhindert, dass der Webserver die Dateinamen auflistet.
2. Installiere die Dateien nach der [Anleitung im README](../README.md#installation) und starte Home Assistant neu.
3. Erstelle in Beds24 unter Einstellungen > Marktplatz > API einen neuen Invite-Code: Leserechte `bookings`, `bookings-personal`, `properties` und Schreibrecht `bookings`. Trage ihn bei der Integration **Beds24 Kalender** im Menü des Kontos über **Neu konfigurieren** ein. Das Schreibrecht lässt sich beim vorhandenen Zugang nicht nachrüsten. Ein langlebiges Token (Long Life Token) kann bei Beds24 nur lesen und reicht hier nicht.
4. Füge die Integration **Buchungs-QR-Codes auf Webspace** hinzu. Sie prüft Anmeldung, Schreibrecht und Adresse mit einer Testdatei, die sie sofort wieder löscht.

Danach lädt das Modul sofort die QR-Codes aller laufenden und kommenden Buchungen hoch und schreibt die Info-Codes.

## In Beds24 einbinden

Mit dem vorgegebenen Info-Code `QRCODEURL` lautet die Zeile in einer HTML-Nachricht:

```html
<img src="[BOOKINGINFOCODETEXT:QRCODEURL]" alt="QR-Code" width="250">
```

`[BOOKINGINFOCODETEXT:...]` steht in den [Vorlagenvariablen von Beds24](https://wiki.beds24.com/index.php/Template_Variables). Manche Mailprogramme zeigen Bilder erst nach einem Klick, und Buchungsportale können Bilder aus Nachrichten entfernen. Setze deshalb zusätzlich einen Link: `<a href="[BOOKINGINFOCODETEXT:QRCODEURL]">QR-Code öffnen</a>`.

Sende die Nachricht mit etwas Abstand zur Buchung. Bis der Info-Code in Beds24 steht, vergehen ohne Webhook meist 5 bis 10 Minuten. Ist die Auto Action auf Buchungen mit dem Info-Code `QRCODEURL` beschränkt, geht keine Mail ohne Adresse hinaus.

## Einstellungen

Unter **Konfigurieren**:

| Einstellung | Vorgabe | Bedeutung |
|---|---|---|
| URL-Präfix | | Webadresse des Ordners. Nach einer Änderung bekommen alle Buchungen die neue Adresse. |
| Info-Code in Beds24 | `QRCODEURL` | Steht dort schon ein fremder Text, bleibt er stehen und du bekommst eine Störungsmeldung. |
| Wiederholungen bis zur Meldung | 3 | So oft wird nach dem ersten Fehler wiederholt, bevor eine Push-Meldung kommt. |
| Abstand der Versuche | 10 Minuten | Gilt auch nach der Meldung weiter. |
| Push-Meldung an | | Ein oder mehrere Geräte mit der Home-Assistant-App oder andere Benachrichtigungsdienste. |

FTP-Zugang und Ordner änderst du über **Neu konfigurieren**.

## Verhalten

| Ereignis | Folge |
|---|---|
| Neuer Zugang mit QR-Code | Bild hochladen, danach die Adresse in Beds24 eintragen |
| UniFi Access liefert ein neues Bild | Bild unter derselben Adresse ersetzen, verschickte Mails bleiben richtig |
| Zeitraum geändert | Bild bleibt, die Löschung verschiebt sich |
| Buchung vorbei, storniert oder ohne Türzugang | Bild löschen |
| Buchungsstand unbekannt, etwa bei einer Störung | nichts löschen, außer der gespeicherte Zeitraum ist vorbei |

Als Ende gilt das Ende des Türzugangs, also die Abreise samt eingestelltem Versatz. Der Info-Code bleibt nach dem Löschen in der Buchung stehen und zeigt dann auf ein fehlendes Bild.

### Fehler

Hochladen, Löschen und der Eintrag in Beds24 werden gleich behandelt. Nach den eingestellten Wiederholungen kommt eine Push-Meldung, die alle offenen Fehler zusammenfasst. Die Versuche laufen weiter. Danach kommt höchstens eine Meldung am Tag, solange etwas offen ist. Eine Ausnahme: Kommt zu einer Störung am Webspace eine an Beds24 hinzu oder umgekehrt, wird das sofort gemeldet. Neustarts lösen keine zusätzliche Meldung aus.

Störungen stehen außerdem unter Reparaturen, und jeder gescheiterte Versuch steht mit Grund im Protokoll. Das Attribut `bookings` am Sensor **Bereitgestellte QR-Codes** zeigt den Stand je Buchung.

Ob ein Info-Code wirklich in Beds24 steht, prüft das Modul mit einem erneuten Abruf. Fehlt er trotz Erfolgsmeldung, zählt das als Fehler. Wird er später in Beds24 gelöscht, trägt das Modul ihn wieder ein, solange die Buchung läuft oder bevorsteht.

Der Knopf **Alles neu hochladen** wiederholt alles sofort. Bleibt etwas offen, erscheint der Grund direkt in der Oberfläche.

## Sicherheit

Wer die Adresse kennt, kann im Zeitraum der Buchung die Türen öffnen.

- Der Dateiname besteht aus 256 Bit Zufall. Ein Hash der Buchungsnummer wäre erratbar.
- Die Adresse steht weder in Entitäten noch in Protokollen oder Push-Meldungen. Übernimmst du im Beds24-Kalender alle Info-Codes (`info:*`), trage den Info-Code dort als geheimen Schlüssel ein. Sonst erscheint ein Hinweis unter Reparaturen.
- Vorgabe ist FTPS. Einfaches FTP ist wählbar, überträgt aber Passwort und Bilder offen.

Beim Entfernen der Integration und beim Wechsel des Servers löscht das Modul seine Bilder vom Webspace. Gelingt das nicht, steht es im Protokoll oder unter Reparaturen.
