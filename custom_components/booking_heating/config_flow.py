"""Einrichtung von Heizungen und Warmwasserbereitern."""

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
    TextSelector,
)

from .const import (
    CONF_ACTUATORS,
    CONF_BUFFER,
    CONF_COMFORT,
    CONF_ECO,
    CONF_LEGIONELLA,
    CONF_LEGIONELLA_HOLD,
    CONF_LEGIONELLA_MIN,
    CONF_LEGIONELLA_SETPOINT,
    CONF_LEGIONELLA_SWITCH,
    CONF_RATE,
    CONF_ROOM_TARGET,
    CONF_SENSORS,
    DOMAIN,
    SUBENTRY_HEATING,
    SUBENTRY_WATER,
)


def _number(low: float, high: float, step: float, unit: str) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low,
            max=high,
            step=step,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement=unit,
        )
    )


class HeatingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Legt die Integration an."""

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Heizungen und Warmwasserbereiter."""
        return {SUBENTRY_HEATING: HeatingFlow, SUBENTRY_WATER: WaterFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Nur bestätigen."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Heizung und Warmwasser", data={})


class _PlantFlow(ConfigSubentryFlow):
    """Gleicher Ablauf für Anlegen und Ändern."""

    defaults: Mapping[str, Any]
    actuator_domains: list[str]
    limits: tuple[float, float]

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
        suggested: Mapping[str, Any]
        if user_input is not None:
            if not (errors := self._validate(user_input)):
                data = dict(user_input)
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
            suggested = {CONF_NAME: subentry.title, **subentry.data}
        else:
            suggested = self.defaults
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(self._fields()), suggested
            ),
            errors=errors,
        )

    def _fields(self) -> dict[Any, Any]:
        temperature = _number(*self.limits, 0.5, "°C")
        return {
            vol.Required(CONF_NAME): TextSelector(),
            vol.Required(CONF_ACTUATORS): EntitySelector(
                EntitySelectorConfig(domain=self.actuator_domains, multiple=True)
            ),
            vol.Optional(CONF_SENSORS, default=[]): EntitySelector(
                EntitySelectorConfig(
                    domain="sensor", device_class="temperature", multiple=True
                )
            ),
            vol.Required(CONF_COMFORT): temperature,
            vol.Required(CONF_ECO): temperature,
            vol.Required(CONF_RATE): _number(0.1, 60, 0.1, "K/h"),
            vol.Required(CONF_BUFFER): _number(0, 1440, 5, "min"),
        }

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        if not user_input[CONF_ACTUATORS]:
            return {CONF_ACTUATORS: "required"}
        own = (
            self._get_reconfigure_subentry().subentry_id
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        taken = {
            entity_id
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_id != own
            for entity_id in subentry.data[CONF_ACTUATORS]
        }
        if taken & set(user_input[CONF_ACTUATORS]):
            return {CONF_ACTUATORS: "already_used"}
        if user_input[CONF_ECO] >= user_input[CONF_COMFORT]:
            return {CONF_ECO: "eco_not_lower"}
        return {}


class HeatingFlow(_PlantFlow):
    """Heizkreis oder Thermostate."""

    actuator_domains = ["climate", "number", "input_number"]
    limits = (5, 80)
    defaults = {CONF_COMFORT: 21, CONF_ECO: 16, CONF_RATE: 1, CONF_BUFFER: 60}

    def _fields(self) -> dict[Any, Any]:
        return super()._fields() | {
            vol.Optional(CONF_ROOM_TARGET): _number(5, 30, 0.5, "°C")
        }

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        if errors := super()._validate(user_input):
            return errors
        # Die Vorlauftemperatur des Kreises sagt nichts über den Raum.
        if CONF_ROOM_TARGET in user_input and not user_input[CONF_SENSORS]:
            return {CONF_SENSORS: "room_sensor_needed"}
        return {}


class WaterFlow(_PlantFlow):
    """Warmwasserbereiter."""

    actuator_domains = ["water_heater", "climate", "number", "input_number"]
    limits = (5, 65)
    defaults = {
        CONF_COMFORT: 55,
        CONF_ECO: 20,
        CONF_RATE: 10,
        CONF_BUFFER: 120,
        CONF_LEGIONELLA: True,
        CONF_LEGIONELLA_SETPOINT: 65,
        CONF_LEGIONELLA_MIN: 60,
        CONF_LEGIONELLA_HOLD: 60,
    }

    def _fields(self) -> dict[Any, Any]:
        return super()._fields() | {
            vol.Required(CONF_LEGIONELLA): BooleanSelector(),
            vol.Required(CONF_LEGIONELLA_SETPOINT): _number(55, 80, 0.5, "°C"),
            vol.Required(CONF_LEGIONELLA_MIN): _number(55, 75, 0.5, "°C"),
            vol.Required(CONF_LEGIONELLA_HOLD): _number(1, 1440, 1, "min"),
            vol.Optional(CONF_LEGIONELLA_SWITCH): EntitySelector(
                EntitySelectorConfig(domain=["switch", "input_boolean"])
            ),
        }

    def _validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        if errors := super()._validate(user_input):
            return errors
        if user_input[CONF_LEGIONELLA]:
            if user_input[CONF_LEGIONELLA_MIN] > user_input[CONF_LEGIONELLA_SETPOINT]:
                return {CONF_LEGIONELLA_MIN: "min_above_setpoint"}
            if user_input[CONF_COMFORT] > user_input[CONF_LEGIONELLA_MIN]:
                return {CONF_LEGIONELLA_MIN: "min_below_comfort"}
        return {}
