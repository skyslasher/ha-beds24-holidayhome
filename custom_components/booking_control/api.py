"""Öffentliche Schnittstelle für eigene Integrationen (Türzugang, WLAN ...).

Muster für Zielsysteme mit eigenem Bestand: beim Start, bei jedem Aufruf von
`async_subscribe` und zusätzlich regelmäßig `async_get_stays` holen und das
Zielsystem daran angleichen. Ereignisse allein genügen nicht, weil das Ziel
gerade nicht erreichbar sein kann.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback

from .engine import Stay, WindowState
from .manager import DATA_MANAGER, subscribe as async_subscribe

__all__ = [
    "Stay",
    "WindowState",
    "async_get_stays",
    "async_get_windows",
    "async_subscribe",
]


@callback
def async_get_stays(hass: HomeAssistant) -> list[Stay] | None:
    """Alle bekannten Aufenthalte, auch mit geheimen Werten wie der PIN.

    None heißt: Stand unbekannt. Dann darf nichts gelöscht werden.
    """
    manager = hass.data.get(DATA_MANAGER)
    return list(manager.engine.stays.values()) if manager else None


@callback
def async_get_windows(hass: HomeAssistant) -> list[WindowState] | None:
    """Alle eingerichteten Zeitfenster; None heißt: Stand unbekannt."""
    manager = hass.data.get(DATA_MANAGER)
    return manager.window_states() if manager else None
