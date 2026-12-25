"""Einrichtung von Konto und Kalendern."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, CONF_WEBHOOK_ID
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError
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
    TimeSelector,
)

from .client import Beds24AuthError, Beds24Client, Beds24Error
from .const import (
    AUTH_INVITE,
    AUTH_LONG_LIFE,
    BOOKING_FIELDS,
    CONF_AUTH_TYPE,
    CONF_CHECK_IN,
    CONF_CHECK_IN_SOURCE,
    CONF_CHECK_OUT,
    CONF_CHECK_OUT_SOURCE,
    CONF_CREDENTIAL,
    CONF_DAYS_BACK,
    CONF_FIELDS,
    CONF_INCLUDE_BLOCKED,
    CONF_LONG_LIFE_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_ROOMS,
    CONF_SCAN_MINUTES,
    CONF_SECRET_KEYS,
    CONF_STATUSES,
    CONF_TITLE_TEMPLATE,
    DEFAULT_SCAN_MINUTES,
    DEFAULT_DAYS_BACK,
    DEFAULT_STATUSES,
    DEFAULT_TITLE,
    DOMAIN,
    MAX_DAYS_BACK,
    STATUS_BLOCKED,
    STATUSES,
    SUBENTRY_CALENDAR,
)
from .coordinator import Beds24ConfigEntry, Beds24Coordinator
from .models import INFO_ALL, INFO_PREFIX, info_values, parse_field

AUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_AUTH_TYPE, default=AUTH_INVITE): SelectSelector(
            SelectSelectorConfig(
                options=[AUTH_INVITE, AUTH_LONG_LIFE], translation_key="auth_type"
            )
        ),
        vol.Required(CONF_CREDENTIAL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class Beds24ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Verbindet ein Beds24-Konto."""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Abrufintervall und Webhook-Adresse."""
        return Beds24OptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Kalender sind Untereinträge des Kontos."""
        return {SUBENTRY_CALENDAR: CalendarFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fragt Invite-Code oder Token ab und prüft ihn."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = Beds24Client(async_get_clientsession(self.hass))
            credential = user_input[CONF_CREDENTIAL].strip()
            try:
                if user_input[CONF_AUTH_TYPE] == AUTH_INVITE:
                    data = {
                        CONF_REFRESH_TOKEN: await client.exchange_invite_code(
                            credential
                        )
                    }
                else:
                    data = {CONF_LONG_LIFE_TOKEN: credential}
                    client = Beds24Client(
                        async_get_clientsession(self.hass), long_life_token=credential
                    )
                details = await client.token_details()
            except Beds24AuthError:
                errors["base"] = "invalid_auth"
            except Beds24Error:
                errors["base"] = "cannot_connect"
            else:
                return await self._finish(data, details)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(AUTH_SCHEMA, user_input),
            errors=errors,
        )

    async def _finish(
        self, data: dict[str, Any], details: dict[str, Any]
    ) -> ConfigFlowResult:
        owner = details.get("ownerId")
        await self.async_set_unique_id(str(owner) if owner else None)
        if self.source == SOURCE_REAUTH:
            if owner:
                self._abort_if_unique_id_mismatch(reason="wrong_account")
            entry = self._get_reauth_entry()
            return self.async_update_and_abort(
                entry,
                data={CONF_WEBHOOK_ID: entry.data[CONF_WEBHOOK_ID], **data},
                reason="reauth_successful",
            )
        if self.source == SOURCE_RECONFIGURE:
            if owner:
                self._abort_if_unique_id_mismatch(reason="wrong_account")
            entry = self._get_reconfigure_entry()
            return self.async_update_and_abort(
                entry, data={CONF_WEBHOOK_ID: entry.data[CONF_WEBHOOK_ID], **data}
            )
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"Beds24 {owner}" if owner else "Beds24",
            data={CONF_WEBHOOK_ID: webhook.async_generate_id(), **data},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Zugang ist abgelaufen."""
        return await self.async_step_user()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neuer Zugang, zum Beispiel mit anderen Rechten."""
        return await self.async_step_user()


class Beds24OptionsFlow(OptionsFlow):
    """Einstellungen des Kontos."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Zeigt Intervall und Webhook-Adresse."""
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_SCAN_MINUTES: int(user_input[CONF_SCAN_MINUTES])}
            )
        webhook_id = self.config_entry.data[CONF_WEBHOOK_ID]
        try:
            url = webhook.async_generate_url(self.hass, webhook_id)
        except NoURLAvailableError:
            url = webhook.async_generate_path(webhook_id)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_MINUTES,
                        default=self.config_entry.options.get(
                            CONF_SCAN_MINUTES, DEFAULT_SCAN_MINUTES
                        ),
                    ): NumberSelector(NumberSelectorConfig(min=2, max=120, step=1))
                }
            ),
            description_placeholders={"webhook_url": url},
        )


