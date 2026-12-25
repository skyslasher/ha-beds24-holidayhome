"""Rechenkern der Buchungssteuerung, ohne Abhängigkeit von Home Assistant.

Der Kern kennt Aufenthalte (Buchung in einer Wohneinheit) und Zeitfenster. Für
jedes Paar merkt er sich, ob das Fenster gerade läuft oder schon vorbei ist.
Daraus entsteht jedes Ereignis genau einmal, auch über Neustarts hinweg.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

ACTIVE = "active"
DONE = "done"

# Werte, die bei einem Filter ohne Vergleichswert als "nicht gesetzt" gelten.
FALSE_VALUES = {"", "0", "nein", "no", "false", "off", "aus"}


@dataclass(slots=True)
class Stay:
    """Eine Buchung, bezogen auf eine Wohneinheit."""

    unit_id: str
    booking_id: str
    start: datetime
    end: datetime
    status: str
    summary: str
    data: dict[str, Any]
    secret_keys: set[str]
    calendars: set[str]

    @property
    def key(self) -> str:
        """Eindeutiger Schlüssel aus Wohneinheit und Buchung."""
        return f"{self.unit_id}|{self.booking_id}"

    @property
    def public_data(self) -> dict[str, Any]:
        """Daten ohne geheime Werte."""
        return {k: v for k, v in self.data.items() if k not in self.secret_keys}

    def merge(self, other: Stay) -> None:
        """Vereint dieselbe Buchung aus einem weiteren Kalender."""
        self.start = min(self.start, other.start)
        self.end = max(self.end, other.end)
        self.data = {**other.data, **self.data}
        self.secret_keys |= other.secret_keys
        self.calendars |= other.calendars

    def as_dict(self) -> dict[str, Any]:
        """Für die Ablage auf der Platte."""
        return {
            "unit_id": self.unit_id,
            "booking_id": self.booking_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "status": self.status,
            "summary": self.summary,
            "data": self.data,
            "secret_keys": sorted(self.secret_keys),
            "calendars": sorted(self.calendars),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Stay:
        """Gegenstück zu as_dict."""
        return cls(
            unit_id=raw["unit_id"],
            booking_id=raw["booking_id"],
            start=datetime.fromisoformat(raw["start"]),
            end=datetime.fromisoformat(raw["end"]),
            status=raw["status"],
            summary=raw["summary"],
            data=dict(raw["data"]),
            secret_keys=set(raw["secret_keys"]),
            calendars=set(raw["calendars"]),
        )


@dataclass(slots=True)
class Window:
    """Ein Zeitfenster relativ zu An- und Abreise."""

    id: str
    name: str
    units: set[str]
    start_ref: str = "arrival"
    start_offset: timedelta = timedelta()
    end_ref: str = "departure"
    end_offset: timedelta = timedelta()
    filter_key: str | None = None
    filter_values: list[str] = field(default_factory=list)
    # Vorlauf aus einer Entität: `dynamic` schaltet ihn ein, `lead` ist der
    # aktuelle Wert. Ohne gültigen Wert gilt start_offset.
    dynamic: bool = False
    lead: timedelta | None = None

    def matches(self, stay: Stay) -> bool:
        """Prüft Wohneinheit und Datenfilter."""
        if stay.unit_id not in self.units:
            return False
        if not self.filter_key:
            return True
        value = str(stay.data.get(self.filter_key, "")).strip().casefold()
        if self.filter_values:
            return value in {v.strip().casefold() for v in self.filter_values}
        return value not in FALSE_VALUES

    def interval(self, stay: Stay) -> tuple[datetime, datetime] | None:
        """Beginn und Ende für einen Aufenthalt oder None."""
        if not self.matches(stay):
            return None
        reference = {"arrival": stay.start, "departure": stay.end}
        if self.dynamic and self.lead is not None:
            start = stay.start - self.lead
        else:
            start = reference[self.start_ref] + self.start_offset
        end = reference[self.end_ref] + self.end_offset
        return (start, end) if start < end else None


@dataclass(frozen=True, slots=True)
class WindowState:
    """Ein Zeitfenster und die Aufenthalte, für die es gerade läuft."""

    id: str
    name: str
    unit_ids: frozenset[str]
    lead_entity: str | None
    active: tuple[Stay, ...]


@dataclass(slots=True)
class Event:
    """Ein Ereignis für den Bus."""

    type: str
    stay: Stay
    window: Window | None = None
    reason: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


STAY_WINDOW = "__stay__"


class Engine:
    """Verwaltet Aufenthalte, Zeitfenster und deren Zustand."""

    def __init__(self, units: Iterable[str], windows: Iterable[Window]) -> None:
        self.units = set(units)
        # An- und Abreise sind selbst ein Zeitfenster ohne Versatz.
        self.windows = {STAY_WINDOW: Window(STAY_WINDOW, "", self.units)}
        self.windows.update({window.id: window for window in windows})
        self.stays: dict[str, Stay] = {}
        self.marks: dict[str, dict[str, str]] = {}

    # Ablage

    def dump(self) -> dict[str, Any]:
        """Zustand für die Platte."""
        return {
            "stays": [stay.as_dict() for stay in self.stays.values()],
            "marks": self.marks,
        }

    def load(self, raw: Mapping[str, Any]) -> list[Event]:
        """Lädt den Zustand; entfernte Wohneinheiten und Fenster entfallen."""
        events: list[Event] = []
        self.marks = {
            key: dict(mark)
            for key, mark in raw["marks"].items()
            if key.partition("|")[0] in self.windows
        }
        for stay in map(Stay.from_dict, raw["stays"]):
            self.stays[stay.key] = stay
        for stay in list(self.stays.values()):
            if stay.unit_id not in self.units:
                events += self._remove(stay, "unit_removed")
        return events

    # Abgleich mit den Kalendern

    def sync(
        self,
        unit_id: str,
        calendars: Mapping[str, Iterable[Stay] | None],
        now: datetime,
        *,
        initial: bool = False,
    ) -> list[Event]:
        """Übernimmt den Stand aller Kalender einer Wohneinheit.

        None statt einer Liste heißt "Stand unbekannt". Buchungen aus so einem
        Kalender bleiben unverändert, damit ein Ausfall nichts löscht.
        """
        unknown = {name for name, stays in calendars.items() if stays is None}
        fresh: dict[str, Stay] = {}
        for stays in calendars.values():
            for stay in stays or ():
                if stay.key in fresh:
                    fresh[stay.key].merge(stay)
                else:
                    fresh[stay.key] = stay

        events: list[Event] = []
        known = [stay for stay in self.stays.values() if stay.unit_id == unit_id]
        for old in known:
            if old.calendars & unknown:
                fresh.pop(old.key, None)
            elif old.key not in fresh:
                events += self._remove(old, "cancelled", now)

        for key, stay in fresh.items():
            old = self.stays.get(key)
            if old is None:
                if stay.end > now:
                    self.stays[key] = stay
                    events.append(
                        Event("booking_created", stay, extra={"initial": initial})
                    )
                continue
            self.stays[key] = stay
            changed, previous = _diff(old, stay)
            if changed:
                events.append(
                    Event(
                        "booking_changed",
                        stay,
                        extra={"changed": changed, "previous": previous},
                    )
                )
        return events

    def _remove(
        self, stay: Stay, reason: str, now: datetime | None = None
    ) -> list[Event]:
        del self.stays[stay.key]
        events: list[Event] = []
        # Alte Buchungen fallen irgendwann aus dem Kalender. Das ist kein Storno.
        if now is None or stay.end > now:
            events.append(Event("booking_cancelled", stay, reason=reason))
        for window in self.windows.values():
            mark = self.marks.pop(f"{window.id}|{stay.key}", None)
            if mark and mark["phase"] == ACTIVE:
                events.append(_window_event("ended", window, stay, reason))
        return events

    # Zeitablauf

    def evaluate(self, now: datetime) -> list[Event]:
        """Bringt alle Zeitfenster auf den Stand `now`."""
        started: list[Event] = []
        ended: list[Event] = []
        for window in self.windows.values():
            for stay in self.stays.values():
                key = f"{window.id}|{stay.key}"
                mark = self.marks.get(key)
                phase = mark["phase"] if mark else None
                interval = self._interval(window, stay)

                if interval is None:
                    if phase == ACTIVE:
                        ended.append(_window_event("ended", window, stay, "no_match"))
                    self.marks.pop(key, None)
                elif now < interval[0]:
                    if phase == ACTIVE:
                        ended.append(
                            _window_event("ended", window, stay, "rescheduled")
                        )
                    self.marks.pop(key, None)
                elif now < interval[1]:
                    if phase != ACTIVE:
                        reason = "extended" if phase == DONE else "time"
                        started.append(_window_event("started", window, stay, reason))
                        self.marks[key] = {
                            "phase": ACTIVE,
                            "arrival": stay.start.isoformat(),
                            "since": now.isoformat(),
                        }
                elif phase != DONE:
                    # Ein komplett verpasstes Fenster wird nicht nachgeholt.
                    if phase == ACTIVE:
                        ended.append(_window_event("ended", window, stay, "time"))
                    self.marks[key] = {
                        "phase": DONE,
                        "arrival": stay.start.isoformat(),
                        "since": now.isoformat(),
                    }
        # Erst beenden, dann beginnen: wichtig bei Wechsel am selben Tag.
        return ended + started

    def _interval(self, window: Window, stay: Stay) -> tuple[datetime, datetime] | None:
        interval = window.interval(stay)
        mark = self.marks.get(f"{window.id}|{stay.key}")
        if (
            interval
            and window.dynamic
            and mark
            and mark["arrival"] == stay.start.isoformat()
        ):
            # Beim Heizen sinkt der nötige Vorlauf. Ein begonnenes Fenster darf
            # deshalb nicht wieder zurückspringen.
            return datetime.fromisoformat(mark["since"]), interval[1]
        return interval

    def next_change(self, now: datetime) -> datetime | None:
        """Nächster Zeitpunkt, zu dem sich etwas ändert."""
        return min(
            (
                moment
                for window in self.windows.values()
                for stay in self.stays.values()
                if (interval := self._interval(window, stay))
                for moment in interval
                if moment > now
            ),
            default=None,
        )

    def active(self, window_id: str, unit_id: str | None = None) -> list[Stay]:
        """Aufenthalte, für die ein Fenster gerade läuft."""
        return sorted(
            (
                stay
                for stay in self.stays.values()
                if (unit_id is None or stay.unit_id == unit_id)
                and self.marks.get(f"{window_id}|{stay.key}", {}).get("phase") == ACTIVE
            ),
            key=lambda stay: (stay.start, stay.key),
        )

    def upcoming(self, window_id: str, now: datetime) -> datetime | None:
        """Nächster Beginn eines Fensters."""
        window = self.windows[window_id]
        return min(
            (
                interval[0]
                for stay in self.stays.values()
                if (interval := self._interval(window, stay)) and interval[0] > now
            ),
            default=None,
        )

    def active_until(self, window_id: str) -> datetime | None:
        """Ende des laufenden Fensters, nahtlose Folgebuchungen eingerechnet."""
        window = self.windows[window_id]
        until = max(
            (
                interval[1]
                for stay in self.active(window_id)
                if (interval := self._interval(window, stay))
            ),
            default=None,
        )
        if until is None:
            return None
        intervals = [
            interval
            for stay in self.stays.values()
            if (interval := self._interval(window, stay))
        ]
        for start, end in sorted(intervals):
            if start <= until < end:
                until = end
        return until


def _window_event(kind: str, window: Window, stay: Stay, reason: str) -> Event:
    if window.id == STAY_WINDOW:
        return Event(
            "arrival" if kind == "started" else "departure", stay, None, reason
        )
    return Event(f"window_{kind}", stay, window, reason)


def _diff(old: Stay, new: Stay) -> tuple[list[str], dict[str, Any]]:
    changed: list[str] = []
    previous: dict[str, Any] = {}
    for name in ("start", "end", "status", "summary"):
        before = getattr(old, name)
        if before != getattr(new, name):
            changed.append(name)
            previous[name] = (
                before.isoformat() if isinstance(before, datetime) else before
            )
    secret = old.secret_keys | new.secret_keys
    for key in sorted(old.data.keys() | new.data.keys()):
        if old.data.get(key) != new.data.get(key):
            changed.append(f"data.{key}")
            if key not in secret:
                previous[f"data.{key}"] = old.data.get(key)
    return changed, previous
