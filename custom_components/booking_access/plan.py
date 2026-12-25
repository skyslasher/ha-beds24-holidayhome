"""Berechnet aus Buchungen die gewünschten Zugänge, ohne Netzwerkzugriff."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from .const import GROUP_KEY

# Zustände, die ein Eingreifen brauchen.
PIN_MISSING = "pin_missing"
PIN_INVALID = "pin_invalid"
PIN_CONFLICT = "pin_conflict"
# Dieselbe PIN gehört noch einer früheren Buchung. Löst sich von selbst.
WAITING = "waiting"
READY = "ready"

# Teile einer Gruppenbuchung gelten als gleichzeitig, wenn An- und Abreise
# höchstens so weit auseinander liegen (verschiedene Check-in-Zeiten).
GROUP_TOLERANCE = timedelta(hours=12)


class StayLike(Protocol):
    """Was der Plan von einer Buchung braucht."""

    unit_id: str
    booking_id: str
    start: datetime
    end: datetime
    summary: str
    data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Assignment:
    """Welche Wohneinheiten welche Türen öffnen."""

    units: frozenset[str]
    resources: frozenset[str]
    pin_key: str
    start_offset: timedelta = timedelta()
    end_offset: timedelta = timedelta()


@dataclass(slots=True)
class Access:
    """Ein gewünschter Gastnutzer.

    `pin` None heißt: vorhandene PIN unverändert lassen.
    """

    key: str
    first_name: str
    last_name: str
    start: datetime
    end: datetime
    resources: set[str]
    units: set[str]
    group: str
    pin: str | None = None
    bookings: list[str] = field(default_factory=list)

    def overlaps(self, other: Access) -> bool:
        """Gelten beide zur selben Zeit?"""
        return self.start < other.end and other.start < self.end


@dataclass(slots=True)
class Plan:
    """Gewünschte Zugänge und der Zustand jeder kommenden Buchung."""

    accesses: dict[str, Access] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    # Jede Buchung einzeln, auch ohne Zugang, zur Anzeige.
    bookings: dict[str, Access] = field(default_factory=dict)


def valid_pin(value: str) -> bool:
    """UniFi Access kennt PINs mit 4 bis 8 Ziffern."""
    return value.isascii() and value.isdigit() and 4 <= len(value) <= 8


def split_name(stay: StayLike) -> tuple[str, str]:
    """Vor- und Nachname des Gastes.

    Sind die Beds24-Felder im Kalender gewählt, gelten sie. Sonst wird der Titel
    vor dem letzten Wort geteilt, wobei Zusätze wie "van der" zum Nachnamen zählen.
    """
    if last := str(stay.data.get("last_name") or "").strip():
        first = str(stay.data.get("first_name") or "").strip()
        return first or last, last if first else stay.booking_id
    words = stay.summary.split()
    if len(words) < 2:
        return stay.summary, stay.booking_id
    split = len(words) - 1
    if words[-1][0].isupper():
        while split > 1 and words[split - 1][0].islower():
            split -= 1
    return " ".join(words[:split]), " ".join(words[split:])


def build_plan(
    stays: Iterable[StayLike],
    assignments: Iterable[Assignment],
    known_pins: Mapping[str, str | None],
    now: datetime,
) -> Plan:
    """Ein Gastnutzer je Buchung, auch über mehrere Wohneinheiten.

    `known_pins` nennt die PIN jedes schon angelegten Zugangs.
    """
    assignments = list(assignments)
    merged: dict[str, Access] = {}
    raw_pins: dict[str, str] = {}
    for stay in sorted(stays, key=lambda s: (s.booking_id, s.unit_id)):
        for assignment in assignments:
            if stay.unit_id not in assignment.units:
                continue
            start = stay.start + assignment.start_offset
            end = stay.end + assignment.end_offset
            if end <= now or start >= end:
                continue
            raw = str(stay.data.get(assignment.pin_key, "")).strip()
            if raw and not valid_pin(raw_pins.get(stay.booking_id, "")):
                raw_pins[stay.booking_id] = raw
            access = merged.get(stay.booking_id)
            if access is None:
                first_name, last_name = split_name(stay)
                merged[stay.booking_id] = Access(
                    key=stay.booking_id,
                    first_name=first_name,
                    last_name=last_name,
                    start=start,
                    end=end,
                    resources=set(assignment.resources),
                    units={stay.unit_id},
                    group=str(stay.data.get(GROUP_KEY) or stay.booking_id),
                    bookings=[stay.booking_id],
                )
                continue
            access.start = min(access.start, start)
            access.end = max(access.end, end)
            access.resources |= assignment.resources
            access.units.add(stay.unit_id)

    plan = Plan(bookings=merged)
    by_pin: dict[str, list[Access]] = {}
    for key, access in merged.items():
        raw = raw_pins.get(key, "")
        if valid_pin(raw):
            access.pin = raw
            plan.states[key] = READY
        else:
            # Eine funktionierende PIN wird nur durch eine gültige ersetzt.
            # Ein leeres Feld soll niemanden aussperren.
            plan.states[key] = PIN_INVALID if raw else PIN_MISSING
        if effective := access.pin or known_pins.get(key):
            by_pin.setdefault(effective, []).append(access)

    for pin, candidates in by_pin.items():
        _assign(plan, pin, _join_groups(candidates, known_pins), known_pins)
    for access in plan.accesses.values():
        # Teile einer Gruppe zeigen den gemeinsamen Zugang.
        plan.bookings.update(dict.fromkeys(access.bookings, access))
    return plan


def _join_groups(
    candidates: list[Access], known_pins: Mapping[str, str | None]
) -> list[Access]:
    """Fasst gleichzeitige Teile einer Gruppenbuchung zusammen."""
    joined: list[Access] = []
    # Schon angelegte zuerst, damit ihr Gastnutzer bestehen bleibt.
    for access in sorted(candidates, key=lambda a: (a.key not in known_pins, a.key)):
        for other in joined:
            if (
                other.group == access.group
                and abs(other.start - access.start) <= GROUP_TOLERANCE
                and abs(other.end - access.end) <= GROUP_TOLERANCE
            ):
                other.start = min(other.start, access.start)
                other.end = max(other.end, access.end)
                other.resources |= access.resources
                other.units |= access.units
                other.bookings += access.bookings
                other.pin = other.pin or access.pin
                break
        else:
            joined.append(access)
    return joined


def _assign(
    plan: Plan,
    pin: str,
    candidates: list[Access],
    known_pins: Mapping[str, str | None],
) -> None:
    """Gibt eine PIN genau einem Zugang; UniFi Access kann sie nicht teilen."""
    candidates.sort(key=lambda a: (a.start, a.key))
    winner = candidates[0]
    # Wer die PIN schon hat, behält sie, wenn beide gleichzeitig da wären.
    if known_pins.get(winner.key) != pin:
        for access in candidates[1:]:
            if known_pins.get(access.key) == pin and access.overlaps(winner):
                winner = access
                break
    for access in candidates:
        if access is winner:
            plan.accesses[access.key] = access
            continue
        state = PIN_CONFLICT if access.overlaps(winner) else WAITING
        for booking_id in access.bookings:
            plan.states[booking_id] = state
        if known_pins.get(access.key) not in (None, pin):
            # Bis die neue PIN frei ist, gilt die alte weiter.
            access.pin = None
            plan.accesses[access.key] = access
