"""Taste für einen sofortigen Wechsel."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BookingWifiEntry
from .entity import BookingWifiEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingWifiEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je WLAN eine Taste an."""
    for key in entry.runtime_data.wifis:
        async_add_entities(
            [RotateButton(entry.runtime_data, key, "rotate")], config_subentry_id=key
        )


class RotateButton(BookingWifiEntity, ButtonEntity):
    """Setzt sofort ein neues Passwort. Verbundene Geräte werden getrennt."""

    async def async_press(self) -> None:
        """Wechselt das Passwort."""
        await self.coordinator.async_rotate_now(self.subentry_id)
