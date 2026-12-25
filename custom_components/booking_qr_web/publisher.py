"""Hält Webspace und Info-Codes auf dem Stand der Türzugänge."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
import logging
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.beds24_calendar.api import (
    InfoCodeError,
    async_get_info_code,
    async_refresh,
    async_set_info_code,
)
from custom_components.booking_access import api as access_api
from custom_components.booking_control.api import async_get_stays

from .check import new_name
from .const import (
    CONF_FOLDER,
    CONF_INFO_CODE,
    CONF_RETRIES,
    CONF_RETRY_MINUTES,
    CONF_URL_PREFIX,
    DOMAIN,
    TICK,
)
from .ftp import Delete, Upload, Webspace, WebspaceError
from .notifier import Notifier, Problem

_LOGGER = logging.getLogger(__name__)

UPLOAD = "upload"
INFO = "info"
DELETE = "delete"

ISSUES = ("failed", "old_server", "url_not_secret")
OWN_URL = re.compile(r"/[0-9a-f]{64}\.png$")

type BookingQrWebEntry = ConfigEntry[Publisher]
type Record = dict[str, Any]


class Publisher:
    """Ein Bild je Buchung auf dem Webspace, dazu die Adresse als Info-Code.

    `files` sind die gewünschten Bilder, `trash` die zu löschenden. Beides wird
    vor jedem Schritt gespeichert, damit nach einem Absturz kein Bild vergessen
    auf dem Webspace bleibt.
    """

    def __init__(self, hass: HomeAssistant, entry: BookingQrWebEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.space = Webspace(hass, entry.data)
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.files: dict[str, Record] = {}
        self.trash: list[Record] = []
        self.ready = False
        self._place = [self.space.server, entry.data[CONF_FOLDER]]
        self._notifier = Notifier(hass, entry.options)
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True
        )
        self._lock = asyncio.Lock()
        self._stopped = False
        # Fehlversuche des laufenden Abgleichs, gesammelt für das Protokoll.
        self._failed: list[Problem] = []
        self._debouncer: Debouncer[Any] | None = None

    # Lebenslauf

    async def async_load(self) -> None:
        """Lädt die Liste der Bilder."""
        if stored := await self._store.async_load():
            self.files = stored["files"]
            self.trash = stored["trash"]
            self._notifier.last = stored["notified"]

    async def _save(self) -> None:
        await self._store.async_save(
            {
                "files": self.files,
                "trash": self.trash,
                "notified": self._notifier.last,
            }
        )

    @callback
    def async_start_when_ready(self) -> None:
        """Beginnt nach dem Start, vorher ist der Buchungsstand unvollständig."""
        self._debouncer = Debouncer(
            self.hass,
            _LOGGER,
            cooldown=5,
            immediate=False,
            function=self.async_sync,
            background=True,
        )
        self.entry.async_on_unload(self._debouncer.async_shutdown)
        self.entry.async_on_unload(async_at_started(self.hass, self._async_start))

    @callback
    def _async_start(self, hass: HomeAssistant) -> None:
        assert self._debouncer is not None
        schedule = self._debouncer.async_schedule_call
        self.entry.async_on_unload(access_api.async_subscribe(hass, schedule))
        self.entry.async_on_unload(
            async_track_time_interval(
                hass, self._async_tick, TICK, cancel_on_shutdown=True
            )
        )
        schedule()

    async def _async_tick(self, _: datetime) -> None:
        # Läuft noch ein Abgleich, etwa bei einem trägen Server, nicht anstauen.
        if not self._lock.locked():
            await self.async_sync()

    async def async_stop(self) -> None:
        """Wartet auf einen laufenden Abgleich, damit sein Stand gesichert ist."""
        self._stopped = True
        async with self._lock:
            pass

    async def async_clear_webspace(self) -> int:
        """Löscht alle Bilder und beendet den Abgleich. Liefert, was übrig blieb."""
        await self.async_stop()
        for booking_id in list(self.files):
            self._discard(booking_id)
        await self._save()
        await self._delete_trash(force=True)
        await self._save()
        return len(self.trash)

    async def async_remove(self) -> None:
        """Räumt beim Entfernen des Eintrags auf."""
        if left := await self.async_clear_webspace():
            _LOGGER.warning(
                "%s QR-Codes liegen noch im Ordner %s auf dem Webspace. "
                "Bitte von Hand löschen",
                left,
                self._place[1] or "/",
            )
        await self._store.async_remove()
        for issue in ISSUES:
            ir.async_delete_issue(self.hass, DOMAIN, f"{issue}_{self.entry.entry_id}")

    @callback
    def async_subscribe(self, action: Callable[[], None]) -> CALLBACK_TYPE:
        """Ruft `action` nach jedem Abgleich auf."""
        return async_dispatcher_connect(self.hass, self.signal, action)

    # Abgleich

    async def async_renew(self) -> str | None:
        """Lädt alles neu hoch und prüft alle Info-Codes, ohne Wartezeiten.

        Liefert eine Beschreibung der verbliebenen Fehler.
        """
        async with self._lock:
            for record in self.files.values():
                record["version"] = record["written"] = None
        await self.async_sync(force=True)
        failures = self.problems(all_attempts=True)
        return self._notifier.text(failures) if failures else None

    async def async_sync(self, *, force: bool = False) -> None:
        """Ein Abgleich. Ohne Änderungen und fällige Fehler geschieht nichts."""
        async with self._lock:
            if self._stopped:
                return
            before = repr((self.files, self.trash, self._notifier.last))
            accesses = access_api.async_get_accesses(self.hass)
            self._update_files(accesses)
            await self._upload(accesses or {}, force)
            self._confirm_info_codes()
            if await self._write_info_codes(force):
                await async_refresh(self.hass)
                self._confirm_info_codes()
            await self._delete_trash(force=force)
            if self._failed:
                _LOGGER.warning("%s", self._notifier.text(self._failed))
                self._failed = []
            problems = self.problems()
            await self._notifier.async_notify(problems)
            self._report(problems)
            if before != repr((self.files, self.trash, self._notifier.last)):
                await self._save()
            self.ready = True
            async_dispatcher_send(self.hass, self.signal)

    def _update_files(self, accesses: dict[str, access_api.AccessInfo] | None) -> None:
        """Übernimmt neue Zugänge und sortiert beendete aus."""
        now = dt_util.utcnow().timestamp()
        for booking_id, access in (accesses or {}).items():
            end = access.end.timestamp() if access.end else None
            if record := self.files.get(booking_id):
                record["end"] = end or record["end"]
            elif access.qr_saved and end and end > now:
                self.files[booking_id] = _new_record(end)
        for booking_id, record in list(self.files.items()):
            # Ist der Stand unbekannt, zählt nur die Zeit.
            if record["end"] <= now or (
                accesses is not None and booking_id not in accesses
            ):
                self._discard(booking_id)
            elif record["place"] not in (None, self._place):
                # Anderer Ordner oder Server: dort neu anlegen, hier löschen.
                self._discard(booking_id)
                self.files[booking_id] = _new_record(record["end"])
        self.trash = [
            item
            for item in self.trash
            if item["place"][0] == self.space.server or item["end"] > now
        ]

    def _discard(self, booking_id: str) -> None:
        record = self.files.pop(booking_id)
        # Ohne Ort gab es noch keinen Versuch, etwas hochzuladen.
        if record["place"]:
            self.trash.append(
                {
                    "booking_id": booking_id,
                    "name": record["name"],
                    "place": record["place"],
                    "end": record["end"],
                    "fail": None,
                }
            )

    async def _upload(
        self, accesses: dict[str, access_api.AccessInfo], force: bool
    ) -> None:
        jobs: list[tuple[str, Record, str, Upload]] = []
        for booking_id, record in self.files.items():
            access = accesses.get(booking_id)
            if (
                access is None
                or access.qr_saved in (None, record["version"])
                or not self._due(record["fail"].get(UPLOAD), force)
            ):
                continue
            content = await access_api.async_get_qr_code(self.hass, booking_id)
            if content is None:
                continue
            # Derselbe Name bei neuem Code: Adressen in alten Mails gelten weiter.
            record["place"] = list(self._place)
            jobs.append(
                (
                    booking_id,
                    record,
                    access.qr_saved,
                    Upload(self._place[1], record["name"], content),
                )
            )
        if not jobs:
            return
        await self._save()
        results = await self.space.async_run(job[3] for job in jobs)
        for (booking_id, record, version, _), error in zip(jobs, results, strict=True):
            self._result(record["fail"], UPLOAD, error, booking_id)
            if error is None:
                record["version"] = version
                record["online"] = True

    def _wanted_info(self, record: Record) -> list[str]:
        options = self.entry.options
        return [options[CONF_INFO_CODE], options[CONF_URL_PREFIX] + record["name"]]

    def _confirm_info_codes(self) -> None:
        """Vergleicht geschriebene Info-Codes mit dem, was Beds24 liefert.

        Eine Erfolgsmeldung von Beds24 allein genügt nicht als Beleg.
        """
        for booking_id, record in self.files.items():
            if (written := record["written"]) is None:
                continue
            state = async_get_info_code(self.hass, booking_id, written[0])
            # Ältere Versionen haben den Zeitpunkt nicht gespeichert.
            if state is None or state.read_at.timestamp() < record.get(
                "written_at", 0
            ):
                continue
            if state.text == written[1]:
                record["confirmed"] = True
                self._result(record["fail"], INFO, None, booking_id)
                continue
            record["written"] = None
            if record.pop("confirmed", False):
                # Stand schon einmal dort, also von Hand entfernt: neu schreiben.
                continue
            found = "ein anderer Text" if state.text else "nichts"
            self._result(
                record["fail"],
                INFO,
                InfoCodeError(
                    "Beds24 hat den Info-Code angenommen, "
                    f"danach steht dort aber {found}"
                ),
                booking_id,
            )

    async def _write_info_codes(self, force: bool) -> bool:
        """Schreibt fehlende Info-Codes. Liefert, ob Beds24 etwas angenommen hat."""
        accepted = False
        for booking_id, record in self.files.items():
            if self._stopped:
                break
            wanted = self._wanted_info(record)
            if (
                not record["online"]
                or record["written"] == wanted
                or not self._due(record["fail"].get(INFO), force)
            ):
                continue
            try:
                await async_set_info_code(
                    self.hass, booking_id, *wanted, may_replace=_may_replace
                )
            except InfoCodeError as err:
                self._result(record["fail"], INFO, err, booking_id)
                continue
            # Ein früherer Fehler gilt erst als behoben, wenn der Eintrag da ist.
            record["written"] = wanted
            record["written_at"] = dt_util.utcnow().timestamp()
            record.pop("confirmed", None)
            accepted = True
        return accepted

    async def _delete_trash(self, *, force: bool) -> None:
        items = [
            item
            for item in self.trash
            if item["place"][0] == self.space.server and self._due(item["fail"], force)
        ]
        if not items:
            return
        # Vor dem Löschen sichern: Ein Absturz darf den Auftrag nicht verlieren.
        await self._save()
        results = await self.space.async_run(
            Delete(item["place"][1], item["name"]) for item in items
        )
        for item, error in zip(items, results, strict=True):
            fails = {DELETE: item["fail"]} if item["fail"] else {}
            self._result(fails, DELETE, error, item["booking_id"])
            item["fail"] = fails.get(DELETE)
        done = [
            id(item) for item, error in zip(items, results, strict=True) if not error
        ]
        self.trash = [item for item in self.trash if id(item) not in done]

    # Fehler

    def _due(self, fail: Record | None, force: bool) -> bool:
        return force or fail is None or fail["next"] <= dt_util.utcnow().timestamp()

    def _result(
        self,
        fails: Record,
        step: str,
        error: WebspaceError | InfoCodeError | None,
        booking_id: str,
    ) -> None:
        if error is None:
            fails.pop(step, None)
            return
        now = dt_util.utcnow()
        old = fails.get(step)
        wait = timedelta(minutes=self.entry.options[CONF_RETRY_MINUTES])
        fails[step] = {
            "since": old["since"] if old else now.timestamp(),
            "count": old["count"] + 1 if old else 1,
            "next": (now + wait).timestamp(),
            "error": str(error),
        }
        self._failed.append(Problem(step, booking_id, str(error), fails[step]["since"]))

    def problems(self, *, all_attempts: bool = False) -> list[Problem]:
        """Fehler, die alle eingestellten Wiederholungen überstanden haben."""
        found: list[tuple[str, str, Record]] = [
            (step, booking_id, fail)
            for booking_id, record in self.files.items()
            for step, fail in record["fail"].items()
        ]
        found += [
            (DELETE, item["booking_id"], item["fail"])
            for item in self.trash
            if item["fail"]
        ]
        return [
            Problem(step, booking_id, fail["error"], fail["since"])
            for step, booking_id, fail in found
            if all_attempts or fail["count"] > self.entry.options[CONF_RETRIES]
        ]

    def _report(self, problems: list[Problem]) -> None:
        found: dict[str, str] = {}
        if problems:
            found["failed"] = self._notifier.text(problems)
        old = [i for i in self.trash if i["place"][0] != self.space.server]
        if old:
            places = sorted({f"{i['place'][0]}, Ordner {i['place'][1]}" for i in old})
            found["old_server"] = f"{len(old)} ({'; '.join(places)})"
        if keys := _open_keys(async_get_stays(self.hass) or []):
            found["url_not_secret"] = ", ".join(sorted(keys))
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


def _new_record(end: float) -> Record:
    return {
        "name": new_name(),
        "end": end,
        # [Server, Ordner] des ersten Versuchs.
        "place": None,
        # Stand des hochgeladenen Bildes.
        "version": None,
        "online": False,
        # [Info-Code, Adresse], wie zuletzt in Beds24 geschrieben.
        "written": None,
        "fail": {},
    }


def _may_replace(text: str) -> bool:
    """Nur leere Texte und eigene Adressen, etwa aus einer früheren Einrichtung."""
    return not text or OWN_URL.search(text) is not None


def _open_keys(stays: Iterable[Any]) -> set[str]:
    """Schlüssel, unter denen eine Bildadresse offen im Kalender steht."""
    return {
        key
        for stay in stays
        for key, value in stay.public_data.items()
        if isinstance(value, str) and OWN_URL.search(value)
    }
