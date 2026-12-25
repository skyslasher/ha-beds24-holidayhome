"""Gemeinsame Basis der Entitäten."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BookingWifiCoordinator, Wifi


class BookingWifiEntity(CoordinatorEntity[BookingWifiCoordinator]):
    """Entität eines WLANs; jedes WLAN ist ein Gerät."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: BookingWifiCoordinator, subentry_id: str, key: str
    ) -> None:
        super().__init__(coordinator)
        self.subentry_id = subentry_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{subentry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry_id)},
            name=self.wifi.ssid,
            manufacturer="Buchungssteuerung",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def wifi(self) -> Wifi:
        """Das WLAN dieser Entität."""
        return self.coordinator.wifis[self.subentry_id]

    @property
    def available(self) -> bool:
        """Der letzte bekannte Stand gilt auch, wenn UniFi nicht antwortet."""
        return True
