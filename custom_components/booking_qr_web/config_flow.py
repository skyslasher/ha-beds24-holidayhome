"""Einrichtung von Webspace, Adresse und Meldungen."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .check import async_check_folder, async_check_url
from .const import (
    CONF_CHECK_URL,
    CONF_ENCRYPTION,
    CONF_FOLDER,
    CONF_INFO_CODE,
    CONF_NOTIFY,
    CONF_RETRIES,
    CONF_RETRY_MINUTES,
    CONF_URL_PREFIX,
    DEFAULT_INFO_CODE,
    DEFAULT_PORT,
    DEFAULT_RETRIES,
    DEFAULT_RETRY_MINUTES,
    DOMAIN,
    ENCRYPT_VERIFY,
    ENCRYPTIONS,
)
from .ftp import Webspace, WebspaceError

CONNECTION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Required(CONF_PORT, default=DEFAULT_PORT): NumberSelector(
            NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(CONF_ENCRYPTION, default=ENCRYPT_VERIFY): SelectSelector(
            SelectSelectorConfig(
                options=ENCRYPTIONS,
                mode=SelectSelectorMode.LIST,
                translation_key="encryption",
            )
        ),
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(autocomplete="off")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="new-password"
            )
        ),
        vol.Optional(CONF_FOLDER, default=""): TextSelector(),
    }
)


def _count(minimum: int, maximum: int, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


# Adressen dürfen nicht direkt in den Übersetzungen stehen.
EXAMPLE = {"example": "https://www.example.com/qr/"}

SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL_PREFIX): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
        vol.Required(CONF_CHECK_URL, default=True): BooleanSelector(),
        vol.Required(CONF_INFO_CODE, default=DEFAULT_INFO_CODE): TextSelector(),
        vol.Required(CONF_RETRIES, default=DEFAULT_RETRIES): _count(0, 100),
        vol.Required(CONF_RETRY_MINUTES, default=DEFAULT_RETRY_MINUTES): _count(
            1, 1440, "min"
        ),
        vol.Optional(CONF_NOTIFY, default=[]): EntitySelector(
            EntitySelectorConfig(domain="notify", multiple=True)
        ),
    }
)


async def _settings(
    hass: HomeAssistant, connection: Mapping[str, Any], user_input: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Bereinigt die Angaben und prüft die Adresse."""
    prefix = user_input[CONF_URL_PREFIX].strip()
    if not prefix.endswith(("/", "=")):
        prefix += "/"
    options = {
        CONF_URL_PREFIX: prefix,
        CONF_INFO_CODE: user_input[CONF_INFO_CODE].strip(),
        CONF_RETRIES: int(user_input[CONF_RETRIES]),
        CONF_RETRY_MINUTES: int(user_input[CONF_RETRY_MINUTES]),
        CONF_NOTIFY: user_input.get(CONF_NOTIFY, []),
    }
    errors: dict[str, str] = {}
    # In Vorlagen steht der Code zwischen Doppelpunkt und Klammer.
    if not re.fullmatch(r"[\w-]+", options[CONF_INFO_CODE]):
        errors[CONF_INFO_CODE] = "invalid_code"
    try:
        url = URL(prefix)
        valid = url.scheme in ("http", "https") and bool(url.host)
    except ValueError:
        valid = False
    if not valid or re.search(r"\s", prefix):
        errors[CONF_URL_PREFIX] = "invalid_url"
    if not errors and user_input[CONF_CHECK_URL]:
        try:
            await async_check_url(
                hass, Webspace(hass, connection), connection[CONF_FOLDER], prefix
            )
        except WebspaceError as err:
            errors["base"] = err.key
    return options, errors


class BookingQrWebConfigFlow(ConfigFlow, domain=DOMAIN):
    """Verbindet einen Webspace."""

    _connection: dict[str, Any]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Adresse, Info-Code und Meldungen."""
        return BookingQrWebOptionsFlow()

    async def _check_connection(
        self, user_input: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, str]]:
        data = {
            **user_input,
            CONF_HOST: user_input[CONF_HOST].strip(),
            CONF_PORT: int(user_input[CONF_PORT]),
            CONF_USERNAME: user_input[CONF_USERNAME].strip(),
            CONF_FOLDER: user_input.get(CONF_FOLDER, "").strip(),
        }
        try:
            await async_check_folder(Webspace(self.hass, data), data[CONF_FOLDER])
        except WebspaceError as err:
            return data, {"base": err.key}
        return data, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zugang zum Webspace."""
        # Zwei Einträge würden sich im selben Info-Code überschreiben.
        self._async_abort_entries_match()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._connection, errors = await self._check_connection(user_input)
            if not errors:
                return await self.async_step_settings()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adresse, Info-Code und Meldungen."""
        errors: dict[str, str] = {}
        if user_input is not None:
            options, errors = await _settings(self.hass, self._connection, user_input)
            if not errors:
                return self.async_create_entry(
                    title=f"QR-Codes {self._connection[CONF_HOST]}",
                    data=self._connection,
                    options=options,
                )
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                SETTINGS_SCHEMA, user_input
            ),
            errors=errors,
            description_placeholders=EXAMPLE,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zugang ändern."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        suggested: Mapping[str, Any]
        if user_input is not None:
            data, errors = await self._check_connection(user_input)
            if not errors:
                old, new = Webspace(self.hass, entry.data), Webspace(self.hass, data)
                if old.server != new.server and entry.state is ConfigEntryState.LOADED:
                    # Nur jetzt sind die alten Zugangsdaten noch da.
                    await entry.runtime_data.async_clear_webspace()
                return self.async_update_and_abort(entry, data=data)
            suggested = user_input
        else:
            suggested = {k: v for k, v in entry.data.items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, suggested
            ),
            errors=errors,
        )


class BookingQrWebOptionsFlow(OptionsFlow):
    """Einstellungen eines eingerichteten Webspace."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zeigt dieselben Angaben wie bei der Einrichtung."""
        errors: dict[str, str] = {}
        if user_input is not None:
            options, errors = await _settings(
                self.hass, self.config_entry.data, user_input
            )
            if not errors:
                return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                SETTINGS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
            description_placeholders=EXAMPLE,
        )
