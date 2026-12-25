"""Verbindet den Rechenkern mit Kalendern, Uhr und Ereignisbus."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from custom_components.beds24_calendar import api as source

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
    EVENT_BOOKING,
    REF_ARRIVAL,
    REF_DEPARTURE,
    SUBENTRY_UNIT,
    SUBENTRY_WINDOW,
)
from .engine import STAY_WINDOW, Engine, Event, Stay, Window, WindowState

_LOGGER = logging.getLogger(__name__)

SIGNAL_UPDATED = f"{DOMAIN}_updated"

type BookingControlEntry = ConfigEntry[Manager]

# Bewusst nicht über den Ladezustand des Eintrags: Die ersten Signale und
# Ereignisse kommen, während Home Assistant ihn noch als "wird geladen" führt.
DATA_MANAGER: HassKey[Manager] = HassKey(DOMAIN)


class Manager:
    """Hält alle Wohneinheiten und Zeitfenster aktuell."""

    def __init__(self, hass: HomeAssistant, entry: BookingControlEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.unit_names: dict[str, str] = {}
        self._calendars: dict[str, list[str]] = {}
        self._use_blocked: set[str] = set()
        self._lead_entities: dict[str, str] = {}
        windows: list[Window] = []
        for subentry in entry.subentries.values():
            if subentry.subentry_type == SUBENTRY_UNIT:
                self.unit_names[subentry.subentry_id] = subentry.title
                self._calendars[subentry.subentry_id] = subentry.data[CONF_CALENDARS]
                if subentry.data.get(CONF_USE_BLOCKED):
                    self._use_blocked.add(subentry.subentry_id)
            elif subentry.subentry_type == SUBENTRY_WINDOW:
                data = subentry.data
                if lead_entity := data.get(CONF_LEAD_ENTITY):
                    self._lead_entities[subentry.subentry_id] = lead_entity
                windows.append(
                    Window(
                        id=subentry.subentry_id,
                        name=subentry.title,
                        units=set(data[CONF_UNITS]),
                        start_ref=data.get(CONF_START_REF, REF_ARRIVAL),
                        start_offset=timedelta(minutes=data.get(CONF_START_OFFSET, 0)),
                        end_ref=data.get(CONF_END_REF, REF_DEPARTURE),
                        end_offset=timedelta(minutes=data.get(CONF_END_OFFSET, 0)),
                        filter_key=data.get(CONF_FILTER_KEY),
                        filter_values=data.get(CONF_FILTER_VALUES, []),
                        dynamic=bool(lead_entity),
                    )
                )
        self.engine = Engine(self.unit_names, windows)
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True
        )
        self._first_run = True
        self._pending: list[Event] = []
        self._unsub_timer: CALLBACK_TYPE | None = None
        self._running = False

    @property
    def running(self) -> bool:
        """Erst nach dem Start von Home Assistant stimmen die Zustände."""
        return self._running

    async def async_load(self) -> None:
        """Lädt den letzten Zustand."""
        if stored := await self._store.async_load():
            self._first_run = False
            self._pending = self.engine.load(stored)

    @callback
    def async_start_when_ready(self) -> None:
        """Beginnt, sobald Automationen bereit sind."""
        self.entry.async_on_unload(self._cancel_timer)
        # Vor dem Startende würden Automationen die Ereignisse verpassen.
        self.entry.async_on_unload(async_at_started(self.hass, self._async_start))

    async def async_shutdown(self) -> None:
        """Sichert den Zustand beim Entladen."""
        if self._running:
            await self._store.async_save(self.engine.dump())

    async def async_remove_store(self) -> None:
        """Löscht den gespeicherten Zustand."""
        await self._store.async_remove()

    @callback
    def _async_start(self, hass: HomeAssistant) -> None:
        self._running = True
        hass.data[DATA_MANAGER] = self
        self.entry.async_on_unload(self._async_unpublish)
        self.entry.async_on_unload(
            async_dispatcher_connect(hass, source.SIGNAL_UPDATED, self.async_sync)
        )
        if self._lead_entities:
            self.entry.async_on_unload(
                async_track_state_change_event(
                    hass, set(self._lead_entities.values()), self._async_lead_changed
                )
            )
        self.async_sync()

    @callback
    def _async_unpublish(self) -> None:
        self.hass.data.pop(DATA_MANAGER, None)

    @callback
    def _async_lead_changed(self, _: Any) -> None:
        self._async_evaluate([])

    @callback
    def async_sync(self) -> None:
        """Gleicht mit den Kalendern ab."""
        now = dt_util.utcnow()
        events, self._pending = self._pending, []
        for unit_id, calendars in self._calendars.items():
            snapshot = {name: self._read(unit_id, name) for name in calendars}
            events += self.engine.sync(unit_id, snapshot, now, initial=self._first_run)
        self._first_run = False
        self._async_evaluate(events)

    def _read(self, unit_id: str, entity_id: str) -> list[Stay] | None:
        issue_id = f"calendar_missing_{entity_id}"
        bookings = source.async_get_bookings(self.hass, entity_id)
        if bookings is None:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="calendar_missing",
                translation_placeholders={
                    "calendar": entity_id,
                    "unit": self.unit_names[unit_id],
                },
            )
            return None
        ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        return [
            Stay(
                unit_id=unit_id,
                booking_id=booking.id,
                start=booking.start,
                end=booking.end,
                status=booking.status,
                summary=booking.summary,
                data=dict(booking.data),
                secret_keys=set(booking.secret_keys),
                calendars={entity_id},
            )
            for booking in bookings
            if not booking.blocked or unit_id in self._use_blocked
        ]

    @callback
    def _async_evaluate(self, events: list[Event]) -> None:
        for window_id, entity_id in self._lead_entities.items():
            self.engine.windows[window_id].lead = self._read_lead(entity_id)
        now = dt_util.utcnow()
        events = events + self.engine.evaluate(now)

        # Entitäten zuerst, damit Automationen beim Ereignis passende Zustände sehen.
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)
        for event in events:
            self.hass.bus.async_fire(EVENT_BOOKING, self.event_data(event))
        self._store.async_delay_save(self.engine.dump, 1)

        self._cancel_timer()
        if moment := self.engine.next_change(now):
            self._unsub_timer = async_track_point_in_utc_time(
                self.hass, self._async_timer, moment
            )

    def _read_lead(self, entity_id: str) -> timedelta | None:
        state = self.hass.states.get(entity_id)
        try:
            minutes = float(state.state) if state else math.nan
        except ValueError:
            return None
        if not math.isfinite(minutes) or minutes < 0:
            return None
        return timedelta(minutes=min(minutes, 28 * 24 * 60))

    @callback
    def _async_timer(self, _: datetime) -> None:
        self._unsub_timer = None
        self._async_evaluate([])

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None

    # Darstellung nach außen

    def window_states(self) -> list[WindowState]:
        """Zeitfenster für die öffentliche Schnittstelle."""
        return [
            WindowState(
                id=window.id,
                name=window.name,
                unit_ids=frozenset(window.units),
                lead_entity=self._lead_entities.get(window.id),
                active=tuple(self.engine.active(window.id)),
            )
            for window in self.engine.windows.values()
            if window.id != STAY_WINDOW
        ]

    def stay_data(self, stay: Stay, *, include_secrets: bool = False) -> dict[str, Any]:
        """Einheitliche Form einer Buchung für Ereignisse, Attribute, Aktionen."""
        return {
            "booking_id": stay.booking_id,
            "unit_id": stay.unit_id,
            "unit": self.unit_names.get(stay.unit_id),
            "start": dt_util.as_local(stay.start).isoformat(),
            "end": dt_util.as_local(stay.end).isoformat(),
            "status": stay.status,
            "summary": stay.summary,
            "data": dict(stay.data) if include_secrets else stay.public_data,
            "secret_keys": sorted(stay.secret_keys & stay.data.keys()),
        }

    def event_data(self, event: Event) -> dict[str, Any]:
        """Inhalt eines Ereignisses."""
        data = {"type": event.type, **self.stay_data(event.stay)}
        if event.window:
            data["window_id"] = event.window.id
            data["window"] = event.window.name
        if event.reason:
            data["reason"] = event.reason
        return data | event.extra


def subscribe(hass: HomeAssistant, action: Callable[[], None]) -> CALLBACK_TYPE:
    """Ruft `action` nach jeder Aktualisierung auf."""
    return async_dispatcher_connect(hass, SIGNAL_UPDATED, action)
