"""Zeitpunkt des letzten Wechsels je WLAN."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BookingWifiEntry
from .entity import BookingWifiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingWifiEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je WLAN einen Zeitsensor an."""
    for key in entry.runtime_data.wifis:
        async_add_entities(
            [LastRotation(entry.runtime_data, key, "last_rotation")],
            config_subentry_id=key,
        )


class LastRotation(BookingWifiEntity, SensorEntity):
    """Wann dieses Modul das Passwort zuletzt gewechselt hat."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        """Leer, solange das Modul noch nichts geändert hat."""
        return self.wifi.rotated_at
