"""Konstanten des Türzugangs."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "booking_access"
DEFAULT_PORT: Final = 12445

SUBENTRY_ASSIGNMENT: Final = "assignment"

CONF_DRY_RUN: Final = "dry_run"
CONF_UNITS: Final = "units"
CONF_RESOURCES: Final = "resources"
CONF_PIN_KEY: Final = "pin_key"
CONF_START_OFFSET: Final = "start_offset"
CONF_END_OFFSET: Final = "end_offset"

DEFAULT_PIN_KEY: Final = "pin"
MAX_OFFSET: Final = 24 * 60

# Schlüssel des Beds24-Feldes masterId, falls es im Kalender gewählt ist.
GROUP_KEY: Final = "master_id"

# Dispatcher-Signal ohne Argumente: Irgendein Eintrag hat abgeglichen.
SIGNAL_SYNCED: Final = f"{DOMAIN}_synced"

SYNC_INTERVAL: Final = timedelta(minutes=5)
# Fehlt die PIN, wird das erst kurz vor der Anreise zur Meldung.
PIN_WARNING: Final = timedelta(hours=48)
# Eine abgelehnte PIN nicht alle paar Minuten neu versuchen.
PIN_RETRY: Final = timedelta(hours=1)

# Ohne passendes Recht oder bei alter Version nicht ständig neu versuchen.
QR_RETRY: Final = timedelta(hours=1)

# So viele kommende Zugänge stehen als eigene Zeile auf der Geräteseite.
SHOWN_ACCESSES: Final = 6

# Steht in den Bemerkungen jedes Gastnutzers. Nur solche fasst das Modul an.
MARKER: Final = "home-assistant-buchung:"
