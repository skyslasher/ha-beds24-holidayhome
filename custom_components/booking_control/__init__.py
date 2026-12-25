"""Buchungssteuerung: Ereignisse und Zeitfenster aus Buchungen."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .manager import DATA_MANAGER, BookingControlEntry, Manager

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

GET_BOOKINGS_SCHEMA = vol.Schema(
    {
        vol.Optional("unit"): cv.string,
        vol.Optional("booking_id"): cv.string,
        vol.Optional("include_past", default=False): cv.boolean,
        vol.Optional("include_secrets", default=False): cv.boolean,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Meldet die Aktion get_bookings an."""

    async def get_bookings(call: ServiceCall) -> ServiceResponse:
        include_secrets = call.data["include_secrets"]
        if include_secrets and call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin:
                raise Unauthorized(context=call.context)
        if (manager := hass.data.get(DATA_MANAGER)) is None:
            raise ServiceValidationError("Die Buchungssteuerung ist nicht geladen")
        unit = call.data.get("unit")
        booking_id = call.data.get("booking_id")
        now = dt_util.utcnow()
        stays = [
            stay
            for stay in manager.engine.stays.values()
            if unit in (None, stay.unit_id, manager.unit_names.get(stay.unit_id))
            and booking_id in (None, stay.booking_id)
            and (call.data["include_past"] or stay.end > now)
        ]
        return {
            "bookings": [
                manager.stay_data(stay, include_secrets=include_secrets)
                for stay in sorted(stays, key=lambda s: (s.start, s.key))
            ]
        }

    hass.services.async_register(
        DOMAIN,
        "get_bookings",
        get_bookings,
        schema=GET_BOOKINGS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BookingControlEntry) -> bool:
    """Startet die Buchungssteuerung."""
    manager = Manager(hass, entry)
    entry.runtime_data = manager
    await manager.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.async_start_when_ready()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: BookingControlEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BookingControlEntry) -> bool:
    """Entlädt die Buchungssteuerung."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_shutdown()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: BookingControlEntry) -> None:
    """Entfernt den gespeicherten Zustand."""
    await Manager(hass, entry).async_remove_store()
