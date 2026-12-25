"""Gemeinsame Basis der Entitäten."""

from __future__ import annotations

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .manager import Manager, subscribe


class BookingControlEntity(Entity):
    """Entität eines Untereintrags; jeder Untereintrag ist ein Gerät."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    # Gästedaten gehören nicht in die Verlaufsdatenbank.
    _unrecorded_attributes = frozenset({"bookings"})

    def __init__(self, manager: Manager, subentry: ConfigSubentry, key: str) -> None:
        self.manager = manager
        self.subentry_id = subentry.subentry_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{subentry.subentry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="Buchungssteuerung",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Beim Hochfahren nicht verfügbar, damit niemand falsch schaltet."""
        return self.manager.running

    async def async_added_to_hass(self) -> None:
        """Hört auf Aktualisierungen."""
        self.async_on_remove(subscribe(self.hass, self.async_write_ha_state))
