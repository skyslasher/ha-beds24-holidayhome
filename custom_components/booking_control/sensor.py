"""Nächste An- und Abreise je Wohneinheit."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import SUBENTRY_UNIT
from .entity import BookingControlEntity
from .manager import BookingControlEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingControlEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je Wohneinheit zwei Zeitsensoren an."""
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_UNIT:
            async_add_entities(
                [
                    NextSensor(entry.runtime_data, subentry, "next_arrival"),
                    NextSensor(entry.runtime_data, subentry, "next_departure"),
                ],
                config_subentry_id=subentry.subentry_id,
            )


class NextSensor(BookingControlEntity, SensorEntity):
    """Zeitpunkt der nächsten An- oder Abreise."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Der früheste Zeitpunkt, der noch bevorsteht."""
        now = dt_util.utcnow()
        arrival = self.translation_key == "next_arrival"
        return min(
            (
                moment
                for stay in self.manager.engine.stays.values()
                if stay.unit_id == self.subentry_id
                and (moment := stay.start if arrival else stay.end) > now
            ),
            default=None,
        )
