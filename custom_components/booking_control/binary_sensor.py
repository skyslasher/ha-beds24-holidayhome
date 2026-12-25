"""Belegung je Wohneinheit und Zustand je Zeitfenster."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import SUBENTRY_UNIT, SUBENTRY_WINDOW
from .engine import STAY_WINDOW
from .entity import BookingControlEntity
from .manager import BookingControlEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingControlEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt die Sensoren an."""
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_UNIT:
            entity: BinarySensorEntity = OccupiedSensor(
                entry.runtime_data, subentry, "occupied"
            )
        elif subentry.subentry_type == SUBENTRY_WINDOW:
            entity = WindowSensor(entry.runtime_data, subentry, "window")
        else:
            continue
        async_add_entities([entity], config_subentry_id=subentry.subentry_id)


class OccupiedSensor(BookingControlEntity, BinarySensorEntity):
    """An, solange eine Buchung in der Wohneinheit läuft."""

    @property
    def is_on(self) -> bool:
        """Belegt oder frei."""
        return bool(self.manager.engine.active(STAY_WINDOW, self.subentry_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Laufende Buchungen ohne geheime Werte."""
        stays = self.manager.engine.active(STAY_WINDOW, self.subentry_id)
        return {"bookings": [self.manager.stay_data(stay) for stay in stays]}


class WindowSensor(BookingControlEntity, BinarySensorEntity):
    """An, solange das Fenster für mindestens eine Buchung läuft.

    Damit ist auch eine gemeinsam genutzte Anlage richtig gesteuert: Sie bleibt
    an, bis die letzte zugeordnete Wohneinheit sie nicht mehr braucht.
    """

    @property
    def is_on(self) -> bool:
        """Läuft das Fenster?"""
        return bool(self.manager.engine.active(self.subentry_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Auslösende Buchungen und die nächsten Schaltzeiten."""
        engine = self.manager.engine
        upcoming = engine.upcoming(self.subentry_id, dt_util.utcnow())
        until = engine.active_until(self.subentry_id)
        return {
            "bookings": [
                self.manager.stay_data(stay) for stay in engine.active(self.subentry_id)
            ],
            "next_start": dt_util.as_local(upcoming).isoformat() if upcoming else None,
            "active_until": dt_util.as_local(until).isoformat() if until else None,
        }
