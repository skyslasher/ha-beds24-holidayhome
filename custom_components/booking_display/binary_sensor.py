"""Eigentümermodus je Interface."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .controller import BookingDisplayEntry
from .entity import BookingDisplayEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingDisplayEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je Interface einen Sensor an."""
    for key in entry.runtime_data.interfaces:
        async_add_entities(
            [OwnerModeSensor(entry.runtime_data, entry.subentries[key], "owner_mode")],
            config_subentry_id=key,
        )


class OwnerModeSensor(BookingDisplayEntity, BinarySensorEntity):
    """An, solange eine Eigentümerbuchung läuft."""

    @property
    def is_on(self) -> bool | None:
        """Eigentümermodus aktiv?"""
        return self.state_now.owner_mode if self.state_now else None
