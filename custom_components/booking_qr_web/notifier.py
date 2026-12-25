"""Fasst Fehler zu möglichst wenigen Push-Meldungen zusammen."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.notify import (
    ATTR_MESSAGE,
    ATTR_TITLE,
    DOMAIN as NOTIFY_DOMAIN,
    SERVICE_SEND_MESSAGE,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import CONF_NOTIFY, CONF_RETRY_MINUTES, REMINDER

_LOGGER = logging.getLogger(__name__)

TITLE = "QR-Codes für Gäste: Störung"
LABELS = {
    "upload": "Hochladen",
    "delete": "Löschen",
    "info": "Adresse in Beds24 eintragen",
}
SHOWN = 10


@dataclass(frozen=True, slots=True)
class Problem:
    """Ein anhaltender Fehler."""

    step: str
    booking_id: str
    error: str
    since: float

    @property
    def area(self) -> str:
        """Hochladen und Löschen scheitern meist aus demselben Grund."""
        return "beds24" if self.step == "info" else "webspace"


class Notifier:
    """Meldet eine Störung einmal und danach täglich, bis alles behoben ist.

    Kommen währenddessen weitere Fehler derselben Art hinzu, stehen sie in der
    nächsten täglichen Meldung. Nur eine neue Art von Störung meldet er sofort.
    """

    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any]) -> None:
        self._hass = hass
        self._targets: list[str] = options.get(CONF_NOTIFY, [])
        self._minutes: int = options[CONF_RETRY_MINUTES]
        self._blocked_until = 0.0
        self.last: dict[str, Any] | None = None

    async def async_notify(self, problems: list[Problem]) -> None:
        """Sendet, falls eine Meldung fällig ist."""
        if not problems:
            self.last = None
            return
        now = dt_util.utcnow().timestamp()
        areas = {problem.area for problem in problems}
        if (
            self.last
            and areas <= set(self.last["areas"])
            and now < self.last["at"] + REMINDER.total_seconds()
        ):
            return
        if not self._targets or now < self._blocked_until:
            return
        if await self._send(self.text(problems)):
            known = set(self.last["areas"]) if self.last else set()
            self.last = {"at": now, "areas": sorted(areas | known)}
        else:
            # Nicht jede Minute versuchen und protokollieren.
            wait = timedelta(minutes=self._minutes)
            self._blocked_until = now + wait.total_seconds()

    async def _send(self, message: str) -> bool:
        """Ein erreichtes Gerät genügt, sonst bekämen die übrigen es doppelt."""
        sent = False
        for target in self._targets:
            state = self._hass.states.get(target)
            if state is None or state.state == STATE_UNAVAILABLE:
                _LOGGER.warning("Push-Ziel %s ist nicht verfügbar", target)
                continue
            try:
                await self._hass.services.async_call(
                    NOTIFY_DOMAIN,
                    SERVICE_SEND_MESSAGE,
                    {
                        ATTR_ENTITY_ID: target,
                        ATTR_TITLE: TITLE,
                        ATTR_MESSAGE: message,
                    },
                    blocking=True,
                )
                sent = True
            except HomeAssistantError as err:
                _LOGGER.warning("Push an %s gescheitert: %s", target, err)
        return sent

    def text(self, problems: Iterable[Problem]) -> str:
        """Eine Zeile je Vorgang und Grund, ohne Adressen und Namen."""
        groups: dict[tuple[str, str], list[Problem]] = {}
        for problem in problems:
            groups.setdefault((problem.step, problem.error), []).append(problem)
        lines = []
        for (step, error), items in sorted(groups.items()):
            numbers = sorted(item.booking_id for item in items)
            shown = ", ".join(numbers[:SHOWN])
            if len(numbers) > SHOWN:
                shown += f" und {len(numbers) - SHOWN} weitere"
            since = dt_util.as_local(
                dt_util.utc_from_timestamp(min(item.since for item in items))
            )
            lines.append(
                f"{LABELS[step]}: {error}. Seit {since:%d.%m. %H:%M}, Buchung {shown}."
            )
        lines.append(f"Neuer Versuch alle {self._minutes} Minuten.")
        return "\n".join(lines)
