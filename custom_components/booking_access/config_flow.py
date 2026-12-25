"""Einrichtung der Verbindung und der Türzuordnung."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_TOKEN,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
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
from homeassistant.util import slugify

from custom_components.beds24_calendar.api import async_get_fields

from .client import AccessAuthError, AccessError, AccessRejected
from .const import (
    CONF_DRY_RUN,
    CONF_END_OFFSET,
    CONF_PIN_KEY,
    CONF_RESOURCES,
    CONF_START_OFFSET,
    CONF_UNITS,
    DEFAULT_PIN_KEY,
    DEFAULT_PORT,
    DOMAIN,
    MAX_OFFSET,
    SUBENTRY_ASSIGNMENT,
)
from .manager import create_client, units

_LOGGER = logging.getLogger(__name__)

TOKEN = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
CONNECTION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Required(CONF_PORT, default=DEFAULT_PORT): NumberSelector(
            NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(CONF_TOKEN): TOKEN,
        vol.Required(CONF_VERIFY_SSL, default=False): BooleanSelector(),
    }
)


class BookingAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Verbindet UniFi Access."""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Testbetrieb an oder aus."""
        return BookingAccessOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Zuordnung von Wohneinheiten zu Türen."""
        return {SUBENTRY_ASSIGNMENT: AssignmentFlow}

    async def _check(self, data: dict[str, Any]) -> dict[str, str]:
        client = create_client(self.hass, data)
        try:
            await client.resources()
            await client.visitors()
        except AccessAuthError:
            return {"base": "invalid_auth"}
        except (AccessError, AccessRejected) as err:
            _LOGGER.debug("Verbindung gescheitert: %s", err)
            return {"base": "cannot_connect"}
        return {}

    async def _connection_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        reconfigure = self.source == SOURCE_RECONFIGURE
        suggested: Mapping[str, Any] | None = user_input
        if user_input is not None:
            data = {
                **user_input,
                CONF_HOST: user_input[CONF_HOST].strip(),
                CONF_PORT: int(user_input[CONF_PORT]),
                CONF_TOKEN: user_input[CONF_TOKEN].strip(),
            }
            if (
                not reconfigure
                or data[CONF_HOST] != (self._get_reconfigure_entry().data[CONF_HOST])
            ):
                self._async_abort_entries_match({CONF_HOST: data[CONF_HOST]})
            if not (errors := await self._check(data)):
                if reconfigure:
                    return self.async_update_and_abort(
                        self._get_reconfigure_entry(), data=data
                    )
                return self.async_create_entry(
                    title=f"Türzugang {data[CONF_HOST]}",
                    data=data,
                    options={CONF_DRY_RUN: True},
                )
        elif reconfigure:
            suggested = {
                key: value
                for key, value in self._get_reconfigure_entry().data.items()
                if key != CONF_TOKEN
            }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, suggested
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adresse und Token."""
        return await self._connection_step("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adresse oder Token ändern."""
        return await self._connection_step("reconfigure", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Token ist abgelaufen oder ihm fehlt ein Recht."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neues Token."""
        errors: dict[str, str] = {}
        assert self.source == SOURCE_REAUTH
        if user_input is not None:
            entry = self._get_reauth_entry()
            data = {**entry.data, CONF_TOKEN: user_input[CONF_TOKEN].strip()}
            if not (errors := await self._check(data)):
                return self.async_update_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TOKEN}),
            errors=errors,
        )


class BookingAccessOptionsFlow(OptionsFlow):
    """Testbetrieb."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Schaltet zwischen Anzeigen und Ausführen um."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DRY_RUN,
                        default=self.config_entry.options.get(CONF_DRY_RUN, True),
                    ): BooleanSelector()
                }
            ),
        )


class AssignmentFlow(ConfigSubentryFlow):
    """Ordnet Wohneinheiten Türen zu."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Neue Zuordnung."""
        return await self._form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Bestehende Zuordnung."""
        return await self._form("reconfigure", user_input)

    def _keys(self, names: dict[str, tuple[str, list[str]]]) -> list[str]:
        """Schlüssel der Kalender als Vorschläge für die PIN."""
        return sorted(
            {
                key
                for _, calendars in names.values()
                for calendar in calendars
                for key in async_get_fields(self.hass, calendar)
            }
        )

    async def _form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        names = units(self.hass)
        if not names:
            return self.async_abort(reason="no_units")
        try:
            doors = await create_client(
                self.hass, dict(self._get_entry().data)
            ).resources()
        except (AccessError, AccessRejected):
            return self.async_abort(reason="cannot_connect")

        errors: dict[str, str] = {}
        suggested: Mapping[str, Any]
        if user_input is not None:
            if not (errors := _validate(user_input)):
                data = {
                    **user_input,
                    CONF_PIN_KEY: slugify(user_input[CONF_PIN_KEY]),
                    CONF_START_OFFSET: int(user_input[CONF_START_OFFSET]),
                    CONF_END_OFFSET: int(user_input[CONF_END_OFFSET]),
                }
                title = data.pop(CONF_NAME)
                if self.source == SOURCE_RECONFIGURE:
                    return self.async_update_and_abort(
                        self._get_entry(),
                        self._get_reconfigure_subentry(),
                        title=title,
                        data=data,
                    )
                return self.async_create_entry(title=title, data=data)
            suggested = user_input
        elif self.source == SOURCE_RECONFIGURE:
            subentry = self._get_reconfigure_subentry()
            suggested = {
                CONF_NAME: subentry.title,
                **subentry.data,
                # Entfernte Wohneinheiten und Türen fallen beim Speichern weg.
                CONF_UNITS: [u for u in subentry.data[CONF_UNITS] if u in names],
                CONF_RESOURCES: [
                    r for r in subentry.data[CONF_RESOURCES] if r in doors
                ],
            }
        else:
            suggested = {
                CONF_PIN_KEY: DEFAULT_PIN_KEY,
                CONF_START_OFFSET: 0,
                CONF_END_OFFSET: 0,
            }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                _assignment_schema(names, doors, self._keys(names)), suggested
            ),
            errors=errors,
        )


def _validate(user_input: dict[str, Any]) -> dict[str, str]:
    errors = {
        key: "required" for key in (CONF_UNITS, CONF_RESOURCES) if not user_input[key]
    }
    if not user_input[CONF_PIN_KEY].strip():
        errors[CONF_PIN_KEY] = "required"
    return errors


def _assignment_schema(
    names: dict[str, tuple[str, list[str]]], doors: dict[str, str], keys: list[str]
) -> vol.Schema:
    offset = NumberSelector(
        NumberSelectorConfig(
            min=-MAX_OFFSET,
            max=MAX_OFFSET,
            step=1,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement="min",
        )
    )
    return vol.Schema(
        {
            vol.Required(CONF_NAME): TextSelector(),
            vol.Required(CONF_UNITS): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=unit_id, label=name)
                        for unit_id, (name, _) in names.items()
                    ],
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Required(CONF_RESOURCES): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=value, label=label)
                        for value, label in doors.items()
                    ],
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Required(CONF_PIN_KEY): SelectSelector(
                SelectSelectorConfig(
                    options=keys,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_START_OFFSET): offset,
            vol.Required(CONF_END_OFFSET): offset,
        }
    )
