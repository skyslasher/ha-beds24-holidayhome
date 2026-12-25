"""Liest den Bedarf aus der Buchungssteuerung (Modul 2, ab Version 0.1.1).

Eine Anlage gehört zu allen Zeitfenstern, die ihren Vorlauf-Sensor als Beginn
verwenden.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.core import HomeAssistant, callback

from custom_components.booking_control.api import (
    WindowState,
    async_get_stays,
    async_get_windows,
)

from .logic import Demand


@callback
def linked_windows(hass: HomeAssistant, lead_entity: str) -> list[WindowState] | None:
    """Zugehörige Zeitfenster. None: Stand unbekannt."""
    windows = async_get_windows(hass)
    if windows is None:
        return None
    return [window for window in windows if window.lead_entity == lead_entity]


@callback
def read_demand(hass: HomeAssistant, lead_entity: str, now: datetime) -> Demand | None:
    """Aktueller Bedarf. None: unbekannt, dann darf nichts geschaltet werden."""
    windows = linked_windows(hass, lead_entity)
    stays = async_get_stays(hass)
    if not windows or stays is None:
        return None
    active = [stay for window in windows for stay in window.active]
    units = {unit_id for window in windows for unit_id in window.unit_ids}
    return Demand(
        active=bool(active),
        # Auch Buchungen zählen, die der Filter des Zeitfensters auslässt.
        occupied=any(
            stay.unit_id in units and stay.start <= now < stay.end for stay in stays
        ),
        arrival=min((stay.start for stay in active if stay.start > now), default=None),
    )
