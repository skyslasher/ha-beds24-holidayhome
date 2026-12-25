"""Sprache je Interface."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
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
            [LanguageSensor(entry.runtime_data, entry.subentries[key], "language")],
            config_subentry_id=key,
        )


class LanguageSensor(BookingDisplayEntity, SensorEntity):
    """Sprachcode wie `de`, für eigene Texte im Dashboard."""

    @property
    def native_value(self) -> str | None:
        """Aktuelle Sprache."""
        return self.state_now.language if self.state_now else None
