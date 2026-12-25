"""Kalender für Beds24-Buchungen."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import DATA_CALENDARS, SIGNAL_UPDATED
from .const import (
    API_DAYS_BACK,
    CONF_DAYS_BACK,
    DEFAULT_DAYS_BACK,
    DOMAIN,
    SUBENTRY_CALENDAR,
)
from .coordinator import Beds24ConfigEntry, Beds24Coordinator
from .models import Booking, build_booking, describe, known_fields


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Beds24ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je Untereintrag einen Kalender an."""
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_CALENDAR:
            async_add_entities(
                [Beds24Calendar(entry.runtime_data, subentry)],
                config_subentry_id=subentry.subentry_id,
            )


class Beds24Calendar(CoordinatorEntity[Beds24Coordinator], CalendarEntity):
    """Ein Kalender über einen oder mehrere Beds24-Räume."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(
        self, coordinator: Beds24Coordinator, subentry: ConfigSubentry
    ) -> None:
        super().__init__(coordinator)
        self._config = subentry.data
        self._attr_unique_id = subentry.subentry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="Beds24",
            entry_type=DeviceEntryType.SERVICE,
        )
        # Für die Anzeige und, davon unabhängig, für andere Module.
        self._shown: list[Booking] = []
        self.bookings: list[Booking] = []
        self._build()

    @property
    def available(self) -> bool:
        """Bei einem Ausfall von Beds24 gilt der letzte bekannte Stand weiter."""
        return True

    @property
    def fields(self) -> dict[str, list[str]]:
        """Schlüssel mit bisher vorgekommenen Werten."""
        return known_fields(self._config, self._shown)

    @property
    def event(self) -> CalendarEvent | None:
        """Laufende oder nächste Buchung."""
        now = dt_util.now()
        booking = next((b for b in self.bookings if b.end > now), None)
        return _to_event(booking) if booking else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Buchungen im angefragten Zeitraum."""
        return [
            _to_event(b)
            for b in self._shown
            if b.start < end_date and b.end > start_date
        ]

    async def async_added_to_hass(self) -> None:
        """Meldet den Kalender bei der Schnittstelle an."""
        await super().async_added_to_hass()
        self.hass.data.setdefault(DATA_CALENDARS, {})[self.entity_id] = self
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    async def async_will_remove_from_hass(self) -> None:
        """Meldet den Kalender wieder ab."""
        self.hass.data[DATA_CALENDARS].pop(self.entity_id, None)
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._build()
        super()._handle_coordinator_update()

    def _build(self) -> None:
        raw_bookings = self.coordinator.data
        bookings = (
            build_booking(
                raw,
                self._config,
                self.coordinator.properties.get(str(raw.get("propertyId")), {}),
                raw_bookings.get(str(raw.get("masterId"))),
                dt_util.get_default_time_zone(),
            )
            for raw in raw_bookings.values()
        )
        known = sorted((b for b in bookings if b), key=lambda b: (b.start, b.id))
        now = dt_util.now()
        days_back = self._config.get(CONF_DAYS_BACK, DEFAULT_DAYS_BACK)
        self._shown = [b for b in known if b.end > now - timedelta(days=days_back)]
        self.bookings = [
            b for b in known if b.end > now - timedelta(days=API_DAYS_BACK)
        ]


def _to_event(booking: Booking) -> CalendarEvent:
    return CalendarEvent(
        start=booking.start,
        end=booking.end,
        summary=booking.summary,
        description=describe(booking),
        uid=booking.id,
    )
