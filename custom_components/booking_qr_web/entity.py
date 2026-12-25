"""Gemeinsame Basis der Entitäten."""

from __future__ import annotations

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .publisher import Publisher


class QrWebEntity(Entity):
    """Entität des Webspace."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, publisher: Publisher, key: str) -> None:
        self.publisher = publisher
        self._attr_translation_key = key
        self._attr_unique_id = f"{publisher.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, publisher.entry.entry_id)},
            name=publisher.entry.title,
            manufacturer="Buchungssteuerung",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Hört auf Abgleiche."""
        self.async_on_remove(self.publisher.async_subscribe(self.async_write_ha_state))
