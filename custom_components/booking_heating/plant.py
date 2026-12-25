"""Eine Anlage: misst, entscheidet und stellt die Sollwerte."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import (
    CALL_TIMEOUT,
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
    MAX_ATTEMPTS,
    MAX_TEMPERATURE_AGE,
    RETRY_AFTER,
    SUBENTRY_WATER,
)
from .logic import Demand, Phase, Settings, lead_minutes, next_phase
from .source import linked_windows, read_demand

_LOGGER = logging.getLogger(__name__)

MISSING = (None, STATE_UNAVAILABLE, STATE_UNKNOWN)

type HeatingEntry = ConfigEntry[dict[str, Plant]]


@dataclass(slots=True)
class Attempt:
    """Laufender Stellversuch an einem Gerät."""

    value: float | str
    count: int = 0
    last: datetime | None = None
    sent: bool = False


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class Plant:
    """Heizkreis oder Warmwasserbereiter."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: HeatingEntry,
        subentry: ConfigSubentry,
        stored: dict[str, Any],
        save: Callable[[], None],
    ) -> None:
        data = subentry.data
        self.hass = hass
        self.entry = entry
        self.id = subentry.subentry_id
        self.name = subentry.title
        self.is_water = subentry.subentry_type == SUBENTRY_WATER
        self.actuators: list[str] = data[CONF_ACTUATORS]
        self.sensors: list[str] = data.get(CONF_SENSORS, [])
        self.settings = Settings(
            comfort=data[CONF_COMFORT],
            room_target=data.get(CONF_ROOM_TARGET),
            eco=data[CONF_ECO],
            rate=data[CONF_RATE],
            buffer=timedelta(minutes=data[CONF_BUFFER]),
            legionella=data.get(CONF_LEGIONELLA, False),
            legionella_setpoint=data.get(CONF_LEGIONELLA_SETPOINT, 0),
            legionella_min=data.get(CONF_LEGIONELLA_MIN, 0),
            hold=timedelta(minutes=data.get(CONF_LEGIONELLA_HOLD, 0)),
        )
        self.boost: str | None = (
            data.get(CONF_LEGIONELLA_SWITCH) if self.settings.legionella else None
        )
        # Wird vom Vorlauf-Sensor gesetzt, sobald seine Entität feststeht.
        self.lead_entity: str | None = None

        self.enabled: bool = stored.get("enabled", False)
        self.phase = Phase(stored.get("phase", Phase.IDLE))
        self.run_done: bool = stored.get("run_done", False)
        self.last_run = _time(stored.get("last_run"))
        self.measured_rate: float | None = stored.get("measured_rate")
        # Je Gerät der Wert, den es zuletzt angenommen hat. Nur bei Abweichung
        # wird gestellt, damit Gäste ihre Heizung selbst verstellen können.
        self._applied: dict[str, float | str] = stored.get("applied", {})
        self._heat_start: dict[str, Any] | None = stored.get("heat_start")
        self._run_arrival: str | None = stored.get("run_arrival")
        self._last_temperature: float | None = stored.get("temperature")
        self._last_measured = _time(stored.get("measured_at"))

        self._demand: Demand | None = None
        self._linked = False
        self._stopping = False
        self._hold_since: datetime | None = None
        self._attempts: dict[str, Attempt] = {}
        self._lock = asyncio.Lock()
        self._save = save
        self._saved: dict[str, Any] = {}
        self._listeners: list[Callable[[], None]] = []

    def dump(self) -> dict[str, Any]:
        """Zustand für die Platte."""
        return {
            "enabled": self.enabled,
            "phase": self.phase.value,
            "run_done": self.run_done,
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "measured_rate": self.measured_rate,
            "applied": self._applied,
            "heat_start": self._heat_start,
            "run_arrival": self._run_arrival,
            "temperature": self._last_temperature,
            "measured_at": (
                self._last_measured.isoformat() if self._last_measured else None
            ),
        }

    def _save_if_changed(self) -> None:
        # Messwerte allein sind keinen Schreibvorgang wert (Speicherkarten).
        state = self.dump() | {"temperature": None, "measured_at": None}
        state["applied"] = dict(self._applied)
        if state != self._saved:
            self._saved = state
            self._save()

    # Messen

    @property
    def watched(self) -> list[str]:
        """Entitäten, deren Änderung eine neue Bewertung auslöst."""
        return [*self.sensors, *self.actuators]

    @property
    def temperature(self) -> float | None:
        """Kälteste aktuelle Messung, ersatzweise die der Geräte selbst."""
        values = [
            value
            for entity_id in self.sensors
            if (state := self.hass.states.get(entity_id))
            and (value := _number(state.state)) is not None
        ]
        if not self.sensors:
            values = [
                value
                for entity_id in self.actuators
                if (state := self.hass.states.get(entity_id))
                and state.state not in MISSING
                and (value := _number(state.attributes.get("current_temperature")))
                is not None
            ]
        return min(values, default=None)

    def _planning_temperature(self, now: datetime) -> float:
        """Temperatur für den Vorlauf, notfalls vorsichtig geschätzt."""
        if self._last_temperature is not None and self._last_measured:
            if now - self._last_measured <= MAX_TEMPERATURE_AGE:
                return self._last_temperature
        return self.settings.fallback_temperature

    @property
    def lead(self) -> int:
        """Vorlauf in Minuten."""
        return lead_minutes(
            self.settings.lead(self._planning_temperature(dt_util.utcnow()))
        )

    @property
    def status(self) -> str:
        """Betriebsart oder der Grund, warum nicht geschaltet wird."""
        if not self.enabled:
            return "disabled"
        if self._demand is None:
            return "unknown_demand" if self._linked else "no_window"
        return self.phase.value

    # Entscheiden

    @callback
    def async_listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Meldet jede Neubewertung."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_evaluate(self, now: datetime | None = None) -> None:
        """Bewertet den Bedarf neu und stellt bei Bedarf die Geräte."""
        now = now or dt_util.utcnow()
        if (temperature := self.temperature) is not None:
            self._last_temperature = temperature
            self._last_measured = now
        if self.lead_entity:
            windows = linked_windows(self.hass, self.lead_entity)
            self._linked = windows is None or bool(windows)
            self._demand = read_demand(self.hass, self.lead_entity, now)
        demand = self._demand
        if demand is None and self.phase is Phase.LEGIONELLA and self._run_arrival:
            # Ein begonnener Lauf muss auch ohne Buchungsdaten enden.
            arrival = datetime.fromisoformat(self._run_arrival)
            demand = Demand(True, now >= arrival, arrival)
        if self.enabled and not self._stopping and demand is not None:
            self._update_phase(demand, temperature, now)
            self.entry.async_create_task(
                self.hass, self.async_apply(), f"{DOMAIN} {self.name}"
            )
        self._save_if_changed()
        for listener in list(self._listeners):
            listener()

    def _update_phase(
        self, demand: Demand, temperature: float | None, now: datetime
    ) -> None:
        old = self.phase
        if old is Phase.LEGIONELLA:
            self._track_run(temperature, now)
        finished = self.run_done
        if demand.occupied or not demand.active:
            self.run_done = False
        self.phase = next_phase(
            self.settings,
            old,
            demand,
            self.run_done,
            self._planning_temperature(now),
            now,
        )
        if self.phase is Phase.LEGIONELLA and demand.arrival:
            self._run_arrival = demand.arrival.isoformat()
        if self.phase is not old:
            _LOGGER.info("%s: %s -> %s", self.name, old, self.phase)
            if old is Phase.LEGIONELLA:
                self._hold_since = None
                # Bei Storno fehlt der Lauf niemandem, bei Anreise schon.
                if not finished and demand.occupied:
                    self._issue("legionella_incomplete", True)
            if old is Phase.IDLE and temperature is not None:
                self._heat_start = {"at": now.isoformat(), "from": temperature}
            elif self.phase is Phase.IDLE:
                self._heat_start = None
        self._track_rate(temperature, now)

    def _track_run(self, temperature: float | None, now: datetime) -> None:
        """Zählt die Haltezeit. Jede Unterschreitung beginnt von vorn."""
        if temperature is None or temperature < self.settings.legionella_min:
            self._hold_since = None
            return
        self._hold_since = self._hold_since or now
        if now - self._hold_since >= self.settings.hold:
            self.run_done = True
            self.last_run = now
            self._issue("legionella_incomplete", False)

    def _track_rate(self, temperature: float | None, now: datetime) -> None:
        """Misst, wie schnell die Anlage wirklich aufheizt."""
        if self._heat_start is None or temperature is None:
            return
        settings = self.settings
        target = (
            settings.legionella_min if self.phase is Phase.LEGIONELLA else settings.warm
        )
        if temperature < target - 0.3:
            return
        hours = (
            now - datetime.fromisoformat(self._heat_start["at"])
        ).total_seconds() / 3600
        risen = temperature - self._heat_start["from"]
        self._heat_start = None
        # Kurze Wege sind zu ungenau.
        if risen >= 2 and hours > 0:
            self.measured_rate = round(risen / hours, 2)

    async def async_set_enabled(self, enabled: bool) -> None:
        """Schaltet die Automatik ein oder aus."""
        if not enabled and self.phase is Phase.LEGIONELLA:
            # Nicht auf Legionellentemperatur stehen lassen.
            self.phase = Phase.COMFORT
            self._attempts = {}
            # Rückmeldungen der Geräte dürfen den Lauf nicht neu starten.
            self._stopping = True
            try:
                await self.async_apply()
            finally:
                self._stopping = False
            wanted = self._wanted()
            if any(
                self._applied.get(entity) != value
                and not ((a := self._attempts.get(entity)) and a.sent)
                for entity, value in wanted.items()
            ):
                self.phase = Phase.LEGIONELLA
                raise HomeAssistantError(
                    f"{self.name}: Der Legionellenlauf ließ sich nicht beenden. "
                    "Die Automatik bleibt an. Prüfe das Gerät oder stelle es von Hand."
                )
        self.enabled = enabled
        self.phase = Phase.IDLE
        self.run_done = False
        self._hold_since = None
        self._heat_start = None
        self._applied = {}
        self._attempts = {}
        self.async_evaluate()

    # Stellen

    def _wanted(self) -> dict[str, float | str]:
        wanted: dict[str, float | str] = {}
        if self.boost:
            wanted[self.boost] = (
                STATE_ON if self.phase is Phase.LEGIONELLA else STATE_OFF
            )
        setpoint = self.settings.setpoint(self.phase)
        return wanted | dict.fromkeys(self.actuators, setpoint)

    async def async_apply(self) -> None:
        """Stellt alle Geräte, die den gewünschten Wert noch nicht haben."""
        async with self._lock:
            for entity_id in list(self._wanted()):
                # Der Wunsch kann sich während eines langsamen Aufrufs ändern.
                await self._apply_one(entity_id, self._wanted()[entity_id])
        self._save_if_changed()

    async def _apply_one(self, entity_id: str, value: float | str) -> None:
        if self._applied.get(entity_id) == value:
            self._attempts.pop(entity_id, None)
            return
        attempt = self._attempts.get(entity_id)
        if attempt is None or attempt.value != value:
            attempt = self._attempts[entity_id] = Attempt(value)
        state = self.hass.states.get(entity_id)
        if attempt.sent and state and _accepted(state, value):
            self._done(entity_id, value)
            return
        now = dt_util.utcnow()
        if attempt.last and now - attempt.last < RETRY_AFTER:
            return
        if attempt.count >= MAX_ATTEMPTS:
            self._issue("device_failed", True, entity_id)
            if attempt.sent:
                # Das Gerät ist erreichbar, übernimmt den Wert aber nicht.
                # Weiter zu senden würde nur Batterien leeren.
                self._applied[entity_id] = value
                self._attempts.pop(entity_id)
                return
        attempt.last = now
        attempt.count += 1
        attempt.sent = False
        if state is None or state.state == STATE_UNAVAILABLE:
            return
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                await self._send(state, value)
        except Exception as err:  # noqa: BLE001 - Geräte melden beliebige Fehler
            _LOGGER.warning("%s: %s nicht gestellt: %r", self.name, entity_id, err)
            return
        attempt.sent = True
        if (state := self.hass.states.get(entity_id)) and _accepted(state, value):
            self._done(entity_id, value)

    def _done(self, entity_id: str, value: float | str) -> None:
        self._applied[entity_id] = value
        self._attempts.pop(entity_id, None)
        self._issue("device_failed", False, entity_id)

    async def _send(self, state: State, value: float | str) -> None:
        async def call(domain: str, service: str, **data: Any) -> None:
            await self.hass.services.async_call(
                domain, service, {"entity_id": state.entity_id, **data}, blocking=True
            )

        domain = state.domain
        if isinstance(value, str):
            await call("homeassistant", f"turn_{value}")
        elif domain in ("number", "input_number"):
            await call(domain, "set_value", value=value)
        else:
            if self.phase is not Phase.IDLE and state.state == STATE_OFF:
                if domain == "water_heater":
                    await call(domain, "turn_on")
                else:
                    modes = state.attributes.get("hvac_modes") or []
                    mode = next(
                        (m for m in ("heat", "auto", "heat_cool") if m in modes), None
                    )
                    if mode:
                        await call(domain, "set_hvac_mode", hvac_mode=mode)
            await call(domain, "set_temperature", temperature=value)

    @callback
    def _issue(self, key: str, active: bool, entity_id: str = "") -> None:
        issue_id = f"{key}_{self.id}_{entity_id}"
        if not active:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={"plant": self.name, "entity": entity_id},
        )


def _accepted(state: State, value: float | str) -> bool:
    """Zeigt das Gerät den gestellten Wert?"""
    if isinstance(value, str):
        return state.state == value
    if state.domain in ("number", "input_number"):
        actual = _number(state.state)
    else:
        actual = _number(state.attributes.get("temperature"))
    # Geräte runden auf ihre Schrittweite.
    return actual is not None and abs(actual - value) <= 0.5


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
