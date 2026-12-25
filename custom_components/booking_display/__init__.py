"""Buchungsanzeige: Sprache und Eigentümermodus der Displays."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .controller import BookingDisplayEntry, Controller

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: BookingDisplayEntry) -> bool:
    """Startet die Buchungsanzeige."""
    controller = Controller(hass, entry)
    entry.runtime_data = controller
    await controller.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    controller.async_start_when_ready()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: BookingDisplayEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BookingDisplayEntry) -> bool:
    """Entlädt die Buchungsanzeige."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BookingDisplayEntry) -> None:
    """Entfernt den gespeicherten Zustand. Die Profile bleiben, wie sie sind."""
    await Controller(hass, entry).async_remove_store()
