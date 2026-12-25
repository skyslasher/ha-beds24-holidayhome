"""Einrichtung der Interfaces."""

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
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    LanguageSelector,
    LanguageSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    CONF_DEFAULT_LANGUAGE,
    CONF_FALLBACK_LANGUAGE,
    CONF_LANGUAGE_KEY,
    CONF_LEAD,
    CONF_OWNER_KEY,
    CONF_OWNER_VALUES,
    CONF_UNIT,
    CONF_USERS,
    DOMAIN,
    MAX_LEAD,
    SUBENTRY_INTERFACE,
)
from .controller import unit_names
from .logic import LANGUAGES, parse_language


class BookingDisplayConfigFlow(ConfigFlow, domain=DOMAIN):
    """Legt die Buchungsanzeige an."""

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Nur Interfaces."""
        return {SUBENTRY_INTERFACE: InterfaceFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Nur bestätigen."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Buchungsanzeige", data={})


class InterfaceFlow(ConfigSubentryFlow):
    """Displays einer Wohneinheit anlegen und ändern."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Neu anlegen."""
        return await self._form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ändern."""
        return await self._form("reconfigure", user_input)

    async def _form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        units = unit_names(self.hass)
        if not units:
            return self.async_abort(reason="no_units")

        reconfigure = self.source == SOURCE_RECONFIGURE
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (errors := self._validate(user_input)):
                data = dict(user_input)
                title = data.pop(CONF_NAME)
                if reconfigure:
                    return self.async_update_and_abort(
                        self._get_entry(),
                        self._get_reconfigure_subentry(),
                        title=title,
                        data=data,
                    )
                return self.async_create_entry(title=title, data=data)
            suggested: Mapping[str, Any] = user_input
        elif reconfigure:
            subentry = self._get_reconfigure_subentry()
            suggested = {CONF_NAME: subentry.title, **subentry.data}
        else:
            suggested = {
                CONF_LANGUAGE_KEY: "lang",
                CONF_DEFAULT_LANGUAGE: parse_language(self.hass.config.language)
                or "en",
                CONF_FALLBACK_LANGUAGE: "en",
                CONF_LEAD: 0,
            }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                await self._schema(units), suggested
            ),
            errors=errors,
        )

    async def _schema(self, units: dict[str, str]) -> vol.Schema:
        users = [
            SelectOptionDict(value=user.id, label=user.name or user.id)
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        ]
        language = LanguageSelector(
            LanguageSelectorConfig(languages=sorted(LANGUAGES), native_name=True)
        )
        return vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_UNIT): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=key, label=name)
                            for key, name in units.items()
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_USERS, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=users, multiple=True, mode=SelectSelectorMode.LIST
                    )
                ),
                vol.Optional(CONF_LANGUAGE_KEY): TextSelector(),
                vol.Required(CONF_DEFAULT_LANGUAGE): language,
                vol.Required(CONF_FALLBACK_LANGUAGE): language,
                vol.Required(CONF_LEAD): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=MAX_LEAD,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
                vol.Optional(CONF_OWNER_KEY): TextSelector(),
                vol.Optional(CONF_OWNER_VALUES, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=[],
                        multiple=True,
                        custom_value=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Ein Benutzer kann nur zu einem Interface gehören."""
        own_id = (
            self._get_reconfigure_subentry().subentry_id
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        taken = {
            user_id
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_id != own_id
            for user_id in subentry.data.get(CONF_USERS, [])
        }
        if taken & set(user_input[CONF_USERS]):
            return {CONF_USERS: "user_taken"}
        return {}
