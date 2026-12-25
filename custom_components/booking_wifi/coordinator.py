"""Gleicht die WLAN-Passwörter mit den Buchungen ab."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_API_KEY, CONF_HOST, CONF_VERIFY_SSL
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.booking_control.api import async_get_stays, async_subscribe

from .client import UnifiClient, WifiAuthError, WifiError, is_supported, passphrase
from .const import (
    CONF_DELAY,
    CONF_SITE_ID,
    CONF_UNITS,
    CONF_WIFI_ID,
    DEFAULT_DELAY,
    DOMAIN,
    FAILURES_BEFORE_ISSUE,
    GRACE,
    SUBENTRY_WIFI,
    UPDATE_INTERVAL,
)
from .rotation import decide, new_password

_LOGGER = logging.getLogger(__name__)

type BookingWifiEntry = ConfigEntry[BookingWifiCoordinator]


@callback
def control_units(hass: HomeAssistant) -> dict[str, str]:
    """Alle Wohneinheiten aus Modul 2 mit Namen."""
    return {
        subentry.subentry_id: subentry.title
        for entry in hass.config_entries.async_entries("booking_control")
        for subentry in entry.subentries.values()
        if subentry.subentry_type == "unit"
    }


@dataclass(slots=True)
class Wifi:
    """Ein WLAN mit seinem gemerkten Zustand."""

    wifi_id: str
    units: list[str]
    delay: timedelta
    ssid: str
    hidden: bool = False
    password: str | None = None
    # Wann sich das angezeigte Passwort zuletzt geändert hat (für das Bild).
    seen_at: datetime | None = None
    # Wann dieses Modul zuletzt gewechselt hat.
    rotated_at: datetime | None = None
    # Vor dem Schreiben gemerkt, damit ein Abbruch kein zweites Passwort erzeugt.
    pending: str | None = None
    users: dict[str, datetime] = field(default_factory=dict)
    failures: int = 0

    def dump(self) -> dict[str, Any]:
        """Für die Ablage auf der Platte."""
        return {
            "ssid": self.ssid,
            "hidden": self.hidden,
            "password": self.password,
            "seen_at": self.seen_at and self.seen_at.isoformat(),
            "rotated_at": self.rotated_at and self.rotated_at.isoformat(),
            "pending": self.pending,
            "users": {key: end.isoformat() for key, end in self.users.items()},
        }

    def load(self, raw: dict[str, Any]) -> None:
        """Gegenstück zu dump."""
        self.ssid = raw["ssid"]
        self.hidden = raw["hidden"]
        self.password = raw["password"]
        self.seen_at = raw["seen_at"] and datetime.fromisoformat(raw["seen_at"])
        self.rotated_at = raw["rotated_at"] and datetime.fromisoformat(
            raw["rotated_at"]
        )
        self.pending = raw["pending"]
        self.users = {k: datetime.fromisoformat(v) for k, v in raw["users"].items()}


class BookingWifiCoordinator(DataUpdateCoordinator[None]):
    """Fragt UniFi regelmäßig ab und wechselt fällige Passwörter."""

    config_entry: BookingWifiEntry

    def __init__(self, hass: HomeAssistant, entry: BookingWifiEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = UnifiClient(
            async_get_clientsession(hass, entry.data[CONF_VERIFY_SSL]),
            entry.data[CONF_HOST],
            entry.data[CONF_API_KEY],
            entry.data[CONF_SITE_ID],
        )
        self.wifis = {
            subentry.subentry_id: self._from_subentry(subentry)
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_WIFI
        }
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}", private=True
        )
        self._lock = asyncio.Lock()
        self._unsub_timer: CALLBACK_TYPE | None = None

    @staticmethod
    def _from_subentry(subentry: ConfigSubentry) -> Wifi:
        return Wifi(
            wifi_id=subentry.data[CONF_WIFI_ID],
            units=subentry.data[CONF_UNITS],
            delay=timedelta(minutes=subentry.data.get(CONF_DELAY, DEFAULT_DELAY)),
            ssid=subentry.title,
        )

    async def async_load(self) -> None:
        """Lädt den letzten Zustand, damit der QR-Code auch ohne UniFi da ist."""
        stored = await self._store.async_load() or {}
        for key, wifi in self.wifis.items():
            if key in stored:
                wifi.load(stored[key])

    async def async_remove_store(self) -> None:
        """Löscht den gespeicherten Zustand."""
        await self._store.async_remove()

    async def _async_save(self) -> None:
        await self._store.async_save({k: w.dump() for k, w in self.wifis.items()})

    @callback
    def async_start_when_ready(self) -> None:
        """Beginnt nach Modul 2, damit der Buchungsstand frisch ist."""
        entry = self.config_entry
        entry.async_on_unload(self._cancel_timer)
        entry.async_on_unload(async_at_started(self.hass, self._async_start))

    async def _async_start(self, hass: HomeAssistant) -> None:
        self.config_entry.async_on_unload(async_subscribe(hass, self._async_check))
        await self.async_refresh()

    # Fälligkeit

    @callback
    def _async_check(self, *_: Any) -> None:
        """Nach jeder Buchungsänderung und zu jedem An- und Abreisezeitpunkt."""
        # Liste statt Generator: jedes WLAN muss seine Gäste vermerken.
        if any([self._due(key) for key in self.wifis]):
            self.config_entry.async_create_task(
                self.hass, self.async_refresh(), "booking_wifi rotate"
            )
        self._schedule()

    def _decide(self, wifi: Wifi):
        stays = async_get_stays(self.hass)
        if stays is None:
            return None
        return decide(
            dt_util.utcnow(),
            stays,
            wifi.units,
            control_units(self.hass),
            wifi.users,
            wifi.delay,
            GRACE,
        )

    def _due(self, key: str) -> bool:
        wifi = self.wifis[key]
        if (decision := self._decide(wifi)) is None:
            return False
        if decision.due:
            return True
        if decision.missed:
            self._issue(key, "rotation_missed")
        if any(wifi.users.get(k) != end for k, end in decision.present.items()):
            wifi.users |= decision.present
            self._store.async_delay_save(
                lambda: {k: w.dump() for k, w in self.wifis.items()}, 1
            )
        return False

    @callback
    def _schedule(self) -> None:
        self._cancel_timer()
        moments = [
            decision.next_check
            for wifi in self.wifis.values()
            if (decision := self._decide(wifi)) and decision.next_check
        ]
        if moments:
            self._unsub_timer = async_track_point_in_utc_time(
                self.hass, self._async_timer, min(moments)
            )

    @callback
    def _async_timer(self, _: datetime) -> None:
        self._unsub_timer = None
        self._async_check()

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None

    # Abgleich mit UniFi

    async def _async_update_data(self) -> None:
        error: WifiError | None = None
        for key, wifi in self.wifis.items():
            async with self._lock:
                due = self._due(key)
                try:
                    if due:
                        await self._rotate(key)
                    else:
                        raw = await self.client.wifi(wifi.wifi_id)
                        if wifi.pending and passphrase(raw) == wifi.pending:
                            # Ein früherer Versuch kam doch an.
                            await self._finish(key, raw)
                        else:
                            self._read(wifi, raw)
                    wifi.failures = 0
                except WifiError as err:
                    error = err
                    wifi.failures += 1
                    if due and wifi.failures >= FAILURES_BEFORE_ISSUE:
                        self._issue(key, "rotation_failed", error=str(err))
        if self.wifis:
            await self._async_save()
        self._schedule()
        if error:
            # Ein Fehler bei einem WLAN darf die Bilder der anderen nicht aufhalten.
            self.async_update_listeners()
        if isinstance(error, WifiAuthError):
            raise ConfigEntryAuthFailed(str(error)) from error
        if error:
            raise UpdateFailed(str(error)) from error

    def _read(self, wifi: Wifi, raw: dict[str, Any]) -> None:
        """Übernimmt Name und Passwort, auch wenn jemand sie in UniFi ändert."""
        password = passphrase(raw) or wifi.password
        shown = (wifi.ssid, wifi.hidden, wifi.password)
        wifi.ssid = raw["name"]
        wifi.hidden = bool(raw.get("hideName"))
        wifi.password = password
        if shown != (wifi.ssid, wifi.hidden, wifi.password) or wifi.seen_at is None:
            wifi.seen_at = dt_util.utcnow()

    async def _rotate(self, key: str) -> None:
        wifi = self.wifis[key]
        raw = await self.client.wifi(wifi.wifi_id)
        if not is_supported(raw):
            raise WifiError("Das WLAN hat kein einzelnes gemeinsames Passwort")
        if wifi.pending is None:
            wifi.pending = new_password(passphrase(raw) or wifi.password)
            await self._async_save()
        password = wifi.pending
        # Gleich, wenn der letzte Versuch ankam und nur die Antwort verloren ging.
        if passphrase(raw) != password:
            await self.client.set_passphrase(raw, password)
            after = await self.client.wifi(wifi.wifi_id)
            if passphrase(after) not in (None, password):
                raise WifiError("UniFi hat das neue Passwort nicht übernommen")
            self._warn_if_changed(raw, after)
            raw = after
        await self._finish(key, raw)

    async def _finish(self, key: str, raw: dict[str, Any]) -> None:
        """Das gemerkte Passwort gilt; ab jetzt kennen es nur die Anwesenden."""
        wifi = self.wifis[key]
        wifi.password = wifi.pending
        self._read(wifi, raw)
        wifi.seen_at = wifi.rotated_at = dt_util.utcnow()
        wifi.pending = None
        decision = self._decide(wifi)
        wifi.users = decision.present if decision else {}
        await self._async_save()
        for kind in ("rotation_missed", "rotation_failed"):
            ir.async_delete_issue(self.hass, DOMAIN, f"{kind}_{key}")
        _LOGGER.info("Neues Passwort für WLAN %s gesetzt", wifi.ssid)

    @staticmethod
    def _warn_if_changed(before: dict[str, Any], after: dict[str, Any]) -> None:
        def flat(raw: dict[str, Any]) -> dict[str, Any]:
            security = dict(raw.get("securityConfiguration") or {})
            security.pop("passphrase", None)
            return {**raw, "securityConfiguration": security}

        one, two = flat(before), flat(after)
        if changed := [k for k in one.keys() | two.keys() if one.get(k) != two.get(k)]:
            _LOGGER.warning(
                "Beim Passwortwechsel haben sich in %s weitere Einstellungen "
                "geändert: %s",
                before["name"],
                ", ".join(sorted(changed)),
            )

    async def async_rotate_now(self, key: str) -> None:
        """Wechselt sofort, auch wenn gerade Gäste da sind."""
        try:
            async with self._lock:
                await self._rotate(key)
                self.wifis[key].failures = 0
        except WifiError as err:
            raise HomeAssistantError(str(err)) from err
        self._schedule()
        self.async_update_listeners()

    @callback
    def _issue(self, key: str, kind: str, **placeholders: str) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"{kind}_{key}",
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=kind,
            translation_placeholders={"wifi": self.wifis[key].ssid, **placeholders},
        )
