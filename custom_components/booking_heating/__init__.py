"""Heizung und Warmwasser passend zu den Buchungen."""

from __future__ import annotations

from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from custom_components.booking_control.api import async_subscribe

from .const import DOMAIN, SUBENTRY_HEATING, SUBENTRY_WATER, TICK
from .plant import HeatingEntry, Plant

PLATFORMS = [Platform.SENSOR, Platform.SWITCH]


def _store(hass: HomeAssistant, entry: HeatingEntry) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


async def async_setup_entry(hass: HomeAssistant, entry: HeatingEntry) -> bool:
    """Startet alle Anlagen."""
    store = _store(hass, entry)
    stored = await store.async_load() or {}

    def dump() -> dict[str, Any]:
        return {plant.id: plant.dump() for plant in plants.values()}

    plants = {
        subentry.subentry_id: Plant(
            hass,
            entry,
            subentry,
            stored.get(subentry.subentry_id, {}),
            lambda: store.async_delay_save(dump, 5),
        )
        for subentry in entry.subentries.values()
        if subentry.subentry_type in (SUBENTRY_HEATING, SUBENTRY_WATER)
    }
    entry.runtime_data = plants
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def evaluate_all(*_: Any) -> None:
        for plant in plants.values():
            plant.async_evaluate()

    @callback
    def start(_: HomeAssistant) -> None:
        # Vor dem Startende fehlen Messwerte und Geräte.
        entry.async_on_unload(async_subscribe(hass, evaluate_all))
        entry.async_on_unload(async_track_time_interval(hass, evaluate_all, TICK))
        for plant in plants.values():
            entry.async_on_unload(
                async_track_state_change_event(
                    hass,
                    plant.watched,
                    callback(lambda _, plant=plant: plant.async_evaluate()),
                )
            )
        evaluate_all()

    entry.async_on_unload(async_at_started(hass, start))
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: HeatingEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HeatingEntry) -> bool:
    """Entlädt alle Anlagen."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await _store(hass, entry).async_save(
            {plant.id: plant.dump() for plant in entry.runtime_data.values()}
        )
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: HeatingEntry) -> None:
    """Entfernt den gespeicherten Zustand."""
    await _store(hass, entry).async_remove()
