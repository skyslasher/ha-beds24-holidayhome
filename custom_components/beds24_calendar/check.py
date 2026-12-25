"""Erklärt, warum eine Buchung im Kalender steht oder fehlt."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    CONF_DAYS_BACK,
    CONF_ROOMS,
    DEFAULT_DAYS_BACK,
    STATUS_BLOCKED,
    SUBENTRY_CALENDAR,
)
from .coordinator import Beds24ConfigEntry
from .models import Period, booking_period, room_matches, status_matches

NOTHING_FOUND = (
    "Beds24 liefert dazu keine Buchung. Zeiträume lassen sich in Beds24 auch ohne "
    "Buchung sperren, nämlich als Blackout im Preiskalender. Solche Sperren sind "
    "keine Buchungen und fehlen deshalb hier. Prüfe außerdem, ob der Zugang die "
    "Unterkunft sehen darf."
)


async def async_check(
    entry: Beds24ConfigEntry, booking_id: str | None, day: date | None
) -> dict[str, Any]:
    """Fragt Beds24 frisch ab und prüft jede gefundene Buchung je Kalender."""
    if booking_id:
        base = {"id": booking_id}
    else:
        assert day
        # Ob die Grenzen mitzählen, ist nicht dokumentiert: großzügig abfragen.
        base = {
            "departureFrom": (day - timedelta(days=1)).isoformat(),
            "arrivalTo": (day + timedelta(days=1)).isoformat(),
        }
    client = entry.runtime_data.client
    found: dict[str, dict[str, Any]] = {}
    queries: dict[str, list[str]] = {}
    for name, extra in (
        ("ohne Statusfilter", {}),
        ("nur Blindbuchungen", {"status": STATUS_BLOCKED}),
        ("nur Stornos", {"status": "cancelled"}),
    ):
        for raw in await client.bookings(**base, **extra):
            if day and not (
                (raw.get("arrival") or "")
                <= day.isoformat()
                <= (raw.get("departure") or "")
            ):
                continue
            number = str(raw["id"])
            found[number] = raw
            queries.setdefault(number, []).append(name)

    result: dict[str, Any] = {
        "bookings": [
            _explain(entry, raw, queries[number]) for number, raw in found.items()
        ]
    }
    if not found:
        result["hint"] = NOTHING_FOUND
    return result


def _explain(
    entry: Beds24ConfigEntry, raw: Mapping[str, Any], queries: list[str]
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    synced = str(raw["id"]) in coordinator.data
    calendars = {}
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_CALENDAR:
            continue
        period = _period(entry, raw, subentry.data)
        reasons = _reasons(raw, subentry.data, period)
        if not synced:
            reasons.append("Beim letzten Abgleich nicht in der Liste von Beds24")
        if not reasons and period:
            reasons = [
                f"Wird angezeigt: {period.start:%d.%m.%Y %H:%M} "
                f"bis {period.end:%d.%m.%Y %H:%M}"
            ]
        calendars[subentry.title] = reasons + list(period.notes if period else ())
    # Bewusst ohne Gästedaten, damit sich das Ergebnis weitergeben lässt.
    return {
        "booking_id": raw["id"],
        "status": raw.get("status"),
        "arrival": raw.get("arrival"),
        "departure": raw.get("departure"),
        "room": _room_name(entry, raw),
        "unit_id": raw.get("unitId"),
        "found_by": queries,
        "calendars": calendars,
    }


def _period(
    entry: Beds24ConfigEntry, raw: Mapping[str, Any], config: Mapping[str, Any]
) -> Period | None:
    coordinator = entry.runtime_data
    return booking_period(
        raw,
        config,
        coordinator.properties.get(str(raw.get("propertyId")), {}),
        coordinator.data.get(str(raw.get("masterId"))),
        dt_util.get_default_time_zone(),
    )


def _reasons(
    raw: Mapping[str, Any], config: Mapping[str, Any], period: Period | None
) -> list[str]:
    reasons = []
    if not status_matches(raw, config):
        if raw.get("status") == STATUS_BLOCKED:
            reasons.append('"Blindbuchungen übernehmen" ist ausgeschaltet')
        else:
            reasons.append(f"Status {raw.get('status')} ist nicht ausgewählt")
    if not room_matches(raw, config[CONF_ROOMS]):
        reasons.append("Raum oder Einheit ist nicht ausgewählt")
    days_back = config.get(CONF_DAYS_BACK, DEFAULT_DAYS_BACK)
    if period is None:
        reasons.append("Die Abreise liegt nicht nach der Anreise")
    elif period.end <= _cutoff(days_back):
        reasons.append(f"Die Abreise liegt mehr als {days_back:g} Tage zurück")
    return reasons


def _cutoff(days_back: float) -> datetime:
    return dt_util.now() - timedelta(days=days_back)


def _room_name(entry: Beds24ConfigEntry, raw: Mapping[str, Any]) -> str:
    info = entry.runtime_data.properties.get(str(raw.get("propertyId")), {})
    for room in info.get("rooms", []):
        if room["id"] == raw.get("roomId"):
            return f"{info['name']}: {room['name']}"
    return f"unbekannter Raum {raw.get('roomId')}"
