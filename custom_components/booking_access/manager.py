"""Gleicht die Gastnutzer in UniFi Access mit den Buchungen ab."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, CONF_VERIFY_SSL
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.beds24_calendar import api as calendars
from custom_components.booking_control import api as control
from custom_components.booking_control.const import (
    CONF_CALENDARS,
    DOMAIN as CONTROL_DOMAIN,
    SUBENTRY_UNIT,
)

from .client import AccessAuthError, AccessClient, AccessError, AccessRejected
from .const import (
    CONF_DRY_RUN,
    CONF_END_OFFSET,
    CONF_PIN_KEY,
    CONF_RESOURCES,
    CONF_START_OFFSET,
    CONF_UNITS,
    DOMAIN,
    MARKER,
    PIN_RETRY,
    PIN_WARNING,
    QR_RETRY,
    SIGNAL_SYNCED,
    SUBENTRY_ASSIGNMENT,
    SYNC_INTERVAL,
)
from .overview import describe, outdated_text
from .plan import (
    PIN_CONFLICT,
    PIN_INVALID,
    PIN_MISSING,
    READY,
    Access,
    Assignment,
    Plan,
    build_plan,
)
from .qr_store import QrStore

_LOGGER = logging.getLogger(__name__)

ACTIVE = "active"
PLANNED = "planned"
REJECTED = "rejected"

# Stand des QR-Codes in der Liste; None heißt: noch nicht zugewiesen.
QR_CHECK = "check"
QR_FETCH = "fetch"
QR_SAVED = "saved"

ISSUES = (
    PIN_MISSING,
    PIN_INVALID,
    PIN_CONFLICT,
    REJECTED,
    "unit_missing",
    "pin_not_secret",
    "qr_failed",
    "dry_run",
)

type BookingAccessEntry = ConfigEntry[Manager]
type Record = dict[str, Any]


def create_client(hass: HomeAssistant, data: dict[str, Any]) -> AccessClient:
    """Verbindung mit den Daten des Eintrags."""
    return AccessClient(
        async_get_clientsession(hass, verify_ssl=data[CONF_VERIFY_SSL]),
        data[CONF_HOST],
        int(data[CONF_PORT]),
        data[CONF_TOKEN],
    )


def units(hass: HomeAssistant) -> dict[str, tuple[str, list[str]]]:
    """Wohneinheiten der Buchungssteuerung: {ID: (Name, Kalender)}."""
    return {
        subentry.subentry_id: (subentry.title, list(subentry.data[CONF_CALENDARS]))
        for entry in hass.config_entries.async_entries(CONTROL_DOMAIN)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_UNIT
    }


class Manager:
    """Hält UniFi Access auf dem Stand der Buchungen.

    Jeder Abgleich vergleicht den ganzen Bestand. Ein Ausfall von Home Assistant
    oder UniFi Access heilt sich dadurch beim nächsten Lauf.
    """

    def __init__(self, hass: HomeAssistant, entry: BookingAccessEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.client = create_client(hass, dict(entry.data))
        self.dry_run: bool = entry.options.get(CONF_DRY_RUN, True)
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.last_sync: datetime | None = None
        self.error: str | None = None
        self.states: dict[str, dict[str, Any]] = {}
        self.pending_deletes = 0
        # Lesbarer Stand je Buchung für Geräteseite und Aktion.
        self.overview: list[dict[str, Any]] = []
        self.pending_changes = 0
        self._qr = QrStore(hass, entry.entry_id)
        self._qr_error: str | None = None
        self._qr_retry: dict[str | None, datetime] = {}
        self._door_names: dict[str, str] = {}
        self._doors_loaded: datetime | None = None
        self.records: dict[str, Record] = {}
        self._assignments = [
            Assignment(
                units=frozenset(subentry.data[CONF_UNITS]),
                resources=frozenset(subentry.data[CONF_RESOURCES]),
                pin_key=subentry.data[CONF_PIN_KEY],
                start_offset=timedelta(minutes=subentry.data.get(CONF_START_OFFSET, 0)),
                end_offset=timedelta(minutes=subentry.data.get(CONF_END_OFFSET, 0)),
            )
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_ASSIGNMENT
        ]
        self._store: Store[dict[str, Record]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True
        )
        self._lock = asyncio.Lock()
        self._synced_plan: Plan | None = None
        self._debouncer: Debouncer[Any] | None = None

    @property
    def problem(self) -> bool:
        """Braucht etwas Aufmerksamkeit?"""
        return self.error is not None or any(
            state["state"] in (PIN_INVALID, PIN_CONFLICT, REJECTED)
            or (state["state"] == PIN_MISSING and state["soon"])
            for state in self.states.values()
        )

    # Lebenslauf

    async def async_load(self) -> None:
        """Lädt die Liste der angelegten Gastnutzer."""
        self.records = await self._store.async_load() or {}

    async def async_remove_store(self) -> None:
        """Löscht Liste und QR-Codes. Die Gastnutzer selbst bleiben bestehen."""
        await self._store.async_remove()
        await self._qr.async_remove()

    @callback
    def async_start_when_ready(self) -> None:
        """Beginnt nach dem Start, vorher ist der Buchungsstand unvollständig."""
        self._debouncer = Debouncer(
            self.hass,
            _LOGGER,
            cooldown=5,
            immediate=False,
            function=self._async_on_change,
            background=True,
        )
        self.entry.async_on_unload(self._debouncer.async_shutdown)
        self.entry.async_on_unload(async_at_started(self.hass, self._async_start))

    @callback
    def _async_start(self, hass: HomeAssistant) -> None:
        self.entry.async_on_unload(control.async_subscribe(hass, self._async_changed))
        self.entry.async_on_unload(
            async_track_time_interval(
                hass, self._async_interval, SYNC_INTERVAL, cancel_on_shutdown=True
            )
        )
        self._async_changed()

    @callback
    def _async_changed(self) -> None:
        assert self._debouncer is not None
        self._debouncer.async_schedule_call()

    async def _async_on_change(self) -> None:
        """Buchungen gemeldet: nur handeln, wenn sich am Ziel etwas ändert."""
        stays = control.async_get_stays(self.hass)
        if (
            stays is not None
            and self.error is None
            and self._plan(stays) == self._synced_plan
        ):
            return
        await self.async_sync()

    async def _async_interval(self, _: datetime) -> None:
        await self.async_sync()

    @callback
    def async_subscribe(self, action: Callable[[], None]) -> CALLBACK_TYPE:
        """Ruft `action` nach jedem Abgleich auf."""
        return async_dispatcher_connect(self.hass, self.signal, action)

    # Abgleich

    def _plan(self, stays: list[control.Stay]) -> Plan:
        return build_plan(
            stays,
            self._assignments,
            {key: record["pin"] for key, record in self.records.items()},
            dt_util.utcnow(),
        )

    async def async_sync(self) -> None:
        """Ein vollständiger Abgleich."""
        async with self._lock:
            try:
                await self._sync()
            except AccessAuthError as err:
                self.error = str(err)
                _LOGGER.warning("UniFi Access lehnt das Token ab: %s", err)
                self.entry.async_start_reauth(self.hass)
            except AccessError as err:
                if self.error is None:
                    _LOGGER.warning("UniFi Access antwortet nicht: %s", err)
                self.error = str(err)
            except AccessRejected as err:
                self.error = err.code
                _LOGGER.warning("UniFi Access lehnt den Abgleich ab: %s", err.code)
            async_dispatcher_send(self.hass, self.signal)
            async_dispatcher_send(self.hass, SIGNAL_SYNCED)

    async def _sync(self) -> None:
        stays = control.async_get_stays(self.hass)
        if stays is None:
            # Stand unbekannt: nichts anfassen, bestehende Zugänge gelten weiter.
            self.error = "bookings_unknown"
            return
        plan = self._plan(stays)
        await self._load_door_names()
        remote = await self._read_remote()
        # Übernommene Gastnutzer verändern, was der Plan als bekannt ansieht.
        plan = self._plan(stays)

        now = dt_util.utcnow()
        self.states = {
            booking_id: {
                "state": state,
                "soon": plan.bookings[booking_id].start - now <= PIN_WARNING,
            }
            for booking_id, state in plan.states.items()
        }
        deletes = self._outdated(plan, now)
        self.pending_deletes = len(deletes) if self.dry_run else 0
        if self.dry_run:
            self._mark_planned(plan)
        else:
            await self._apply(plan, remote, deletes)
            # Erst danach: PINs sind wichtiger und dürfen nicht darauf warten.
            await self._sync_qr(plan)
        self._report(stays)
        self.error = None
        self.last_sync = now = dt_util.utcnow()
        self._synced_plan = plan = self._plan(stays)
        self.overview = self._describe(plan)
        self.pending_changes = sum(
            _change(access, self.records.get(access.key)) is not None
            for access in plan.accesses.values()
        ) + len(self._outdated(plan, now))

    async def _load_door_names(self) -> None:
        """Namen nur zur Anzeige. Ihr Fehlen darf den Abgleich nicht stören."""
        now = dt_util.utcnow()
        wanted = {r for assignment in self._assignments for r in assignment.resources}
        if (
            self._doors_loaded
            and now - self._doors_loaded < timedelta(hours=1)
            and wanted <= self._door_names.keys()
        ):
            return
        try:
            self._door_names = await self.client.resources()
            self._doors_loaded = now
        except (AccessError, AccessRejected) as err:
            _LOGGER.debug("Türnamen nicht lesbar: %s", err)

    # Anzeige

    def _describe(self, plan: Plan) -> list[dict[str, Any]]:
        names = {unit_id: name for unit_id, (name, _) in units(self.hass).items()}
        return [
            describe(
                booking_id,
                access,
                self._state(plan, booking_id, access),
                has_access=access.key in self.records,
                change=_change(access, self.records.get(access.key))
                if access.key in plan.accesses
                else None,
                code=self.states.get(booking_id, {}).get("code"),
                dry_run=self.dry_run,
                units=names,
                doors=self._door_names if self._doors_loaded else None,
                has_qr=self._qr_record(access.key) is not None,
            )
            for booking_id, access in sorted(
                plan.bookings.items(), key=lambda item: (item[1].start, item[0])
            )
        ]

    def _state(self, plan: Plan, booking_id: str, access: Access) -> str:
        state = plan.states[booking_id]
        if (
            state == READY
            and self.states.get(booking_id, {}).get("state") == REJECTED
            and _change(access, self.records.get(access.key))
        ):
            return REJECTED
        return state

    def async_check(
        self, booking_id: str | None = None, day: date | None = None
    ) -> dict[str, Any]:
        """Erklärt den Stand, ohne etwas zu ändern oder UniFi Access zu fragen."""
        result: dict[str, Any] = {
            "test_mode": self.dry_run,
            "last_sync": dt_util.as_local(self.last_sync).isoformat(timespec="seconds")
            if self.last_sync
            else None,
        }
        if self.error:
            result["error"] = self.error
        stays = control.async_get_stays(self.hass)
        if stays is None:
            result["hint"] = "Die Buchungssteuerung ist noch nicht bereit."
            return result
        plan = self._plan(stays)

        def selected(number: str, start: datetime, end: datetime) -> bool:
            if booking_id and number != booking_id:
                return False
            return not day or (
                dt_util.as_local(start).date() <= day <= dt_util.as_local(end).date()
            )

        result["bookings"] = [
            row
            for row in self._describe(plan)
            if selected(
                row["booking_id"],
                plan.bookings[row["booking_id"]].start,
                plan.bookings[row["booking_id"]].end,
            )
        ]
        names = units(self.hass)
        assigned = {unit for item in self._assignments for unit in item.units}
        skipped: dict[str, str] = {}
        for stay in stays:
            if stay.booking_id in plan.bookings or not selected(
                stay.booking_id, stay.start, stay.end
            ):
                continue
            if stay.unit_id in assigned:
                skipped[stay.booking_id] = "Der Zeitraum ist vorbei oder leer."
            elif stay.end > dt_util.utcnow():
                unit = names.get(stay.unit_id, (stay.unit_id, []))[0]
                skipped.setdefault(
                    stay.booking_id, f"Für {unit} gibt es keine Türzuordnung."
                )
        if skipped:
            result["without_access"] = skipped
        if day is None:
            removed = {
                key: outdated_text(self.dry_run)
                for key in self._outdated(plan, dt_util.utcnow())
                if booking_id in (None, key)
            }
            if removed:
                result["removed"] = removed
        if booking_id and not (result["bookings"] or skipped or result.get("removed")):
            result["hint"] = (
                "Die Buchungssteuerung kennt diese Buchung nicht. Warum sie fehlt, "
                'zeigt die Aktion "Buchung prüfen" des Beds24-Kalenders.'
            )
        return result

    async def _read_remote(self) -> dict[str, dict[str, Any]]:
        """Liest die eigenen Gastnutzer und gleicht die Liste damit ab."""
        remote: dict[str, dict[str, Any]] = {}
        changed = False
        by_visitor = {r["visitor_id"]: key for key, r in self.records.items()}
        for visitor in await self.client.visitors():
            visitor_id = str(visitor["id"])
            marker = _marker(visitor)
            key = by_visitor.get(visitor_id) or marker
            if key is None:
                continue
            if key not in self.records:
                # Absturz nach dem Anlegen oder Neuinstallation: übernehmen.
                self.records[key] = _new_record(visitor_id)
                # Ein schon verschickter QR-Code soll gültig bleiben.
                self.records[key]["qr"] = QR_CHECK
                changed = True
            elif self.records[key]["visitor_id"] != visitor_id:
                if not self.dry_run:
                    _LOGGER.info("Doppelter Gastnutzer für Buchung %s entfernt", key)
                    await self.client.delete(visitor_id)
                continue
            remote[key] = visitor

        for key, record in list(self.records.items()):
            if key in remote:
                continue
            # Eine lückenhafte Liste soll keinen zweiten Gastnutzer erzeugen.
            visitor = await self.client.visitor(record["visitor_id"])
            if visitor is None:
                del self.records[key]
                changed = True
            else:
                remote[key] = visitor
        if changed:
            await self._save()
        return remote

    def _outdated(self, plan: Plan, now: datetime) -> list[str]:
        """Zugänge, deren Buchung sicher weg oder vorbei ist."""
        existing = units(self.hass)
        blocked = {
            unit_id
            for unit_id, (_, entities) in existing.items()
            if any(
                calendars.async_get_bookings(self.hass, entity_id) is None
                for entity_id in entities
            )
        }
        for assignment in self._assignments:
            blocked |= assignment.units - existing.keys()

        outdated = []
        for key, record in self.records.items():
            if key in plan.accesses:
                continue
            if plan.states.get(key) in (PIN_MISSING, PIN_INVALID):
                continue
            expired = record["end"] is not None and record["end"] <= now.timestamp()
            if key not in plan.states and not expired:
                # Nur löschen, wenn der Stand ihrer Wohneinheiten bekannt ist.
                affected = set(record["units"]) or blocked
                if affected & blocked:
                    continue
            outdated.append(key)
        return outdated

    def _mark_planned(self, plan: Plan) -> None:
        for access in plan.accesses.values():
            record = self.records.get(access.key)
            if record is None or _differs(access, record):
                self._set_state(access, PLANNED)

    async def _apply(
        self, plan: Plan, remote: dict[str, dict[str, Any]], deletes: list[str]
    ) -> None:
        # Erst löschen, damit PINs für andere Buchungen frei werden.
        for key in deletes:
            if await self._guard(None, self._delete(key)):
                _LOGGER.info("Zugang für Buchung %s gelöscht", key)

        wanted = {a.pin: a.key for a in plan.accesses.values() if a.pin}
        for key, record in self.records.items():
            access = plan.accesses.get(key)
            if (
                access
                and access.pin
                and record["pin"]
                and record["pin"] != access.pin
                and wanted.get(record["pin"], key) != key
                # Zwei Buchungen tauschen ihre PINs.
                and await self._guard(
                    access, self.client.clear_pin(record["visitor_id"])
                )
            ):
                record["pin"] = None
                await self._save()

        for access in sorted(plan.accesses.values(), key=lambda a: (a.start, a.key)):
            if await self._guard(
                access, self._apply_access(access, remote.get(access.key))
            ):
                for booking_id in access.bookings:
                    if self.states[booking_id]["state"] == READY:
                        self.states[booking_id]["state"] = ACTIVE

    async def _guard(self, access: Access | None, action: Awaitable[None]) -> bool:
        """Eine abgelehnte Buchung hält die übrigen nicht auf."""
        try:
            await action
        except AccessRejected as err:
            _LOGGER.warning(
                "UniFi Access hat eine Änderung abgelehnt (Buchung %s): %s",
                access.key if access else "beendet",
                err.code,
            )
            if access:
                self._set_state(access, REJECTED, err.code)
            return False
        return True

    def _set_state(self, access: Access, state: str, code: str | None = None) -> None:
        for booking_id in access.bookings:
            self.states[booking_id]["state"] = state
            if code:
                self.states[booking_id]["code"] = code

    async def _delete(self, key: str) -> None:
        await self.client.delete(self.records[key]["visitor_id"])
        del self.records[key]
        await self._save()

    async def _apply_access(
        self, access: Access, visitor: dict[str, Any] | None
    ) -> None:
        record = self.records.get(access.key)
        if record and visitor and _cancelled(visitor):
            await self._delete(access.key)
            record = None

        if record is None:
            fields = _fields(access)
            # Während eines laufenden Aufenthalts angelegt.
            fields["start_time"] = max(
                fields["start_time"], int(dt_util.utcnow().timestamp())
            )
            record = _new_record(await self.client.create(fields))
            _remember(record, access)
            self.records[access.key] = record
            # Sofort sichern: Nach einem Absturz ist der Gastnutzer so bekannt.
            await self._save()
            _LOGGER.info("Zugang für Buchung %s angelegt", access.key)
        else:
            assert visitor is not None
            seen = _view(visitor)
            drifted = record["seen"] is not None and record["seen"] != seen
            if drifted or _differs(access, record, pin=False):
                if drifted and not seen["pin"] and record["seen"]["pin"]:
                    record["pin"] = None
                await self.client.update(record["visitor_id"], _fields(access))
                _remember(record, access)
                record["seen"] = None
                if record.get("qr") == QR_SAVED:
                    record["qr"] = QR_FETCH
                await self._save()
                _LOGGER.info("Zugang für Buchung %s aktualisiert", access.key)
            elif record["seen"] is None:
                record["seen"] = seen
                await self._save()

        if access.pin and access.pin != record["pin"]:
            await self._change_pin(record, access.pin)

    async def _change_pin(self, record: Record, pin: str) -> None:
        now = dt_util.utcnow().timestamp()
        failed = record["failed"]
        if failed and failed["pin"] == pin and now < failed["retry"]:
            raise AccessRejected(failed["code"])
        visitor_id, old = record["visitor_id"], record["pin"]
        try:
            try:
                await self.client.set_pin(visitor_id, pin)
            except AccessRejected:
                # Vielleicht lässt sich eine vorhandene PIN nicht überschreiben.
                await self.client.clear_pin(visitor_id)
                record["pin"] = None
                await self.client.set_pin(visitor_id, pin)
        except AccessRejected as err:
            record["failed"] = {
                "pin": pin,
                "code": err.code,
                "retry": now + PIN_RETRY.total_seconds(),
            }
            if old and record["pin"] is None:
                try:
                    await self.client.set_pin(visitor_id, old)
                    record["pin"] = old
                except AccessRejected:
                    _LOGGER.warning("Die bisherige PIN ließ sich nicht erhalten")
            raise
        else:
            record["pin"] = pin
            record["failed"] = None
        finally:
            # Der gemerkte Zustand in UniFi Access stimmt nicht mehr.
            record["seen"] = None
            await self._save()

    # QR-Codes

    async def _sync_qr(self, plan: Plan) -> None:
        """Holt fehlende QR-Codes. Fehler hier stören die PINs nicht."""
        now = dt_util.utcnow()
        try:
            saved = await self._qr.async_prune(self.records)
        except OSError as err:
            self._qr_error = str(err)
            _LOGGER.warning("Ablage der QR-Codes nicht lesbar: %s", err)
            return
        self._qr_retry = {k: v for k, v in self._qr_retry.items() if v > now}
        if None in self._qr_retry:
            return
        self._qr_error = None
        for key in plan.accesses:
            if (record := self.records.get(key)) is None:
                continue
            state = record.get("qr")
            if state == QR_SAVED and key in saved:
                continue
            if key in self._qr_retry:
                self._qr_error = self._qr_error or record.get("qr_error")
                continue
            try:
                content = await self._load_qr(record, state)
                await self._qr.async_write(key, content)
            except AccessRejected as err:
                self._qr_retry[key] = now + QR_RETRY
                self._qr_error = record["qr_error"] = err.code
                _LOGGER.warning("Kein QR-Code für Buchung %s: %s", key, err.code)
                continue
            except (AccessError, OSError, ValueError) as err:
                # Betrifft alle: fehlendes Recht, alte Version, keine Verbindung.
                self._qr_retry[None] = now + QR_RETRY
                self._qr_error = str(err)
                _LOGGER.warning("QR-Codes nicht abrufbar: %s", err)
                return
            record["qr"] = QR_SAVED
            record["qr_saved"] = dt_util.utcnow().isoformat()
            await self._save()

    async def _load_qr(self, record: Record, state: str | None) -> bytes:
        visitor_id = record["visitor_id"]
        if state == QR_CHECK:
            try:
                return await self.client.download_qr(visitor_id)
            except AccessRejected:
                pass
        if state in (None, QR_CHECK):
            # Nur einmal zuweisen, eine Wiederholung könnte den Code ändern.
            await self.client.assign_qr(visitor_id)
            record["qr"] = QR_FETCH
            await self._save()
        return await self.client.download_qr(visitor_id)

    def _qr_record(self, key: str) -> Record | None:
        record = self.records.get(key)
        return record if record and record.get("qr") == QR_SAVED else None

    def _qr_key(self, booking_id: str) -> str:
        # Teile einer Gruppenbuchung nutzen den gemeinsamen Gastnutzer.
        plan = self._synced_plan
        access = plan.bookings.get(booking_id) if plan else None
        return access.key if access else booking_id

    def qr_saved(self, booking_id: str) -> str | None:
        """Wann der QR-Code gespeichert wurde, None ohne gültigen Code."""
        record = self._qr_record(self._qr_key(booking_id))
        return record["qr_saved"] if record else None

    async def async_qr_code(self, booking_id: str) -> bytes | None:
        """Der gespeicherte QR-Code als PNG."""
        key = self._qr_key(booking_id)
        return await self._qr.async_read(key) if self._qr_record(key) else None

    def accesses(self) -> dict[str, tuple[datetime | None, str | None]] | None:
        """{Buchung: (Ende, QR-Code gespeichert am)}; None heißt unbekannt."""
        plan = self._synced_plan
        if plan is None or self.last_sync is None or self.error is not None:
            return None
        # Auch Zugänge, die mangels Buchungsstand noch nicht gelöscht wurden.
        result: dict[str, tuple[datetime | None, str | None]] = {
            key: (
                dt_util.utc_from_timestamp(record["end"]) if record["end"] else None,
                self.qr_saved(key),
            )
            for key, record in self.records.items()
        }
        for booking_id, access in plan.bookings.items():
            result[booking_id] = (access.end, self.qr_saved(booking_id))
        return result

    async def _save(self) -> None:
        await self._store.async_save(self.records)

    # Meldungen

    def _report(self, stays: list[control.Stay]) -> None:
        found: dict[str, str] = {}
        for issue in (PIN_MISSING, PIN_INVALID, PIN_CONFLICT, REJECTED):
            affected = [
                booking_id + (f" ({state['code']})" if "code" in state else "")
                for booking_id, state in sorted(self.states.items())
                if state["state"] == issue and (issue != PIN_MISSING or state["soon"])
            ]
            if affected:
                found[issue] = ", ".join(affected)

        existing = units(self.hass)
        if missing := [
            subentry.title
            for subentry in self.entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_ASSIGNMENT
            and set(subentry.data[CONF_UNITS]) - existing.keys()
        ]:
            found["unit_missing"] = ", ".join(sorted(missing))
        if open_keys := {
            assignment.pin_key
            for assignment in self._assignments
            for stay in stays
            if stay.unit_id in assignment.units
            and assignment.pin_key in stay.data
            and assignment.pin_key not in stay.secret_keys
        }:
            found["pin_not_secret"] = ", ".join(sorted(open_keys))
        if self.dry_run:
            found["dry_run"] = ""
        elif self._qr_error:
            found["qr_failed"] = self._qr_error

        for issue in ISSUES:
            issue_id = f"{issue}_{self.entry.entry_id}"
            if issue not in found:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=issue,
                translation_placeholders={"items": found[issue]},
            )

    @callback
    def async_clear_issues(self) -> None:
        """Entfernt alle Meldungen des Eintrags."""
        for issue in ISSUES:
            ir.async_delete_issue(self.hass, DOMAIN, f"{issue}_{self.entry.entry_id}")


def _new_record(visitor_id: str) -> Record:
    return {
        "visitor_id": visitor_id,
        "name": None,
        "start": None,
        "end": None,
        "resources": [],
        "units": [],
        "pin": None,
        # So sah der Gastnutzer nach unserer letzten Änderung aus. Weicht er
        # später davon ab, hat ihn jemand in UniFi Access geändert.
        "seen": None,
        "failed": None,
        "qr": None,
    }


def _wanted(access: Access) -> Record:
    return {
        "name": [access.first_name, access.last_name],
        "start": int(access.start.timestamp()),
        "end": int(access.end.timestamp()),
        "resources": sorted(access.resources),
        "units": sorted(access.units),
    }


def _remember(record: Record, access: Access) -> None:
    record.update(_wanted(access))


def _differs(access: Access, record: Record, *, pin: bool = True) -> bool:
    if any(record[key] != value for key, value in _wanted(access).items()):
        return True
    return pin and access.pin is not None and access.pin != record["pin"]


def _change(access: Access, record: Record | None) -> str | None:
    """Was der Abgleich für diesen Zugang tun müsste."""
    if record is None:
        return "create"
    return "update" if _differs(access, record) else None


def _fields(access: Access) -> dict[str, Any]:
    return {
        "first_name": access.first_name,
        "last_name": access.last_name,
        "remarks": f"{MARKER}{access.key}",
        "visit_reason": "Others",
        "start_time": int(access.start.timestamp()),
        "end_time": int(access.end.timestamp()),
        "resources": [
            {"type": kind, "id": resource_id}
            for kind, _, resource_id in (
                resource.partition(":") for resource in sorted(access.resources)
            )
        ],
    }


def _marker(visitor: dict[str, Any]) -> str | None:
    remarks = str(visitor.get("remarks") or "").strip()
    return remarks.removeprefix(MARKER) if remarks.startswith(MARKER) else None


def _view(visitor: dict[str, Any]) -> dict[str, Any]:
    return {
        "start": visitor.get("start_time"),
        "end": visitor.get("end_time"),
        "resources": sorted(
            f"{item.get('type')}:{item.get('id')}"
            for item in visitor.get("resources") or []
        ),
        "pin": bool(visitor.get("pin_code")),
    }


def _cancelled(visitor: dict[str, Any]) -> bool:
    return str(visitor.get("status")).upper() in ("4", "CANCELLED", "CANCELED")
