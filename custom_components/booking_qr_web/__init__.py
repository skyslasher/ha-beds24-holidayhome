"""QR-Codes der Türzugänge auf einem Webspace für Mailings aus Beds24."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .publisher import BookingQrWebEntry, Publisher

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: BookingQrWebEntry) -> bool:
    """Startet den Abgleich."""
    publisher = Publisher(hass, entry)
    entry.runtime_data = publisher
    await publisher.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    publisher.async_start_when_ready()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: BookingQrWebEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BookingQrWebEntry) -> bool:
    """Beendet den Abgleich. Die Bilder bleiben auf dem Webspace."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: BookingQrWebEntry) -> None:
    """Löscht die Bilder vom Webspace, solange die Zugangsdaten noch da sind."""
    publisher = Publisher(hass, entry)
    await publisher.async_load()
    await publisher.async_remove()
