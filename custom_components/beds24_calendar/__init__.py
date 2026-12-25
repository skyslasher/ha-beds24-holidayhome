"""Beds24 Kalender: Buchungen aus Beds24 als Home-Assistant-Kalender."""

from __future__ import annotations

from aiohttp.web import Request, Response
import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.const import CONF_WEBHOOK_ID, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .check import async_check
from .client import Beds24Client, Beds24Error
from .const import CONF_LONG_LIFE_TOKEN, CONF_REFRESH_TOKEN, DOMAIN
from .coordinator import Beds24ConfigEntry, Beds24Coordinator

PLATFORMS = [Platform.BUTTON, Platform.CALENDAR, Platform.SENSOR]


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CHECK_SCHEMA = vol.All(
    vol.Schema({vol.Optional("booking_id"): cv.string, vol.Optional("date"): cv.date}),
    cv.has_at_least_one_key("booking_id", "date"),
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Meldet die Aktion zur Fehlersuche an."""

    async def check_bookings(call: ServiceCall) -> ServiceResponse:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("Kein Beds24-Konto ist geladen")
        results = {}
        for entry in entries:
            try:
                results[entry.title] = await async_check(
                    entry, call.data.get("booking_id"), call.data.get("date")
                )
            except Beds24Error as err:
                raise HomeAssistantError(f"Abfrage fehlgeschlagen: {err}") from err
        return results

    hass.services.async_register(
        DOMAIN,
        "check_bookings",
        check_bookings,
        schema=CHECK_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: Beds24ConfigEntry) -> bool:
    """Richtet ein Beds24-Konto ein."""
    client = Beds24Client(
        async_get_clientsession(hass),
        refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
        long_life_token=entry.data.get(CONF_LONG_LIFE_TOKEN),
    )
    coordinator = Beds24Coordinator(hass, entry, client)
    await coordinator.async_load_cache()
    await coordinator.async_refresh()
    # Mit gespeichertem Stand läuft der Kalender auch ohne Beds24 weiter.
    if coordinator.data is None:
        raise ConfigEntryNotReady("Beds24 ist nicht erreichbar")
    entry.runtime_data = coordinator

    async def handle_webhook(
        hass: HomeAssistant, webhook_id: str, request: Request
    ) -> Response | None:
        # Der Inhalt ist nicht signiert. Er dient nur als Anstoß zum Abruf.
        await coordinator.async_request_refresh()
        return None

    webhook_id = entry.data[CONF_WEBHOOK_ID]
    webhook.async_register(hass, DOMAIN, "Beds24", webhook_id, handle_webhook)
    entry.async_on_unload(lambda: webhook.async_unregister(hass, webhook_id))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: Beds24ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: Beds24ConfigEntry) -> bool:
    """Entlädt ein Beds24-Konto."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: Beds24ConfigEntry) -> None:
    """Entfernt auch den gespeicherten Buchungsstand mit Gästedaten."""
    client = Beds24Client(async_get_clientsession(hass))
    await Beds24Coordinator(hass, entry, client).async_remove_cache()
