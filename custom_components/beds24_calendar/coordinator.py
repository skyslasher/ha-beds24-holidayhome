"""Hält den Buchungsstand aktuell und übersteht Ausfälle von Beds24."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SIGNAL_UPDATED, InfoCodeState
from .client import Beds24AuthError, Beds24Client, Beds24Error, Beds24Refused
from .const import (
    API_DAYS_BACK,
    CONF_DAYS_BACK,
    CONF_SCAN_MINUTES,
    DEFAULT_DAYS_BACK,
    DEFAULT_SCAN_MINUTES,
    DOMAIN,
    DROPPED_FIELDS,
)
from .models import latest_info_item

_LOGGER = logging.getLogger(__name__)

PROPERTY_INTERVAL = timedelta(hours=24)
# Höchstens so viele verschwundene Buchungen je Abruf einzeln nachprüfen.
MAX_CHECKS = 10
# So viele abgelehnte Tokenabrufe in Folge gelten noch als vorübergehend.
MAX_REFUSED = 12

type Beds24ConfigEntry = ConfigEntry[Beds24Coordinator]
type Bookings = dict[str, dict[str, Any]]


class Beds24Coordinator(DataUpdateCoordinator[Bookings]):
    """Lädt alle Buchungen eines Kontos; Schlüssel ist die Buchungsnummer."""

    config_entry: Beds24ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: Beds24ConfigEntry, client: Beds24Client
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                minutes=entry.options.get(CONF_SCAN_MINUTES, DEFAULT_SCAN_MINUTES)
            ),
        )
        self.client = client
        self.properties: dict[str, dict[str, Any]] = {}
        self.last_sync: datetime | None = None
        self._properties_loaded: datetime | None = None
        self._refused = 0
        self._write_denied: str | None = None
        # Beginn des letzten erfolgreichen Abrufs seit dem Start.
        self._read_at: datetime | None = None
        # private: Datei ist nur für den Benutzer von Home Assistant lesbar.
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True
        )

    async def async_load_cache(self) -> None:
        """Übernimmt den letzten bekannten Stand."""
        if cached := await self._store.async_load():
            self.data = cached["bookings"]
            self.properties = cached["properties"]
            self.last_sync = dt_util.parse_datetime(cached["last_sync"])

    async def async_remove_cache(self) -> None:
        """Löscht den gespeicherten Stand."""
        await self._store.async_remove()

    async def async_sync_now(self) -> bool:
        """Holt sofort alles neu, auch Räume und Zeiten der Unterkünfte."""
        self._properties_loaded = None
        await self.async_refresh()
        return self.last_update_success

    async def async_set_info_codes(
        self, texts: dict[str, str], code: str, may_replace: Callable[[str], bool]
    ) -> dict[str, str]:
        """Schreibt einen Info-Code in mehrere Buchungen, liefert Fehler je Buchung.

        Der Stand wird vorher frisch gelesen. So entsteht auch dann kein zweiter
        Eintrag, wenn die Antwort auf den letzten Versuch verloren ging. Für alle
        Buchungen zusammen genügen zwei Anfragen, denn Beds24 begrenzt ihre Zahl.
        """
        if self._write_denied:
            return dict.fromkeys(texts, self._write_denied)
        await self.async_refresh()
        if not self.last_update_success:
            return dict.fromkeys(texts, f"Abruf gescheitert, {self.last_exception}")
        errors: dict[str, str] = {}
        items: dict[str, dict[str, Any]] = {}
        for booking_id, text in texts.items():
            if (raw := self.data.get(booking_id)) is None:
                errors[booking_id] = "Beds24 findet die Buchung nicht"
                continue
            items[booking_id] = {"code": code, "text": text}
            if existing := latest_info_item(raw, code):
                found = (existing.get("text") or "").strip()
                if found == text:
                    del items[booking_id]
                elif may_replace(found):
                    items[booking_id]["id"] = existing["id"]
                else:
                    del items[booking_id]
                    errors[booking_id] = (
                        f"Der Info-Code {code} enthält schon einen anderen Text"
                    )
        if not items:
            return errors
        try:
            return errors | await self.client.save_info_items(items)
        except Beds24Refused as err:
            reason = str(err)
        except Beds24AuthError as err:
            # Rechte eines Zugangs ändern sich nie. Weitere Versuche kosten nur
            # Abfragen, bis unter "Neu konfigurieren" ein neuer eingetragen ist.
            self._write_denied = await self._missing_write_scope()
            reason = self._write_denied or str(err)
        except Beds24Error as err:
            reason = str(err)
        # Eine Begründung von Beds24 könnte den geheimen Text wiederholen.
        for item in items.values():
            reason = reason.replace(item["text"], "...")
        return errors | dict.fromkeys(items, reason)

    def info_code(self, booking_id: str, code: str) -> InfoCodeState | None:
        """Der Info-Code nach dem letzten Abruf; None heißt unbekannt."""
        if self._read_at is None or (raw := self.data.get(booking_id)) is None:
            return None
        item = latest_info_item(raw, code)
        text = (item.get("text") or "").strip() if item else ""
        return InfoCodeState(text, self._read_at)

    async def _missing_write_scope(self) -> str | None:
        """Erklärung, falls der Zugang nicht schreiben darf."""
        if self.client.read_only:
            return (
                "Langlebige Token von Beds24 können nur lesen. "
                "Nötig ist ein Invite-Code mit Schreibrecht für Buchungen"
            )
        try:
            scopes = (await self.client.token_details()).get("scopes")
        except Beds24Error:
            return None
        if not scopes or {"write:bookings", "all:bookings"} & set(scopes):
            return None
        return (
            "Dem Beds24-Zugang fehlt das Schreibrecht für Buchungen. "
            f"Vorhanden: {', '.join(sorted(map(str, scopes)))}"
        )

    async def _async_update_data(self) -> Bookings:
        started = dt_util.utcnow()
        try:
            await self._update_properties()
            bookings = await self._fetch_bookings()
        except Beds24Refused as err:
            # Kann eine vorübergehende Sperre sein. Eine Anmeldung zu verlangen
            # hielte den regelmäßigen Abruf an.
            self._refused += 1
            if self._refused >= MAX_REFUSED:
                raise ConfigEntryAuthFailed(str(err)) from err
            raise UpdateFailed(str(err)) from err
        except Beds24AuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except Beds24Error as err:
            raise UpdateFailed(str(err)) from err
        self.last_sync = dt_util.utcnow()
        self._read_at = started
        self._refused = 0
        await self._store.async_save(
            {
                "bookings": bookings,
                "properties": self.properties,
                "last_sync": self.last_sync.isoformat(),
            }
        )
        return bookings

    async def _update_properties(self) -> None:
        now = dt_util.utcnow()
        if (
            self._properties_loaded
            and now - self._properties_loaded < PROPERTY_INTERVAL
        ):
            return
        self.properties = {
            str(item["id"]): {
                "name": item.get("name"),
                "checkInStart": item.get("checkInStart"),
                "checkOutEnd": item.get("checkOutEnd"),
                "rooms": [
                    {
                        "id": room["id"],
                        "name": room.get("name"),
                        "units": [
                            {"id": unit["id"], "name": unit.get("name")}
                            for unit in room.get("units") or []
                        ],
                    }
                    for room in item.get("roomTypes") or []
                ],
            }
            for item in await self.client.properties()
        }
        self._properties_loaded = now

    async def _fetch_bookings(self) -> Bookings:
        shown = [
            int(subentry.data.get(CONF_DAYS_BACK, DEFAULT_DAYS_BACK))
            for subentry in self.config_entry.subentries.values()
        ]
        days_back = max([API_DAYS_BACK, *shown])
        oldest = (dt_util.now() - timedelta(days=days_back)).date().isoformat()
        # Ohne Statusfilter liefert Beds24 alles außer stornierten Buchungen.
        found = _by_id(await self.client.bookings(departureFrom=oldest))

        # Fehlt eine bekannte Buchung, muss Beds24 das ausdrücklich bestätigen.
        # Sonst würde eine lückenhafte Antwort Türzugänge löschen.
        missing = [
            (booking_id, raw)
            for booking_id, raw in (self.data or {}).items()
            if booking_id not in found and (raw.get("departure") or "") > oldest
        ]
        for index, (booking_id, raw) in enumerate(missing):
            if index >= MAX_CHECKS:
                found[booking_id] = raw
                continue
            if await self.client.bookings(id=booking_id, status="cancelled"):
                _LOGGER.debug("Buchung %s wurde storniert", booking_id)
                continue
            current = _by_id(await self.client.bookings(id=booking_id))
            if booking_id in current:
                found[booking_id] = current[booking_id]
            else:
                _LOGGER.debug("Buchung %s wurde gelöscht", booking_id)
        return found

    @callback
    def async_update_listeners(self) -> None:
        """Informiert erst die Kalender, dann andere Integrationen."""
        super().async_update_listeners()
        if self.last_update_success:
            async_dispatcher_send(self.hass, SIGNAL_UPDATED)


def account_device(entry: Beds24ConfigEntry) -> DeviceInfo:
    """Gerät, das für das Beds24-Konto steht."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Beds24",
        entry_type=DeviceEntryType.SERVICE,
    )


def _by_id(items: list[dict[str, Any]]) -> Bookings:
    return {
        str(item["id"]): {k: v for k, v in item.items() if k not in DROPPED_FIELDS}
        for item in items
        if item.get("id") is not None
    }
