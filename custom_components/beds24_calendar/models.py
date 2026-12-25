"""Übersetzt Beds24-Buchungen in Kalendereinträge mit Schlüssel-Wert-Paaren."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
import json
import re
from typing import Any

from homeassistant.util import slugify

from .const import (
    BOOKING_FIELDS,
    CONF_CHECK_IN,
    CONF_CHECK_IN_SOURCE,
    CONF_CHECK_OUT,
    CONF_CHECK_OUT_SOURCE,
    CONF_FIELDS,
    CONF_INCLUDE_BLOCKED,
    CONF_ROOMS,
    CONF_SECRET_KEYS,
    CONF_STATUSES,
    CONF_TITLE_TEMPLATE,
    DEFAULT_CHECK_IN,
    DEFAULT_CHECK_OUT,
    DEFAULT_STATUSES,
    DEFAULT_TITLE,
    STATUS_BLOCKED,
)

INFO_PREFIX = "info:"
INFO_ALL = "info:*"


@dataclass(frozen=True, slots=True)
class Booking:
    """Eine Buchung, wie andere Module sie sehen."""

    id: str
    start: datetime
    end: datetime
    status: str
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    secret_keys: frozenset[str] = frozenset()
    notes: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        """Blindbuchung: Der Zeitraum ist gesperrt, es reist kein Gast an."""
        return self.status == STATUS_BLOCKED

    @property
    def public_data(self) -> dict[str, Any]:
        """Daten ohne geheime Werte."""
        return {k: v for k, v in self.data.items() if k not in self.secret_keys}


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """Zuordnung von einem Beds24-Feld zu einem Schlüssel."""

    key: str | None
    source: str


def parse_field(text: str) -> FieldSpec:
    """Liest `quelle` oder `schlüssel=quelle`; wirft ValueError bei Fehlern."""
    alias, separator, source = text.partition("=")
    if not separator:
        alias, source = "", text
    alias, source = alias.strip(), source.strip()
    if separator and not alias:
        raise ValueError(text)

    if source.lower().startswith(INFO_PREFIX):
        code = source[len(INFO_PREFIX) :].strip()
        if not code or (code == "*" and alias):
            raise ValueError(text)
        if code == "*":
            return FieldSpec(None, INFO_ALL)
        return FieldSpec(_key(alias or code), INFO_PREFIX + code)

    if source not in BOOKING_FIELDS:
        raise ValueError(text)
    return FieldSpec(_key(alias or _snake(source)), source)


def _key(text: str) -> str:
    # slugify liefert "unknown", wenn kein verwertbares Zeichen übrig bleibt.
    if not re.search(r"\w", text):
        raise ValueError(text)
    return slugify(text)


def _snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)


def info_values(raw: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """Info-Codes als {kleingeschriebener Code: (Code, Text)}.

    Kommt ein Code mehrfach vor, gilt wie bei Beds24 der neueste Eintrag.
    """
    items = [i for i in raw.get("infoItems") or [] if i.get("code")]
    items.sort(key=lambda item: item.get("id") or 0)
    return {
        str(i["code"]).strip().casefold(): (str(i["code"]).strip(), i.get("text") or "")
        for i in items
    }


def latest_info_item(raw: Mapping[str, Any], code: str) -> dict[str, Any] | None:
    """Der gültige Eintrag zu einem Info-Code, bei mehreren der neueste."""
    wanted = code.strip().casefold()
    items = [
        item
        for item in raw.get("infoItems") or []
        if str(item.get("code") or "").strip().casefold() == wanted
    ]
    return max(items, key=lambda item: item.get("id") or 0, default=None)


def extract_data(
    raw: Mapping[str, Any], master: Mapping[str, Any] | None, specs: list[FieldSpec]
) -> dict[str, Any]:
    """Sammelt die gewählten Felder; leere Werte entfallen."""
    # Bei Gruppenbuchungen stehen Info-Codes oft nur an der Hauptbuchung.
    info = {**(info_values(master) if master else {}), **info_values(raw)}
    data: dict[str, Any] = {}
    for spec in specs:
        if spec.source == INFO_ALL:
            for code, text in info.values():
                if re.search(r"\w", code):
                    data.setdefault(slugify(code), text)
            continue
        if spec.source.startswith(INFO_PREFIX):
            code = spec.source[len(INFO_PREFIX) :].casefold()
            value = info.get(code, ("", ""))[1]
        else:
            value = raw.get(spec.source)
        if isinstance(value, str):
            value = value.strip()
        if value not in (None, "") and spec.key:
            data[spec.key] = value
    return data


def known_fields(
    config: Mapping[str, Any], bookings: Iterable[Booking]
) -> dict[str, list[str]]:
    """Schlüssel eines Kalenders mit bisher vorgekommenen Werten.

    Geheime Schlüssel sind dabei, ihre Werte nicht.
    """
    secret = {slugify(key) for key in config.get(CONF_SECRET_KEYS, [])}
    specs = [parse_field(text) for text in config.get(CONF_FIELDS, [])]
    values: dict[str, set[str]] = {spec.key: set() for spec in specs if spec.key}
    for booking in bookings:
        for key, value in booking.data.items():
            found = values.setdefault(key, set())
            text = str(value)
            if key not in secret and len(text) <= 60 and "\n" not in text:
                found.add(text)
    return {key: sorted(found) for key, found in values.items()}


def parse_time(value: str | None) -> timedelta | None:
    """`HH:MM` oder `HH:MM:SS` als Abstand zu Mitternacht, `24:00` eingeschlossen."""
    if not value:
        return None
    try:
        hours, minutes = (int(part) for part in value.split(":")[:2])
    except ValueError:
        return None
    if not (0 <= hours <= 24 and 0 <= minutes < 60):
        return None
    return timedelta(hours=hours, minutes=minutes)


def _at(day: str, offset: timedelta, tz: tzinfo) -> datetime:
    # Mit Wanduhrzeit rechnen, damit die Zeitumstellung nichts verschiebt.
    naive = datetime.combine(date.fromisoformat(day[:10]), time.min) + offset
    return naive.replace(tzinfo=tz)


def room_matches(raw: Mapping[str, Any], rooms: list[str]) -> bool:
    """Prüft `Raum` und `Raum:Einheit`."""
    room = str(raw.get("roomId"))
    return room in rooms or f"{room}:{raw.get('unitId')}" in rooms


def status_matches(raw: Mapping[str, Any], config: Mapping[str, Any]) -> bool:
    """Prüft den Status samt der Option für Blindbuchungen."""
    status = raw.get("status")
    if status == STATUS_BLOCKED and config.get(CONF_INCLUDE_BLOCKED):
        return True
    # Bis 0.1.1 stand "black" in der Liste der Status.
    return status in config.get(CONF_STATUSES, DEFAULT_STATUSES)


def parse_guest_time(text: str) -> timedelta | None:
    """Liest eine von Hand eingetragene Uhrzeit.

    Verstanden werden zum Beispiel 11:00, 11.30, 1130, 11, 11 Uhr und 2 pm. Alles
    andere, auch Spannen wie 11-13, gilt als nicht lesbar.
    """
    match = re.fullmatch(
        r"(\d{1,2})(?:[:.h]?(\d{2}))?(?::\d{2})?\s*(uhr|h|am|pm)?",
        text.strip().casefold(),
    )
    if not match:
        return None
    hours, minutes, suffix = int(match[1]), int(match[2] or 0), match[3]
    if suffix in ("am", "pm"):
        if not 1 <= hours <= 12:
            return None
        hours = hours % 12 + (12 if suffix == "pm" else 0)
    if minutes > 59 or hours * 60 + minutes > 24 * 60:
        return None
    return timedelta(hours=hours, minutes=minutes)


@dataclass(frozen=True, slots=True)
class Period:
    """Zeitraum einer Buchung und Hinweise zu nicht lesbaren Uhrzeiten."""

    start: datetime
    end: datetime
    notes: tuple[str, ...] = ()


def booking_period(
    raw: Mapping[str, Any],
    config: Mapping[str, Any],
    property_info: Mapping[str, Any],
    master: Mapping[str, Any] | None,
    tz: tzinfo,
) -> Period | None:
    """An- und Abreise mit Uhrzeit oder None, wenn kein Zeitraum entsteht."""
    notes: list[str] = []

    def time_of_day(label: str, source: str, fixed: str, prop: str, default: str):
        # Reihenfolge: Buchung, Kalender, Unterkunft, Vorgabe.
        if config.get(source):
            spec = FieldSpec("time", parse_field(config[source]).source)
            text = extract_data(raw, master, [spec]).get("time")
            if text is not None:
                if (found := parse_guest_time(str(text))) is not None:
                    return found
                notes.append(f"{label} nicht lesbar: {str(text)[:60]!r}")
        if (found := parse_time(config.get(fixed))) is not None:
            return found
        return parse_time(property_info.get(prop)) or parse_time(default)

    check_in = time_of_day(
        "Anreisezeit",
        CONF_CHECK_IN_SOURCE,
        CONF_CHECK_IN,
        "checkInStart",
        DEFAULT_CHECK_IN,
    )
    check_out = time_of_day(
        "Abreisezeit",
        CONF_CHECK_OUT_SOURCE,
        CONF_CHECK_OUT,
        "checkOutEnd",
        DEFAULT_CHECK_OUT,
    )
    try:
        start = _at(raw["arrival"], check_in, tz)
        end = _at(raw["departure"], check_out, tz)
    except (KeyError, TypeError, ValueError):
        return None
    return Period(start, end, tuple(notes)) if start < end else None


def build_booking(
    raw: Mapping[str, Any],
    config: Mapping[str, Any],
    property_info: Mapping[str, Any],
    master: Mapping[str, Any] | None,
    tz: tzinfo,
) -> Booking | None:
    """Baut den Kalendereintrag oder liefert None, wenn er nicht dazugehört."""
    if not (status_matches(raw, config) and room_matches(raw, config[CONF_ROOMS])):
        return None
    period = booking_period(raw, config, property_info, master, tz)
    if period is None:
        return None

    specs = [parse_field(text) for text in config.get(CONF_FIELDS, [])]
    booking_id = str(raw["id"])
    title = re.sub(
        r"\{(\w+)\}",
        lambda match: str(raw.get(match.group(1)) or ""),
        config.get(CONF_TITLE_TEMPLATE) or DEFAULT_TITLE,
    )
    return Booking(
        id=booking_id,
        start=period.start,
        end=period.end,
        status=raw["status"],
        summary=" ".join(title.split())
        or f"{'Blindbuchung' if raw['status'] == STATUS_BLOCKED else 'Buchung'} {booking_id}",
        data=extract_data(raw, master, specs),
        secret_keys=frozenset(slugify(k) for k in config.get(CONF_SECRET_KEYS, [])),
        notes=period.notes,
    )


def describe(booking: Booking) -> str:
    """Langtext des Kalendereintrags: eine Zeile `schlüssel: wert` je Feld."""
    lines = [f"buchung: {booking.id}", f"status: {booking.status}"]
    lines += [f"hinweis: {note}" for note in booking.notes]
    for key, value in booking.data.items():
        if key in booking.secret_keys:
            value = "(geheim)"
        elif isinstance(value, str) and "\n" in value:
            value = json.dumps(value, ensure_ascii=False)
        lines.append(f"{key}: {value}")
    return "\n".join(lines)
