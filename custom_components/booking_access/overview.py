"""Lesbare Beschreibung der Zugänge, ohne Gästenamen und PIN."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.util import dt as dt_util

from .plan import PIN_CONFLICT, PIN_INVALID, PIN_MISSING, READY, WAITING, Access

MAX_STATE = 255

PIN_TEXTS = {
    PIN_MISSING: "fehlt",
    PIN_INVALID: "ungültig, nötig sind 4 bis 8 Ziffern",
    PIN_CONFLICT: "gehört schon zu einer gleichzeitigen Buchung",
    WAITING: "gehört noch zu einer früheren Buchung",
}


def outdated_text(dry_run: bool) -> str:
    """Ein Zugang ohne Buchung."""
    return "würde gelöscht" if dry_run else "wird gelöscht"


def _status(
    state: str, *, has_access: bool, change: str | None, code: str | None, dry_run: bool
) -> str:
    if state == PIN_MISSING:
        text = "PIN fehlt"
    elif state == PIN_INVALID:
        text = "PIN ungültig"
    elif state == PIN_CONFLICT:
        text = "PIN doppelt vergeben"
    elif state == WAITING:
        return "wartet, PIN noch belegt"
    elif state != READY:
        return f"von UniFi Access abgelehnt ({code})"
    else:
        verb = "würde" if dry_run else "wird"
        return {
            "create": f"{verb} angelegt",
            "update": f"{verb} geändert",
            None: "angelegt",
        }[change]
    return f"{text}, bisherige gilt weiter" if has_access else f"{text}, kein Zugang"


def describe(
    booking_id: str,
    access: Access,
    state: str,
    *,
    has_access: bool,
    change: str | None,
    code: str | None,
    dry_run: bool,
    units: Mapping[str, str],
    doors: Mapping[str, str] | None,
    has_qr: bool,
) -> dict[str, Any]:
    """Eine Buchung mit Zeitraum, Türen und dem, was damit geschieht."""
    start, end = dt_util.as_local(access.start), dt_util.as_local(access.end)

    def door(resource: str) -> str:
        if doors is None:
            return resource
        return doors.get(resource, f"nicht mehr vorhanden ({resource})")

    names = sorted(door(resource) for resource in access.resources)
    status = _status(
        state, has_access=has_access, change=change, code=code, dry_run=dry_run
    )
    text = f"{start:%d.%m. %H:%M} bis {end:%d.%m. %H:%M}: {status} · {', '.join(names)}"
    row: dict[str, Any] = {
        "booking_id": booking_id,
        "status": status,
        "start": f"{start:%d.%m.%Y %H:%M}",
        "end": f"{end:%d.%m.%Y %H:%M}",
        "units": sorted(units.get(unit, unit) for unit in access.units),
        "doors": names,
        "pin": PIN_TEXTS.get(state, "vorhanden"),
        "qr_code": "vorhanden" if has_qr else "noch keiner",
    }
    if others := sorted(set(access.bookings) - {booking_id}):
        row["shared_with"] = others
    row["text"] = text if len(text) <= MAX_STATE else f"{text[: MAX_STATE - 1]}…"
    return row
