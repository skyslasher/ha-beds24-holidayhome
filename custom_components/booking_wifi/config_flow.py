"""Einrichtung der UniFi-Konsole und der WLANs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_API_KEY, CONF_HOST, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import UnifiClient, WifiAuthError, WifiError, is_supported
from .const import (
    CONF_DELAY,
    CONF_SITE_ID,
    CONF_UNITS,
    CONF_WIFI_ID,
    DEFAULT_DELAY,
    DOMAIN,
    SUBENTRY_WIFI,
)
from .coordinator import control_units

API_KEY = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
CONSOLE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Required(CONF_API_KEY): API_KEY,
        vol.Required(CONF_VERIFY_SSL, default=False): bool,
    }
)


def _select(options: dict[str, str], *, multiple: bool = False) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=k, label=v) for k, v in options.items()],
            multiple=multiple,
            mode=SelectSelectorMode.LIST,
        )
    )


def _clean_host(host: str) -> str:
    """Nimmt auch eine kopierte Adresse mit https:// und Pfad an."""
    return host.strip().removeprefix("https://").removeprefix("http://").split("/")[0]


class BookingWifiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Verbindet eine UniFi-Konsole."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._sites: dict[str, str] = {}

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Je WLAN ein Untereintrag."""
        return {SUBENTRY_WIFI: WifiFlow}

    async def _load_sites(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Liest die Standorte; liefert Fehler für das Formular."""
        client = UnifiClient(
            async_get_clientsession(self.hass, data[CONF_VERIFY_SSL]),
            data[CONF_HOST],
            data[CONF_API_KEY],
        )
        try:
            self._sites = {site["id"]: site["name"] for site in await client.sites()}
        except WifiAuthError:
            return {"base": "invalid_auth"}
        except (WifiError, KeyError):
            return {"base": "cannot_connect"}
        return {} if self._sites else {"base": "no_sites"}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adresse und API-Schlüssel."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_HOST] = _clean_host(user_input[CONF_HOST])
            if not (errors := await self._load_sites(user_input)):
                self._data = user_input
                if len(self._sites) > 1:
                    return await self.async_step_site()
                return await self._create(next(iter(self._sites)))
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                CONSOLE_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_site(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Auswahl, wenn die Konsole mehrere Standorte hat."""
        if user_input is not None:
            return await self._create(user_input[CONF_SITE_ID])
        return self.async_show_form(
            step_id="site",
            data_schema=vol.Schema({vol.Required(CONF_SITE_ID): _select(self._sites)}),
        )

    async def _create(self, site_id: str) -> ConfigFlowResult:
        await self.async_set_unique_id(site_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"UniFi {self._sites[site_id]}",
            data={**self._data, CONF_SITE_ID: site_id},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neue Adresse oder neuer Schlüssel, derselbe Standort."""
        return await self._change("reconfigure", CONSOLE_SCHEMA, user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """UniFi lehnt den Schlüssel ab."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neuer Schlüssel."""
        schema = vol.Schema({vol.Required(CONF_API_KEY): API_KEY})
        return await self._change("reauth_confirm", schema, user_input)

    async def _change(
        self, step_id: str, schema: vol.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        entry = (
            self._get_reconfigure_entry()
            if self.source == SOURCE_RECONFIGURE
            else self._get_reauth_entry()
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            if CONF_HOST in user_input:
                user_input[CONF_HOST] = _clean_host(user_input[CONF_HOST])
            data = {**entry.data, **user_input}
            if not (errors := await self._load_sites(data)):
                if entry.data[CONF_SITE_ID] in self._sites:
                    return self.async_update_reload_and_abort(entry, data=data)
                errors = {"base": "wrong_site"}
        # Den gespeicherten Schlüssel nicht ins Formular zurückgeben.
        shown = {k: v for k, v in entry.data.items() if k != CONF_API_KEY}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or shown
            ),
            errors=errors,
        )


class WifiFlow(ConfigSubentryFlow):
    """Ordnet ein WLAN Wohneinheiten zu."""

    def __init__(self) -> None:
        self._wifis: dict[str, str] = {}

    def _client(self) -> UnifiClient:
        data = self._get_entry().data
        return UnifiClient(
            async_get_clientsession(self.hass, data[CONF_VERIFY_SSL]),
            data[CONF_HOST],
            data[CONF_API_KEY],
            data[CONF_SITE_ID],
        )

    def _assignment(self) -> dict[Any, Any]:
        return {
            vol.Required(CONF_UNITS): _select(control_units(self.hass), multiple=True),
            vol.Required(CONF_DELAY, default=DEFAULT_DELAY): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=24 * 60,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """WLAN und Wohneinheiten wählen."""
        if not control_units(self.hass):
            return self.async_abort(reason="no_units")
        client = self._client()
        errors: dict[str, str] = {}
        if not self._wifis:
            used = {s.unique_id for s in self._get_entry().subentries.values()}
            try:
                self._wifis = {
                    wifi["id"]: wifi["name"]
                    for wifi in await client.wifis()
                    if wifi["id"] not in used
                }
            except (WifiError, KeyError):
                return self.async_abort(reason="cannot_connect")
            if not self._wifis:
                return self.async_abort(reason="no_wifis")
        if user_input is not None:
            wifi_id = user_input[CONF_WIFI_ID]
            if not user_input[CONF_UNITS]:
                errors[CONF_UNITS] = "required"
            else:
                try:
                    supported = is_supported(await client.wifi(wifi_id))
                except WifiError:
                    errors["base"] = "cannot_connect"
                else:
                    if supported:
                        return self.async_create_entry(
                            title=self._wifis[wifi_id],
                            data=user_input,
                            unique_id=wifi_id,
                        )
                    errors[CONF_WIFI_ID] = "unsupported"
        schema = vol.Schema(
            {vol.Required(CONF_WIFI_ID): _select(self._wifis), **self._assignment()}
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Zuordnung ändern."""
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_UNITS]:
                return self.async_update_and_abort(
                    self._get_entry(), subentry, data={**subentry.data, **user_input}
                )
            errors[CONF_UNITS] = "required"
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(self._assignment()), user_input or subentry.data
            ),
            errors=errors,
        )
