"""Öffentliche Schnittstelle für andere Integrationen, etwa den Versand an Gäste."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN, SIGNAL_SYNCED

__all__ = [
    "AccessInfo",
    "async_get_accesses",
    "async_get_qr_code",
    "async_subscribe",
]


@dataclass(frozen=True, slots=True)
class AccessInfo:
    """Zugang einer Buchung."""

    end: datetime | None
    # Ändert sich, sobald ein neues Bild gespeichert ist; None ohne Bild.
    qr_saved: str | None


@callback
def async_get_accesses(hass: HomeAssistant) -> dict[str, AccessInfo] | None:
    """Zugänge je Buchungsnummer; None heißt: Stand unbekannt, nichts löschen."""
    entries = [
        e for e in hass.config_entries.async_entries(DOMAIN) if not e.disabled_by
    ]
    if not entries:
        return None
    result: dict[str, AccessInfo] = {}
    loaded = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        accesses = entry.runtime_data.accesses() if entry in loaded else None
        if accesses is None:
            return None
        for booking_id, (end, saved) in accesses.items():
            known = result.get(booking_id)
            if known is None or (saved and not known.qr_saved):
                result[booking_id] = AccessInfo(end, saved)
    return result


@callback
def async_subscribe(hass: HomeAssistant, action: Callable[[], None]) -> CALLBACK_TYPE:
    """Ruft `action` nach jedem Abgleich mit UniFi Access auf."""
    return async_dispatcher_connect(hass, SIGNAL_SYNCED, action)


async def async_get_qr_code(hass: HomeAssistant, booking_id: str) -> bytes | None:
    """Der QR-Code einer Buchung als PNG oder None, wenn es keinen gültigen gibt.

    Das Bild öffnet die Türen und ist so geheim wie die PIN: nicht in Zustände,
    Ereignisse oder Ordner schreiben, die über das Netz erreichbar sind. Erst beim
    Senden abrufen, denn nach einer Neuanlage des Gastnutzers gilt ein anderer Code.
    """
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        if content := await entry.runtime_data.async_qr_code(booking_id):
            return content
    return None
