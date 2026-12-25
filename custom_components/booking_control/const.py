"""Konstanten der Buchungssteuerung."""

from typing import Final

DOMAIN: Final = "booking_control"

# Ereignis auf dem Home-Assistant-Bus; das Feld `type` nennt die Art.
EVENT_BOOKING: Final = "booking_control_event"

SUBENTRY_UNIT: Final = "unit"
SUBENTRY_WINDOW: Final = "window"

CONF_CALENDARS: Final = "calendars"
CONF_USE_BLOCKED: Final = "use_blocked"

CONF_UNITS: Final = "units"
CONF_START_REF: Final = "start_ref"
CONF_START_OFFSET: Final = "start_offset"
CONF_LEAD_ENTITY: Final = "lead_entity"
CONF_END_REF: Final = "end_ref"
CONF_END_OFFSET: Final = "end_offset"
CONF_FILTER_KEY: Final = "filter_key"
CONF_FILTER_VALUES: Final = "filter_values"

REF_ARRIVAL: Final = "arrival"
REF_DEPARTURE: Final = "departure"

# Größter Versatz in Minuten (28 Tage). Der Kalender behält Buchungen 30 Tage.
MAX_OFFSET: Final = 28 * 24 * 60
