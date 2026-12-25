"""Zeigt angelegte Zugänge und den letzten Abgleich."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SHOWN_ACCESSES
from .entity import BookingAccessEntity
from .manager import BookingAccessEntry, Manager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingAccessEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt die Sensoren an."""
    async_add_entities(
        [
            AccessCountSensor(entry.runtime_data, "accesses"),
            LastSyncSensor(entry.runtime_data, "last_sync"),
            PendingSensor(entry.runtime_data, "pending_changes"),
            *(
                UpcomingSensor(entry.runtime_data, index)
                for index in range(SHOWN_ACCESSES)
            ),
        ]
    )


class AccessCountSensor(BookingAccessEntity, SensorEntity):
    """Zahl der Gastnutzer, die dieses Modul in UniFi Access verwaltet."""

    _unrecorded_attributes = frozenset({"bookings"})

    @property
    def native_value(self) -> int:
        """Angelegte Gastnutzer."""
        return len(self.manager.records)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Zustand je Buchungsnummer, ohne Namen und PIN."""
        return {
            "bookings": {
                booking_id: state["state"]
                for booking_id, state in sorted(self.manager.states.items())
            },
            "dry_run": self.manager.dry_run,
            "pending_deletes": self.manager.pending_deletes,
        }


class LastSyncSensor(BookingAccessEntity, SensorEntity):
    """Zeitpunkt des letzten erfolgreichen Abgleichs."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Bei einer Störung bleibt der letzte Erfolg stehen."""
        return self.manager.last_sync


class PendingSensor(BookingAccessEntity, SensorEntity):
    """Zahl der Zugänge, die anzulegen, zu ändern oder zu löschen sind."""

    @property
    def native_value(self) -> int | None:
        """Im Testbetrieb der Umfang der Simulation, sonst normalerweise 0."""
        return self.manager.pending_changes if self.manager.last_sync else None


class UpcomingSensor(BookingAccessEntity, SensorEntity):
    """Eine Zeile der Geräteseite: der nächste, übernächste ... Zugang."""

    _attr_entity_category = None
    # Nur Anzeige; der Verlauf wechselnder Buchungen wäre ohne Aussage.
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, manager: Manager, index: int) -> None:
        super().__init__(manager, "upcoming")
        self._index = index
        self._attr_unique_id = f"{manager.entry.entry_id}_upcoming_{index + 1}"
        self._attr_translation_placeholders = {"number": str(index + 1)}

    @property
    def _row(self) -> dict[str, Any] | None:
        rows = self.manager.overview
        return rows[self._index] if self._index < len(rows) else None

    @property
    def native_value(self) -> str | None:
        """Zeitraum, Türen und was damit geschieht."""
        if self.manager.last_sync is None:
            return None
        return self._row["text"] if self._row else "keiner"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Dieselben Angaben einzeln, ohne Namen und PIN."""
        return {k: v for k, v in (self._row or {}).items() if k != "text"}
