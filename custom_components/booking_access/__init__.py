"""Türzugänge für Buchungen: Gastnutzer mit PIN in UniFi Access."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .manager import BookingAccessEntry, Manager

PLATFORMS = [Platform.BINARY_SENSOR, Platform.IMAGE, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CHECK_SCHEMA = vol.Schema(
    {vol.Optional("booking_id"): cv.string, vol.Optional("date"): cv.date}
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Meldet die Aktion zur Vorschau an."""

    async def check_accesses(call: ServiceCall) -> ServiceResponse:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("Der Türzugang ist nicht geladen")
        booking_id = call.data.get("booking_id", "").strip() or None
        return {
            entry.title: entry.runtime_data.async_check(
                booking_id, call.data.get("date")
            )
            for entry in entries
        }

    hass.services.async_register(
        DOMAIN,
        "check_accesses",
        check_accesses,
        schema=CHECK_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BookingAccessEntry) -> bool:
    """Startet den Abgleich."""
    manager = Manager(hass, entry)
    entry.runtime_data = manager
    await manager.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.async_start_when_ready()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: BookingAccessEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BookingAccessEntry) -> bool:
    """Beendet den Abgleich. Die Gastnutzer in UniFi Access bleiben."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BookingAccessEntry) -> None:
    """Entfernt Meldungen, die gespeicherte Liste und die QR-Codes."""
    manager = Manager(hass, entry)
    manager.async_clear_issues()
    await manager.async_remove_store()
