"""Meldet anhaltende Fehler."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import QrWebEntity
from .publisher import BookingQrWebEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingQrWebEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt den Störungssensor an."""
    async_add_entities([ProblemSensor(entry.runtime_data, "problem")])


class ProblemSensor(QrWebEntity, BinarySensorEntity):
    """An, sobald ein Fehler alle Wiederholungen überstanden hat."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        """Unbekannt bis zum ersten Abgleich."""
        return bool(self.publisher.problems()) if self.publisher.ready else None