class CalendarFlow(ConfigSubentryFlow):
    """Legt einen Kalender an oder ändert ihn."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Neuer Kalender."""
        return await self._async_step_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Bestehender Kalender."""
        return await self._async_step_form("reconfigure", user_input)

    async def _async_step_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        entry: Beds24ConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")

        errors: dict[str, str] = {}
        placeholders = {"field": ""}
        if user_input is not None:
            for text in user_input.get(CONF_FIELDS, []):
                try:
                    parse_field(text)
                except ValueError:
                    errors[CONF_FIELDS] = "invalid_field"
                    placeholders["field"] = text
                    break
            for key in (CONF_CHECK_IN_SOURCE, CONF_CHECK_OUT_SOURCE):
                if text := user_input.get(key):
                    try:
                        valid = parse_field(text).key is not None and "=" not in text
                    except ValueError:
                        valid = False
                    if not valid:
                        errors[key] = "invalid_field"
                        placeholders["field"] = text
            if not user_input[CONF_ROOMS]:
                errors[CONF_ROOMS] = "no_rooms"
            if not errors:
                data = dict(user_input)
                title = data.pop(CONF_NAME)
                if self.source == SOURCE_RECONFIGURE:
                    return self.async_update_and_abort(
                        entry, self._get_reconfigure_subentry(), title=title, data=data
                    )
                return self.async_create_entry(title=title, data=data)
            suggested: Mapping[str, Any] = user_input
        elif self.source == SOURCE_RECONFIGURE:
            subentry = self._get_reconfigure_subentry()
            statuses = subentry.data[CONF_STATUSES]
            suggested = {
                CONF_NAME: subentry.title,
                CONF_INCLUDE_BLOCKED: STATUS_BLOCKED in statuses,
                **subentry.data,
                CONF_STATUSES: [s for s in statuses if s != STATUS_BLOCKED],
            }
        else:
            suggested = {
                CONF_STATUSES: DEFAULT_STATUSES,
                CONF_TITLE_TEMPLATE: DEFAULT_TITLE,
                CONF_FIELDS: ["lang", "numAdult", "numChild"],
                CONF_SECRET_KEYS: ["pin"],
            }

        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                _calendar_schema(entry.runtime_data), suggested
            ),
            errors=errors,
            description_placeholders=placeholders,
        )


def _calendar_schema(coordinator: Beds24Coordinator) -> vol.Schema:
    rooms: list[SelectOptionDict] = []
    for prop in coordinator.properties.values():
        for room in prop["rooms"]:
            label = f"{prop['name']}: {room['name']}"
            rooms.append(SelectOptionDict(value=str(room["id"]), label=label))
            # Einheiten nur anbieten, wenn der Raumtyp mehrere davon hat.
            if len(room["units"]) > 1:
                rooms.extend(
                    SelectOptionDict(
                        value=f"{room['id']}:{unit['id']}",
                        label=f"{label}, {unit['name'] or unit['id']}",
                    )
                    for unit in room["units"]
                )
    codes = {
        folded: code
        for raw in coordinator.data.values()
        for folded, (code, _) in info_values(raw).items()
    }
    fields = [
        INFO_ALL,
        *(INFO_PREFIX + codes[c] for c in sorted(codes)),
        *BOOKING_FIELDS,
    ]
    time_source = SelectSelector(
        SelectSelectorConfig(
            options=[field for field in fields if field != INFO_ALL],
            custom_value=True,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )
    return vol.Schema(
        {
            vol.Required(CONF_NAME): TextSelector(),
            vol.Required(CONF_ROOMS): SelectSelector(
                SelectSelectorConfig(
                    options=rooms, multiple=True, mode=SelectSelectorMode.DROPDOWN
                )
            ),
            vol.Required(CONF_STATUSES): SelectSelector(
                SelectSelectorConfig(
                    options=STATUSES,
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="status",
                )
            ),
            vol.Required(CONF_INCLUDE_BLOCKED, default=False): BooleanSelector(),
            vol.Required(CONF_DAYS_BACK, default=DEFAULT_DAYS_BACK): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_DAYS_BACK,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="Tage",
                )
            ),
            vol.Optional(CONF_CHECK_IN): TimeSelector(),
            vol.Optional(CONF_CHECK_OUT): TimeSelector(),
            vol.Optional(CONF_CHECK_IN_SOURCE): time_source,
            vol.Optional(CONF_CHECK_OUT_SOURCE): time_source,
            vol.Optional(CONF_TITLE_TEMPLATE): TextSelector(),
            vol.Optional(CONF_FIELDS, default=[]): SelectSelector(
                SelectSelectorConfig(
                    options=fields,
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_SECRET_KEYS, default=[]): SelectSelector(
                SelectSelectorConfig(
                    options=[],
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )
