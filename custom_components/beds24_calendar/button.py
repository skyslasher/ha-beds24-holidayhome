"""Knopf für den sofortigen Abgleich mit Beds24."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import Beds24ConfigEntry, Beds24Coordinator, account_device


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Beds24ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt den Knopf für das Konto an."""
    async_add_entities([SyncButton(entry.runtime_data)])


class SyncButton(ButtonEntity):
    """Startet den Abgleich, auch wenn Beds24 zuletzt nicht erreichbar war."""

    _attr_has_entity_name = True
    _attr_translation_key = "sync_now"
    _attr_icon = "mdi:cloud-sync"

    def __init__(self, coordinator: Beds24Coordinator) -> None:
        self._coordinator = coordinator
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_sync_now"
        self._attr_device_info = account_device(entry)

    async def async_press(self) -> None:
        """Gleicht ab und meldet einen Fehlschlag in der Oberfläche."""
        if not await self._coordinator.async_sync_now():
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sync_failed",
                translation_placeholders={
                    "error": str(self._coordinator.last_exception)
                },
            )
