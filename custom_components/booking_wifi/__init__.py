"""Buchungs-WLAN: neues WLAN-Passwort nach jeder Abreise, mit QR-Code."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import BookingWifiCoordinator, BookingWifiEntry

PLATFORMS = [Platform.BUTTON, Platform.IMAGE, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: BookingWifiEntry) -> bool:
    """Startet das Modul."""
    coordinator = BookingWifiCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await coordinator.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start_when_ready()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: BookingWifiEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BookingWifiEntry) -> bool:
    """Beendet das Modul."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BookingWifiEntry) -> None:
    """Entfernt den gespeicherten Zustand. Das WLAN bleibt, wie es ist."""
    await BookingWifiCoordinator(hass, entry).async_remove_store()
