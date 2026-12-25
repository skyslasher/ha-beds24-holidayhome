"""Konstanten des Buchungs-WLANs."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "booking_wifi"

SUBENTRY_WIFI: Final = "wifi"

CONF_SITE_ID: Final = "site_id"
CONF_WIFI_ID: Final = "wifi_id"
CONF_UNITS: Final = "units"
CONF_DELAY: Final = "delay"

DEFAULT_DELAY: Final = 30

# Abstand der Abfragen und zugleich der Wiederholungen nach einem Fehler.
UPDATE_INTERVAL: Final = timedelta(minutes=5)

# So lange nach einer Anreise darf ein verspäteter Wechsel noch stattfinden.
# Danach ist der Gast vermutlich schon verbunden und würde getrennt.
GRACE: Final = timedelta(hours=1)

# Ab so vielen Fehlversuchen erscheint eine Reparaturmeldung.
FAILURES_BEFORE_ISSUE: Final = 3
