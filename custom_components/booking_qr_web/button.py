"""Knopf, der alles neu hochlädt."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import QrWebEntity
from .publisher import BookingQrWebEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingQrWebEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt den Knopf an."""
    async_add_entities([RenewButton(entry.runtime_data, "renew")])


class RenewButton(QrWebEntity, ButtonEntity):
    """Hilft, wenn Dateien oder Info-Codes von Hand gelöscht wurden."""

    _attr_icon = "mdi:cloud-upload"

    async def async_press(self) -> None:
        """Wiederholt auch wartende Fehler sofort."""
        if failures := await self.publisher.async_renew():
            raise HomeAssistantError(failures)
