"""Zeigt, wann zuletzt mit Beds24 abgeglichen wurde."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import Beds24ConfigEntry, Beds24Coordinator, account_device


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Beds24ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt den Sensor für das Konto an."""
    async_add_entities([LastSyncSensor(entry.runtime_data)])


class LastSyncSensor(CoordinatorEntity[Beds24Coordinator], SensorEntity):
    """Zeitpunkt des letzten erfolgreichen Abrufs."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_sync"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Beds24Coordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_last_sync"
        self._attr_device_info = account_device(entry)

    @property
    def available(self) -> bool:
        """Gerade bei einem Ausfall ist der letzte Zeitpunkt wichtig."""
        return True

    @property
    def native_value(self) -> datetime | None:
        """Zeitpunkt des letzten erfolgreichen Abrufs."""
        return self.coordinator.last_sync

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Erfolg des letzten Abrufs und verbleibendes Abfragelimit."""
        return {
            "last_update_ok": self.coordinator.last_update_success,
            "credits_remaining": self.coordinator.client.credits_remaining,
        }
