"""Gemeinsame Basis der Entitäten."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .plant import Plant


class PlantEntity(Entity):
    """Entität einer Anlage; jede Anlage ist ein Gerät."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, plant: Plant, key: str) -> None:
        self.plant = plant
        self._attr_translation_key = key
        self._attr_unique_id = f"{plant.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, plant.id)},
            name=plant.name,
            manufacturer="Buchungssteuerung",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Hört auf Neubewertungen."""
        self.async_on_remove(self.plant.async_listen(self.async_write_ha_state))
