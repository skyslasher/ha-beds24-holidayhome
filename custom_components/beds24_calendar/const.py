"""Konstanten für Beds24 Kalender."""

from typing import Final

DOMAIN: Final = "beds24_calendar"
BASE_URL: Final = "https://api.beds24.com/v2"

CONF_AUTH_TYPE: Final = "auth_type"
CONF_CREDENTIAL: Final = "credential"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_LONG_LIFE_TOKEN: Final = "long_life_token"
AUTH_INVITE: Final = "invite_code"
AUTH_LONG_LIFE: Final = "long_life_token"

CONF_SCAN_MINUTES: Final = "scan_minutes"
DEFAULT_SCAN_MINUTES: Final = 5

SUBENTRY_CALENDAR: Final = "calendar"
CONF_ROOMS: Final = "rooms"
CONF_STATUSES: Final = "statuses"
CONF_INCLUDE_BLOCKED: Final = "include_blocked"
CONF_CHECK_IN: Final = "check_in"
CONF_CHECK_OUT: Final = "check_out"
# Info-Code oder Feld, aus dem eine abweichende Uhrzeit kommt.
CONF_CHECK_IN_SOURCE: Final = "check_in_source"
CONF_CHECK_OUT_SOURCE: Final = "check_out_source"
CONF_TITLE_TEMPLATE: Final = "title_template"
CONF_FIELDS: Final = "fields"
CONF_SECRET_KEYS: Final = "secret_keys"

STATUSES: Final = ["confirmed", "new", "request", "inquiry"]
# Beds24 nennt Blindbuchungen (gesperrte Zeiträume) "black".
STATUS_BLOCKED: Final = "black"
DEFAULT_STATUSES: Final = ["confirmed", "new"]
DEFAULT_TITLE: Final = "{firstName} {lastName}"
DEFAULT_CHECK_IN: Final = "16:00"
DEFAULT_CHECK_OUT: Final = "10:00"

# So viele Tage nach der Abreise bleiben Buchungen im Kalender sichtbar.
CONF_DAYS_BACK: Final = "days_back"
DEFAULT_DAYS_BACK: Final = 90
MAX_DAYS_BACK: Final = 1095
# So viele Tage bekommen andere Module sie, unabhängig von der Anzeige. Die
# Buchungssteuerung braucht sie für Zeitfenster, die nach der Abreise enden.
API_DAYS_BACK: Final = 30

# Felder aus GET /bookings, die in der Oberfläche angeboten werden.
BOOKING_FIELDS: Final = [
    "id", "masterId", "propertyId", "roomId", "unitId", "status", "subStatus",
    "arrival", "departure", "arrivalTime", "numAdult", "numChild", "lang",
    "title", "firstName", "lastName", "email", "phone", "mobile", "company",
    "address", "city", "state", "postcode", "country", "country2", "voucher",
    "comments", "notes", "message", "groupNote", "flagText", "flagColor",
    "custom1", "custom2", "custom3", "custom4", "custom5", "custom6", "custom7",
    "custom8", "custom9", "custom10", "channel", "apiSource", "referer",
    "reference", "apiReference", "rateDescription", "price", "deposit", "tax",
    "commission", "bookingTime", "modifiedTime",
]  # fmt: skip

# Zahlungsdaten werden weder gespeichert noch angeboten.
DROPPED_FIELDS: Final = {"stripeToken", "pcibookingToken", "invoiceItems"}
