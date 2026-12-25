"""Gemeinsame Basis der Entitäten."""

from __future__ import annotations

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .controller import SIGNAL_UPDATED, Controller
from .logic import State


class BookingDisplayEntity(Entity):
    """Entität eines Interfaces; jedes Interface ist ein Gerät."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, controller: Controller, subentry: ConfigSubentry, key: str
    ) -> None:
        self.controller = controller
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
    def state_now(self) -> State | None:
        """Berechneter Zustand; None heißt unbekannt."""
        return self.controller.states.get(self.subentry_id)

    @property
    def available(self) -> bool:
        """Ohne Buchungsstand nicht verfügbar."""
        return self.state_now is not None

    async def async_added_to_hass(self) -> None:
        """Hört auf Aktualisierungen."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_UPDATED, self.async_write_ha_state
            )
        )
