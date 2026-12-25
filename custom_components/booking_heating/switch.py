"""Schalter für die Automatik je Anlage."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import PlantEntity
from .plant import HeatingEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je Anlage einen Schalter an."""
    for plant in entry.runtime_data.values():
        async_add_entities(
            [AutomaticSwitch(plant, "automatic")], config_subentry_id=plant.id
        )


class AutomaticSwitch(PlantEntity, SwitchEntity):
    """Erst wenn der Schalter an ist, werden Geräte gestellt."""

    @property
    def is_on(self) -> bool:
        """Ist die Automatik an?"""
        return self.plant.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Übernimmt die Geräte."""
        await self.plant.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Lässt die Geräte in Ruhe."""
        await self.plant.async_set_enabled(False)
