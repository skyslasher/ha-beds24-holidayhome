"""Konstanten für Heizung und Warmwasser."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "booking_heating"

SUBENTRY_HEATING: Final = "heating"
SUBENTRY_WATER: Final = "water"

CONF_ACTUATORS: Final = "actuators"
CONF_SENSORS: Final = "sensors"
CONF_COMFORT: Final = "comfort"
CONF_ECO: Final = "eco"
CONF_ROOM_TARGET: Final = "room_target"
CONF_RATE: Final = "rate"
CONF_BUFFER: Final = "buffer"
CONF_LEGIONELLA: Final = "legionella"
CONF_LEGIONELLA_SETPOINT: Final = "legionella_setpoint"
CONF_LEGIONELLA_MIN: Final = "legionella_min"
CONF_LEGIONELLA_HOLD: Final = "legionella_hold"
CONF_LEGIONELLA_SWITCH: Final = "legionella_switch"

# Längster Vorlauf. Schützt vor Dauerheizen bei einem defekten Fühler.
MAX_LEAD: Final = timedelta(hours=72)
# So lange gilt der letzte Messwert, wenn der Fühler ausfällt.
MAX_TEMPERATURE_AGE: Final = timedelta(hours=6)

TICK: Final = timedelta(minutes=1)
# Mindestabstand zwischen zwei Versuchen an demselben Gerät.
RETRY_AFTER: Final = timedelta(seconds=50)
MAX_ATTEMPTS: Final = 5
CALL_TIMEOUT: Final = 30
