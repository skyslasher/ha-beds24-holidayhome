"""Öffentliche Schnittstelle für andere Integrationen.

Nur was hier steht, dürfen andere Module verwenden.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .models import Booking

if TYPE_CHECKING:
    from .calendar import Beds24Calendar

__all__ = [
    "SIGNAL_UPDATED",
    "Booking",
    "InfoCodeState",
    "async_get_bookings",
    "async_get_fields",
    "async_get_info_code",
    "async_refresh",
    "async_set_info_codes",
]

# Dispatcher-Signal ohne Argumente: Der Buchungsstand wurde neu geladen.
SIGNAL_UPDATED = f"{DOMAIN}_updated"


@dataclass(frozen=True, slots=True)
class InfoCodeState:
    """Inhalt eines Info-Codes in Beds24, leer ohne Eintrag."""

    text: str
    # Änderungen nach diesem Zeitpunkt können noch fehlen.
    read_at: datetime


DATA_CALENDARS: HassKey[dict[str, Beds24Calendar]] = HassKey(f"{DOMAIN}_calendars")


@callback
def async_get_bookings(hass: HomeAssistant, entity_id: str) -> list[Booking] | None:
    """Alle Buchungen eines Kalenders, auch mit geheimen Werten.

    None heißt: Stand unbekannt (Kalender nicht geladen). Das darf nie als
    "keine Buchungen" gelesen werden.
    """
    calendar = hass.data.get(DATA_CALENDARS, {}).get(entity_id)
    return calendar.bookings if calendar else None


@callback
def async_get_fields(hass: HomeAssistant, entity_id: str) -> dict[str, list[str]]:
    """Schlüssel eines Kalenders mit bisher vorgekommenen Werten.

    Gedacht für Vorschlagslisten. Werte geheimer Schlüssel fehlen.
    """
    calendar = hass.data.get(DATA_CALENDARS, {}).get(entity_id)
    return calendar.fields if calendar else {}


async def async_set_info_codes(
    hass: HomeAssistant,
    texts: dict[str, str],
    code: str,
    may_replace: Callable[[str], bool],
) -> dict[str, str]:
    """Schreibt einen Info-Code in Buchungen bei Beds24: {Buchung: Text}.

    Steht dort schon ein anderer Text, entscheidet `may_replace`, ob er ersetzt
    werden darf. Liefert {Buchung: Grund} für alles, was nicht gelang. Der
    Beds24-Zugang braucht Schreibrechte.
    """
    errors = dict.fromkeys(texts, "Kein geladenes Beds24-Konto kennt die Buchung")
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        coordinator = entry.runtime_data
        own = {number: texts[number] for number in errors if number in coordinator.data}
        if own:
            for number in own:
                del errors[number]
            errors |= await coordinator.async_set_info_codes(own, code, may_replace)
    return errors


@callback
def async_get_info_code(
    hass: HomeAssistant, booking_id: str, code: str
) -> InfoCodeState | None:
    """Der zuletzt abgerufene Info-Code; None heißt: Stand unbekannt."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        if state := entry.runtime_data.info_code(booking_id, code):
            return state
    return None


async def async_refresh(hass: HomeAssistant) -> None:
    """Ruft die Buchungen aller Konten sofort ab. Fehler meldet das Konto selbst."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        await entry.runtime_data.async_refresh()
