"""Einrichtung von Wohneinheiten und Zeitfenstern."""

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
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from custom_components.beds24_calendar.api import async_get_fields

from .const import (
    CONF_CALENDARS,
    CONF_END_OFFSET,
    CONF_END_REF,
    CONF_FILTER_KEY,
    CONF_FILTER_VALUES,
    CONF_LEAD_ENTITY,
    CONF_START_OFFSET,
    CONF_START_REF,
    CONF_UNITS,
    CONF_USE_BLOCKED,
    DOMAIN,
    MAX_OFFSET,
    REF_ARRIVAL,
    REF_DEPARTURE,
    SUBENTRY_UNIT,
    SUBENTRY_WINDOW,
)


def _suggestions(options: list[str], *, multiple: bool = False) -> SelectSelector:
    """Auswahlliste, die auch eigene Eingaben annimmt."""
    return SelectSelector(
        SelectSelectorConfig(
            options=options,
            multiple=multiple,
            custom_value=True,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


class BookingControlConfigFlow(ConfigFlow, domain=DOMAIN):
    """Legt die Buchungssteuerung an."""

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Wohneinheiten und Zeitfenster."""
        return {SUBENTRY_UNIT: UnitFlow, SUBENTRY_WINDOW: WindowFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Nur bestätigen."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Buchungssteuerung", data={})


class _SubentryFlow(ConfigSubentryFlow):
    """Gleicher Ablauf für Anlegen und Ändern."""

    defaults: Mapping[str, Any] = {}

    def _schema(self) -> vol.Schema:
        raise NotImplementedError

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        raise NotImplementedError

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Neu anlegen."""
        return self._form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ändern."""
        return self._form("reconfigure", user_input)

    @callback
    def _form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (errors := self._validate(user_input)):
                return self._submit(dict(user_input))
            suggested: Mapping[str, Any] = user_input
        elif self.source == SOURCE_RECONFIGURE:
            subentry = self._get_reconfigure_subentry()
            suggested = {CONF_NAME: subentry.title, **subentry.data}
        else:
            suggested = self.defaults
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(self._schema(), suggested),
            errors=errors,
        )

    @callback
    def _submit(self, data: dict[str, Any]) -> SubentryFlowResult:
        """Speichert geprüfte Eingaben."""
        title = data.pop(CONF_NAME)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=title,
                data=data,
            )
        return self.async_create_entry(title=title, data=data)


class UnitFlow(_SubentryFlow):
    """Wohneinheit mit einem oder mehreren Kalendern."""

    def _schema(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_CALENDARS): EntitySelector(
                    EntitySelectorConfig(
                        integration="beds24_calendar", domain="calendar", multiple=True
                    )
                ),
                vol.Required(CONF_USE_BLOCKED, default=False): BooleanSelector(),
            }
        )

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        return {} if user_input[CONF_CALENDARS] else {CONF_CALENDARS: "required"}


class WindowFlow(_SubentryFlow):
    """Zeitfenster für eine oder mehrere Wohneinheiten."""

    defaults = {
        CONF_START_REF: REF_ARRIVAL,
        CONF_START_OFFSET: 0,
        CONF_END_REF: REF_DEPARTURE,
        CONF_END_OFFSET: 0,
    }
    _window_data: dict[str, Any]

    def _fields(self) -> dict[str, set[str]]:
        """Schlüssel und Werte aus den Kalendern aller Wohneinheiten."""
        fields: dict[str, set[str]] = {}
        for subentry in self._get_entry().subentries.values():
            for calendar in subentry.data.get(CONF_CALENDARS, []):
                for key, values in async_get_fields(self.hass, calendar).items():
                    fields.setdefault(key, set()).update(values)
        return fields

    @callback
    def _submit(self, data: dict[str, Any]) -> SubentryFlowResult:
        key = (data.pop(CONF_FILTER_KEY, None) or "").strip()
        if not key:
            return super()._submit(data)
        # Welche Werte zählen, fragt erst der zweite Schritt.
        self._window_data = {**data, CONF_FILTER_KEY: key}
        return self._filter_form()

    async def async_step_filter(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Werte zum gewählten Schlüssel."""
        if user_input is None:
            return self._filter_form()
        return super()._submit({**self._window_data, **user_input})

    @callback
    def _filter_form(self) -> SubentryFlowResult:
        key = self._window_data[CONF_FILTER_KEY]
        suggested: list[str] = []
        if self.source == SOURCE_RECONFIGURE:
            saved = self._get_reconfigure_subentry().data
            if saved.get(CONF_FILTER_KEY) == key:
                suggested = saved.get(CONF_FILTER_VALUES, [])
        options = sorted(self._fields().get(key, set()) | set(suggested))
        schema = vol.Schema(
            {
                vol.Optional(CONF_FILTER_VALUES, default=[]): _suggestions(
                    options, multiple=True
                )
            }
        )
        return self.async_show_form(
            step_id="filter",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_FILTER_VALUES: suggested}
            ),
            description_placeholders={"key": key},
        )

    def _schema(self) -> vol.Schema:
        units = [
            SelectOptionDict(value=subentry.subentry_id, label=subentry.title)
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == SUBENTRY_UNIT
        ]
        reference = SelectSelector(
            SelectSelectorConfig(
                options=[REF_ARRIVAL, REF_DEPARTURE], translation_key="reference"
            )
        )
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
                        options=units, multiple=True, mode=SelectSelectorMode.LIST
                    )
                ),
                vol.Required(CONF_START_REF): reference,
                vol.Required(CONF_START_OFFSET): offset,
                vol.Optional(CONF_LEAD_ENTITY): EntitySelector(
                    EntitySelectorConfig(domain=["sensor", "number", "input_number"])
                ),
                vol.Required(CONF_END_REF): reference,
                vol.Required(CONF_END_OFFSET): offset,
                vol.Optional(CONF_FILTER_KEY): _suggestions(sorted(self._fields())),
            }
        )

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        if not user_input[CONF_UNITS]:
            return {CONF_UNITS: "required"}
        same_reference = user_input[CONF_START_REF] == user_input[CONF_END_REF]
        if (
            same_reference
            and not user_input.get(CONF_LEAD_ENTITY)
            and user_input[CONF_START_OFFSET] >= user_input[CONF_END_OFFSET]
        ):
            return {CONF_END_OFFSET: "end_before_start"}
        return {}
