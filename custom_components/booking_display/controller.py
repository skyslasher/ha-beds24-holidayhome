"""Verbindet den Rechenkern mit Buchungssteuerung und Home-Assistant-Profilen."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.booking_control import api as control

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
    SUBENTRY_INTERFACE,
)
from .logic import Interface, State, evaluate

_LOGGER = logging.getLogger(__name__)

SIGNAL_UPDATED = f"{DOMAIN}_updated"
ISSUE_PROFILE = "profile_not_writable"

type BookingDisplayEntry = ConfigEntry[Controller]


def unit_names(hass: HomeAssistant) -> dict[str, str]:
    """Wohneinheiten der Buchungssteuerung als {ID: Name}."""
    return {
        subentry.subentry_id: subentry.title
        for entry in hass.config_entries.async_entries("booking_control")
        for subentry in entry.subentries.values()
        if subentry.subentry_type == "unit"
    }


async def async_set_user_language(
    hass: HomeAssistant, user_id: str, language: str
) -> None:
    """Setzt die Sprache im Profil. Geöffnete Oberflächen wechseln sofort."""
    # Home Assistant bietet dafür keine offizielle Schnittstelle. Der Import
    # steht hier, damit eine Umstellung dort nicht das ganze Modul lahmlegt.
    from homeassistant.components.frontend.storage import (  # noqa: PLC0415
        async_user_store,
    )

    store = await async_user_store(hass, user_id)
    current = store.data.get("language") or {}
    if current.get("language") != language:
        # Zahlen-, Zeit- und Datumsformat des Profils bleiben erhalten.
        await store.async_set_item("language", {**current, "language": language})


class Controller:
    """Hält alle Interfaces auf dem Stand der Buchungen."""

    def __init__(self, hass: HomeAssistant, entry: BookingDisplayEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.interfaces: dict[str, Interface] = {}
        self.states: dict[str, State] = {}
        self._titles: dict[str, str] = {}
        self._users: dict[str, list[str]] = {}
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_INTERFACE:
                continue
            data = subentry.data
            self._titles[subentry.subentry_id] = subentry.title
            self._users[subentry.subentry_id] = data.get(CONF_USERS, [])
            self.interfaces[subentry.subentry_id] = Interface(
                unit_id=data[CONF_UNIT],
                default_language=data[CONF_DEFAULT_LANGUAGE],
                fallback_language=data[CONF_FALLBACK_LANGUAGE],
                language_key=data.get(CONF_LANGUAGE_KEY),
                lead=timedelta(minutes=data.get(CONF_LEAD, 0)),
                owner_key=data.get(CONF_OWNER_KEY),
                owner_values=data.get(CONF_OWNER_VALUES, []),
            )
        # Je Benutzer die Buchung und Sprache, die zuletzt gesetzt wurden. So
        # bleibt eine Sprache stehen, die ein Gast selbst am Display wählt.
        self._applied: dict[str, list[str | None]] = {}
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}"
        )
        self._lock = asyncio.Lock()
        self._unsub_timer: CALLBACK_TYPE | None = None

    async def async_load(self) -> None:
        """Lädt, was zuletzt gesetzt wurde."""
        if stored := await self._store.async_load():
            self._applied = stored["applied"]

    async def async_remove_store(self) -> None:
        """Löscht den gespeicherten Zustand."""
        await self._store.async_remove()

    @callback
    def async_start_when_ready(self) -> None:
        """Beginnt nach dem Start, wenn der Buchungsstand geladen ist."""
        self.entry.async_on_unload(self._cancel_timer)
        self.entry.async_on_unload(async_at_started(self.hass, self._async_start))

    @callback
    def _async_start(self, hass: HomeAssistant) -> None:
        self.entry.async_on_unload(control.async_subscribe(hass, self.async_update))
        # Beim Laden meldet sich die Buchungssteuerung, bevor sie als geladen
        # gilt. Erst dieser Zustandswechsel macht ihren Stand lesbar.
        self.entry.async_on_unload(
            async_dispatcher_connect(
                hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entry_changed
            )
        )
        self.async_update()

    @callback
    def _async_entry_changed(self, _: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain == "booking_control":
            self.async_update()

    @callback
    def async_update(self) -> None:
        """Berechnet alle Interfaces neu und zieht die Profile nach."""
        self._cancel_timer()
        stays = control.async_get_stays(self.hass)
        units = unit_names(self.hass)
        now = dt_util.utcnow()
        moments: list[datetime] = []
        self.states = {}
        for key, interface in self.interfaces.items():
            issue_id = f"unit_missing_{key}"
            if interface.unit_id not in units:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="unit_missing",
                    translation_placeholders={"interface": self._titles[key]},
                )
                continue
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            if stays is None:
                # Stand unbekannt: nichts umstellen.
                continue
            self.states[key], moment = evaluate(interface, stays, now)
            if moment:
                moments.append(moment)
        if moments:
            self._unsub_timer = async_track_point_in_utc_time(
                self.hass, self._async_timer, min(moments)
            )
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)
        self.entry.async_create_task(self.hass, self._async_apply(), "Sprache setzen")

    async def _async_apply(self) -> None:
        async with self._lock:
            wanted = {
                user_id: [state.stay_key, state.language]
                for key, state in self.states.items()
                for user_id in self._users[key]
            }
            changed = False
            for user_id, target in wanted.items():
                if self._applied.get(user_id) == target:
                    continue
                if await self.hass.auth.async_get_user(user_id) is None:
                    _LOGGER.warning(
                        "Ein ausgewählter Benutzer existiert nicht mehr: %s", user_id
                    )
                    continue
                try:
                    await async_set_user_language(self.hass, user_id, str(target[1]))
                except Exception:
                    _LOGGER.exception("Die Sprache ließ sich nicht setzen")
                    ir.async_create_issue(
                        self.hass,
                        DOMAIN,
                        ISSUE_PROFILE,
                        is_fixable=False,
                        severity=ir.IssueSeverity.ERROR,
                        translation_key=ISSUE_PROFILE,
                    )
                    return
                self._applied[user_id] = target
                changed = True
            if changed:
                ir.async_delete_issue(self.hass, DOMAIN, ISSUE_PROFILE)
                await self._store.async_save({"applied": self._applied})

    @callback
    def _async_timer(self, _: datetime) -> None:
        self._unsub_timer = None
        self.async_update()

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None
