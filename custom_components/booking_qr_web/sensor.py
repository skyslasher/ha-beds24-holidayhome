"""Zählt die QR-Codes auf dem Webspace."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import QrWebEntity
from .publisher import BookingQrWebEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingQrWebEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt den Zähler an."""
    async_add_entities([PublishedSensor(entry.runtime_data, "published")])


class PublishedSensor(QrWebEntity, SensorEntity):
    """Bereitgestellte QR-Codes. Die Adressen erscheinen bewusst nicht."""

    _unrecorded_attributes = frozenset({"bookings"})

    @property
    def native_value(self) -> int | None:
        """Bilder, die gerade abrufbar sind."""
        if not self.publisher.ready:
            return None
        return sum(record["online"] for record in self.publisher.files.values())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Stand je Buchungsnummer."""
        return {
            "bookings": {
                booking_id: _state(record)
                for booking_id, record in sorted(self.publisher.files.items())
            },
            "waiting_for_deletion": len(self.publisher.trash),
        }


def _state(record: dict[str, Any]) -> str:
    """Stand einer Buchung samt Grund des letzten Fehlers."""
    fail = record["fail"].get("upload") or record["fail"].get("info")
    reason = f": {fail['error']}" if fail else ""
    if not record["online"]:
        return f"noch nicht hochgeladen{reason}"
    if fail or not record["written"]:
        return f"Adresse fehlt noch in Beds24{reason}"
    return "fertig" if record.get("confirmed") else "Adresse wird in Beds24 geprüft"
