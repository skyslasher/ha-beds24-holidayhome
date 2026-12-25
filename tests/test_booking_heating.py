"""Zusammenspiel mit Buchungen, Zeitfenstern und Geräten."""

from __future__ import annotations

from base import (
    beds24_entry,
    booking,
    calendar_subentry,
    control_entry,
    setup,
    unit,
    window,
)
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir

BOILER = "water_heater.speicher"
ROOM = "climate.eg"


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-04 12:00:00+01:00")


@pytest.fixture
def move(hass, freezer):
    async def _move(target):
        freezer.move_to(f"2027-01-{target}+01:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    return _move


class Devices:
    """Nachgebaute Geräte, die Sollwerte annehmen, ablehnen oder ignorieren."""

    def __init__(self, hass):
        self.hass = hass
        self.calls = []
        self.mode = "ok"
        for domain, service in (
            ("climate", "set_temperature"),
            ("climate", "set_hvac_mode"),
            ("water_heater", "set_temperature"),
            ("water_heater", "turn_on"),
            ("homeassistant", "turn_on"),
            ("homeassistant", "turn_off"),
        ):
            hass.services.async_register(domain, service, self._handle)
        self.put(BOILER, "eco", temperature=40, current_temperature=20)
        self.put(
            ROOM,
            "heat",
            temperature=18,
            current_temperature=16,
            hvac_modes=["off", "heat"],
        )
        self.put("switch.heizstab", "off")

    def put(self, entity_id, state=None, **attributes):
        old = self.hass.states.get(entity_id)
        attributes = {**(old.attributes if old else {}), **attributes}
        self.hass.states.async_set(entity_id, state or old.state, attributes)

    async def _handle(self, call):
        entity_id = call.data["entity_id"]
        self.calls.append((entity_id, call.service, call.data.get("temperature")))
        if self.mode == "error":
            raise HomeAssistantError("kaputt")
        if self.mode == "ignore":
            return
        if call.service == "set_temperature":
            self.put(entity_id, temperature=call.data["temperature"])
        elif call.service == "set_hvac_mode":
            self.put(entity_id, call.data["hvac_mode"])
        else:
            self.put(entity_id, call.service.removeprefix("turn_"))

    def target(self, entity_id):
        return self.hass.states.get(entity_id).attributes["temperature"]


@pytest.fixture
def devices(hass):
    return Devices(hass)


def plant(kind, key, **data):
    return {
        "subentry_id": key,
        "subentry_type": kind,
        "title": key,
        "unique_id": None,
        "data": {"sensors": [], **data},
    }


WATER = {
    "actuators": [BOILER],
    "comfort": 55,
    "eco": 20,
    "rate": 10,
    "buffer": 120,
    "legionella": True,
    "legionella_setpoint": 65,
    "legionella_min": 60,
    "legionella_hold": 60,
    "legionella_switch": "switch.heizstab",
}
HEATING = {"actuators": [ROOM], "comfort": 21, "eco": 16, "rate": 1, "buffer": 60}


def eid(hass, key, platform="sensor"):
    return er.async_get(hass).async_get_entity_id(platform, "booking_heating", key)


def status(hass, key):
    return hass.states.get(eid(hass, f"{key}_status")).state


async def start(hass, *plants, enable=True):
    """Richtet alles ein. EG und OG teilen sich jede Anlage."""
    windows = [
        window(
            f"w_{p['subentry_id']}",
            ["eg", "og"],
            lead_entity=f"sensor.{p['subentry_id']}_{'vorlauf' if hass.config.language == 'de' else 'lead_time'}",
        )
        for p in plants
    ]
    heating = MockConfigEntry(
        domain="booking_heating", entry_id="heating", subentries_data=list(plants)
    )
    await setup(
        hass,
        beds24_entry(calendar_subentry("EG", ["10"]), calendar_subentry("OG", ["11"])),
        control_entry(unit("eg", "calendar.eg"), unit("og", "calendar.og"), *windows),
        heating,
    )
    if enable:
        for p in plants:
            await switch(hass, p["subentry_id"], "on")
    return heating


async def switch(hass, key, to):
    await hass.services.async_call(
        "switch",
        f"turn_{to}",
        {"entity_id": eid(hass, f"{key}_automatic", "switch")},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_water_full_cycle(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("water", "wasser", **WATER))
    assert hass.states.get(eid(hass, "wasser_lead")).state == "420"
    assert devices.target(BOILER) == 20
    await move("05 07:55:00")
    assert status(hass, "wasser") == "idle"
    await move("05 08:00:00")
    assert status(hass, "wasser") == "legionella"
    assert devices.target(BOILER) == 65
    assert hass.states.get("switch.heizstab").state == "on"

    await move("05 11:00:00")
    devices.put(BOILER, current_temperature=60)
    await hass.async_block_till_done()
    await move("05 11:30:00")
    # Ein Einbruch beginnt die Haltezeit von vorn.
    devices.put(BOILER, current_temperature=59)
    await hass.async_block_till_done()
    devices.put(BOILER, current_temperature=61)
    await hass.async_block_till_done()
    await move("05 12:01:00")
    assert status(hass, "wasser") == "legionella"
    await move("05 12:30:00")
    assert status(hass, "wasser") == "comfort"
    assert devices.target(BOILER) == 55
    assert hass.states.get("switch.heizstab").state == "off"
    assert float(hass.states.get(eid(hass, "wasser_measured_rate")).state) == 13.33
    last = eid(hass, "wasser_last_run")
    assert hass.states.get(last).state == "2027-01-05T11:30:00+00:00"

    await move("06 12:00:00")
    assert status(hass, "wasser") == "comfort"
    await move("07 11:00:00")
    assert status(hass, "wasser") == "idle"
    assert devices.target(BOILER) == 20
    assert not ir.async_get(hass).issues


async def test_no_run_while_neighbour_is_there(hass, beds24, devices, move):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-07", "2027-01-10", room=11),
    )
    await start(hass, plant("water", "wasser", **WATER))
    await move("05 08:00:00")
    devices.put(BOILER, current_temperature=62)
    await hass.async_block_till_done()
    await move("05 09:30:00")
    assert status(hass, "wasser") == "comfort"
    devices.calls.clear()
    for moment in ("05 15:00", "07 09:00", "07 15:00", "08 11:00", "10 10:59"):
        await move(f"{moment}:00")
        assert status(hass, "wasser") == "comfort"
    assert devices.calls == []
    await move("10 11:00:00")
    assert status(hass, "wasser") == "idle"


async def test_run_between_guests_on_same_day(hass, beds24, devices, move):
    """Das Zeitfenster bleibt durchgehend an, der Lauf passt trotzdem dazwischen."""
    beds24.set(
        booking(1, "2027-01-05", "2027-01-07"), booking(2, "2027-01-07", "2027-01-09")
    )
    await start(hass, plant("water", "wasser", **{**WATER, "buffer": 240}))
    devices.put(BOILER, current_temperature=55)
    await move("05 15:00:00")
    await move("07 10:59:00")
    assert status(hass, "wasser") == "comfort"
    await move("07 11:00:00")
    assert status(hass, "wasser") == "legionella"
    await move("07 15:00:00")
    # Nicht warm geworden: abbrechen, bevor jemand duscht, und melden.
    assert status(hass, "wasser") == "comfort"
    assert devices.target(BOILER) == 55
    assert [i for _, i in ir.async_get(hass).issues] == [
        "legionella_incomplete_wasser_"
    ]


async def test_cancel_during_run(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("water", "wasser", **WATER))
    await move("05 08:00:00")
    beds24.bookings[1]["status"] = "cancelled"
    await move("05 09:00:00")
    assert status(hass, "wasser") == "idle"
    assert devices.target(BOILER) == 20
    assert not ir.async_get(hass).issues


async def test_heating_depends_on_temperature_and_guest_may_adjust(
    hass, beds24, devices, move
):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    hass.states.async_set("sensor.eg", "18")
    hass.states.async_set("sensor.og", "20")
    await start(
        hass,
        plant(
            "heating", "heizung", **{**HEATING, "sensors": ["sensor.eg", "sensor.og"]}
        ),
    )
    assert hass.states.get(eid(hass, "heizung_lead")).state == "240"
    hass.states.async_set("sensor.eg", "17")
    await hass.async_block_till_done()
    devices.put(ROOM, "off")
    await move("05 09:59:00")
    assert status(hass, "heizung") == "idle"
    await move("05 10:00:00")
    assert status(hass, "heizung") == "comfort"
    assert hass.states.get(ROOM).state == "heat"
    assert devices.target(ROOM) == 21
    hass.states.async_set("sensor.eg", "21")
    await hass.async_block_till_done()
    await move("05 16:00:00")
    # Gast stellt selbst 23 Grad ein. Das bleibt, auch nach einem Neustart.
    devices.put(ROOM, temperature=23)
    await move("06 09:00:00")
    assert await hass.config_entries.async_reload("heating")
    await hass.async_block_till_done()
    await move("06 10:00:00")
    assert devices.target(ROOM) == 23
    await move("07 11:00:00")
    assert devices.target(ROOM) == 16


async def test_disabled_by_default_and_switching_off(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("water", "wasser", **WATER), enable=False)
    await move("05 08:00:00")
    assert status(hass, "wasser") == "disabled"
    assert devices.calls == []
    await switch(hass, "wasser", "on")
    assert status(hass, "wasser") == "legionella"
    assert devices.target(BOILER) == 65
    # Ausschalten darf den Speicher nicht heiß stehen lassen.
    devices.mode = "error"
    with pytest.raises(HomeAssistantError):
        await switch(hass, "wasser", "off")
    assert hass.states.get(eid(hass, "wasser_automatic", "switch")).state == "on"
    devices.mode = "ok"
    await switch(hass, "wasser", "off")
    assert devices.target(BOILER) == 55
    assert hass.states.get("switch.heizstab").state == "off"
    assert status(hass, "wasser") == "disabled"


async def test_unreachable_device_is_retried(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("heating", "heizung", **HEATING))
    devices.put(ROOM, "unavailable")
    for minute in range(7):
        await move(f"05 09:0{minute}:00")
    assert len(ir.async_get(hass).issues) == 1
    devices.put(ROOM, "heat")
    await move("05 09:10:00")
    assert devices.target(ROOM) == 21
    assert not ir.async_get(hass).issues


async def test_device_ignoring_setpoint_is_reported(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("heating", "heizung", **HEATING))
    devices.calls.clear()
    devices.mode = "ignore"
    for minute in range(10):
        await move(f"05 09:{minute:02}:00")
    assert len(devices.calls) == 5
    assert len(ir.async_get(hass).issues) == 1


async def test_unknown_demand_changes_nothing(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("heating", "heizung", **HEATING))
    await move("05 15:00:00")
    assert await hass.config_entries.async_unload("control")
    await move("07 11:00:00")
    assert devices.target(ROOM) == 21
    assert status(hass, "heizung") == "unknown_demand"
    assert await hass.config_entries.async_setup("control")
    await move("07 11:01:00")
    assert devices.target(ROOM) == 16


async def test_run_ends_without_booking_data(hass, beds24, devices, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("water", "wasser", **WATER))
    await move("05 08:00:00")
    assert await hass.config_entries.async_unload("control")
    assert await hass.config_entries.async_reload("heating")
    await move("05 14:59:00")
    assert devices.target(BOILER) == 65
    await move("05 15:00:00")
    assert devices.target(BOILER) == 55


async def test_restart_during_run(hass, beds24, devices, move, freezer):
    beds24.set(booking(1, "2027-01-05", "2027-01-07"))
    await start(hass, plant("water", "wasser", **WATER))
    await move("05 08:00:00")
    assert await hass.config_entries.async_unload("heating")
    freezer.move_to("2027-01-05 15:30:00+01:00")
    hass.set_state(CoreState.starting)
    assert await hass.config_entries.async_setup("heating")
    await hass.async_block_till_done()
    assert devices.target(BOILER) == 65
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    await move("05 15:31:00")
    assert devices.target(BOILER) == 55


async def test_no_window(hass, beds24, devices):
    heating = MockConfigEntry(
        domain="booking_heating",
        entry_id="heating",
        subentries_data=[plant("heating", "heizung", **HEATING)],
    )
    await setup(hass, beds24_entry(), control_entry(), heating)
    await switch(hass, "heizung", "on")
    assert status(hass, "heizung") == "no_window"
    assert devices.calls == []


async def test_flows(hass, beds24, devices):
    await setup(hass, beds24_entry(), control_entry())
    flow = await hass.config_entries.flow.async_init(
        "booking_heating", context={"source": "user"}
    )
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    entry = flow["result"]
    await hass.async_block_till_done()

    async def submit(kind, data, **context):
        flow = await hass.config_entries.subentries.async_init(
            (entry.entry_id, kind), context={"source": "user", **context}
        )
        flow = await hass.config_entries.subentries.async_configure(
            flow["flow_id"], data
        )
        await hass.async_block_till_done()
        return flow

    heating = {"name": "Heizung", **HEATING}
    flow = await submit("heating", {**heating, "eco": 21})
    assert flow["errors"] == {"eco": "eco_not_lower"}
    flow = await submit("heating", {**heating, "comfort": 45, "room_target": 21})
    assert flow["errors"] == {"sensors": "room_sensor_needed"}
    assert (await submit("heating", heating))["type"] == "create_entry"
    (key,) = entry.subentries
    flow = await submit("heating", heating)
    assert flow["errors"] == {"actuators": "already_used"}
    flow = await submit(
        "heating", {**heating, "comfort": 22}, source="reconfigure", subentry_id=key
    )
    assert flow["reason"] == "reconfigure_successful"
    assert entry.subentries[key].data["comfort"] == 22

    water = {"name": "Wasser", **WATER}
    flow = await submit("water", {**water, "legionella_min": 70})
    assert flow["errors"] == {"legionella_min": "min_above_setpoint"}
    assert (await submit("water", water))["type"] == "create_entry"
