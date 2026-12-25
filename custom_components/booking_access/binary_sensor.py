"""Meldet, ob bei den Türzugängen etwas zu tun ist."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import BookingAccessEntity
from .manager import BookingAccessEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingAccessEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt den Störungssensor an."""
    async_add_entities([ProblemSensor(entry.runtime_data, "problem")])


class ProblemSensor(BookingAccessEntity, BinarySensorEntity):
    """An bei fehlender Verbindung oder einem Zugang mit Problem."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        """Unbekannt bis zum ersten Abgleich."""
        if self.manager.last_sync is None and self.manager.error is None:
            return None
        return self.manager.problem

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Grund, falls der letzte Abgleich gescheitert ist."""
        return {"error": self.manager.error}
