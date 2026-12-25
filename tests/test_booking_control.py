"""Modul 2: Ereignisse und Zeitfenster."""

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
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.booking_control.api import (
    async_get_stays,
    async_get_windows,
    async_subscribe,
)

EVENT = "booking_control_event"


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture
def move(hass, freezer):
    """Spult die Uhr in Schritten vor, damit jeder Abruf stattfindet."""

    async def _move(target):
        freezer.move_to(f"{target}+01:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    return _move


def state(hass, subentry, key="window"):
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", "booking_control", f"{subentry}_{key}"
    )
    return hass.states.get(entity_id)


def types(events):
    return [
        (e.data["type"], e.data["booking_id"], e.data.get("reason")) for e in events
    ]


def two_flats(*windows):
    return (
        beds24_entry(calendar_subentry("EG", ["10"]), calendar_subentry("OG", ["11"])),
        control_entry(unit("eg", "calendar.eg"), unit("og", "calendar.og"), *windows),
    )


async def test_lifecycle_and_secrets(hass, beds24, move):
    events = async_capture_events(hass, EVENT)
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *two_flats(window("wlan", ["eg"], start_offset=-120)))
    assert types(events) == [("booking_created", "1", None)]
    assert events[0].data["data"] == {"lang": "de"}
    assert events[0].data["secret_keys"] == ["pin"]
    assert events[0].data["initial"] is True
    assert "4711" not in str([e.data for e in events])
    events.clear()

    beds24.bookings[1]["infoItems"][0]["text"] = "9999"
    beds24.bookings[1]["lang"] = "en"
    await move("2027-01-02 12:00:00")
    (event,) = events
    assert event.data["changed"] == ["data.lang", "data.pin"]
    assert event.data["previous"] == {"data.lang": "de"}
    events.clear()

    await move("2027-01-05 13:00:00")
    assert types(events) == [("window_started", "1", "time")]
    await move("2027-01-05 15:00:00")
    assert types(events)[1:] == [("arrival", "1", "time")]
    assert state(hass, "eg", "occupied").state == "on"
    assert state(hass, "og", "occupied").state == "off"
    events.clear()

    beds24.bookings[1]["status"] = "cancelled"
    await move("2027-01-06 12:00:00")
    assert types(events) == [
        ("booking_cancelled", "1", "cancelled"),
        ("departure", "1", "cancelled"),
        ("window_ended", "1", "cancelled"),
    ]
    assert state(hass, "eg", "occupied").state == "off"


async def test_shared_heating_stays_on_until_last_unit(hass, beds24, move):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-07", "2027-01-10", room=11),
        booking(3, "2027-01-10", "2027-01-12"),
    )
    heat = window("heizung", ["eg", "og"], start_offset=-300)
    await setup(hass, *two_flats(heat))
    assert state(hass, "heizung").state == "off"
    assert (
        state(hass, "heizung").attributes["next_start"] == "2027-01-05T10:00:00+01:00"
    )
    await move("2027-01-05 10:00:00")
    assert state(hass, "heizung").state == "on"
    assert (
        state(hass, "heizung").attributes["active_until"] == "2027-01-12T11:00:00+01:00"
    )
    for moment in ("08 11:00", "10 10:00", "10 11:00", "11 12:00"):
        await move(f"2027-01-{moment}:00")
        assert state(hass, "heizung").state == "on"
    await move("2027-01-12 11:00:00")
    assert state(hass, "heizung").state == "off"


async def test_dynamic_lead_does_not_flap(hass, beds24, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    hass.states.async_set("sensor.vorlauf", "unavailable")
    heat = window("heizung", ["eg"], start_offset=-60, lead_entity="sensor.vorlauf")
    await setup(hass, *two_flats(heat))
    await move("2027-01-05 10:00:00")
    assert state(hass, "heizung").state == "off"
    hass.states.async_set("sensor.vorlauf", "360")
    await hass.async_block_till_done()
    assert state(hass, "heizung").state == "on"
    # Die Wohnung wird warm, der nötige Vorlauf sinkt.
    hass.states.async_set("sensor.vorlauf", "10")
    await hass.async_block_till_done()
    assert state(hass, "heizung").state == "on"
    # Wird die Anreise verschoben, endet das Fenster trotzdem.
    beds24.bookings[1]["arrival"] = "2027-01-07"
    await move("2027-01-05 11:00:00")
    assert state(hass, "heizung").state == "off"


async def test_extension_filter_and_departure_window(hass, beds24, move):
    beds24.set(
        booking(
            1, "2027-01-02", "2027-01-03", infoItems=[{"code": "OWNER", "text": "ja"}]
        ),
        booking(2, "2027-01-05", "2027-01-06"),
    )
    source = beds24_entry(calendar_subentry("EG", ["10"], ["owner=info:OWNER"]))
    control = control_entry(
        unit("eg", "calendar.eg"),
        window("eigentuemer", ["eg"], filter_key="owner"),
        window("reinigung", ["eg"], start_ref="departure", end_offset=180),
    )
    await setup(hass, source, control)
    await move("2027-01-02 15:00:00")
    assert state(hass, "eigentuemer").state == "on"
    await move("2027-01-03 11:00:00")
    assert state(hass, "eigentuemer").state == "off"
    assert state(hass, "reinigung").state == "on"
    events = async_capture_events(hass, EVENT)
    beds24.bookings[1]["departure"] = "2027-01-04"
    await move("2027-01-03 12:00:00")
    assert ("arrival", "1", "extended") in types(events)
    assert ("window_ended", "1", "rescheduled") in types(events)
    await move("2027-01-05 15:00:00")
    assert state(hass, "eigentuemer").state == "off"


async def test_restart_emits_each_event_once(hass, beds24, move, freezer):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    source, control = two_flats()
    await setup(hass, source, control)
    await move("2027-01-05 15:00:00")
    events = async_capture_events(hass, EVENT)
    assert await hass.config_entries.async_reload("control")
    await hass.async_block_till_done()
    assert events == []

    # Abreise, während Home Assistant aus war: Ereignis kommt nach dem Start.
    assert await hass.config_entries.async_unload("control")
    freezer.move_to("2027-01-08 20:00:00+01:00")
    hass.set_state(CoreState.starting)
    assert await hass.config_entries.async_setup("control")
    await hass.async_block_till_done()
    assert events == []
    assert state(hass, "eg", "occupied").state == "unavailable"
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert types(events) == [("departure", "1", "time")]


async def test_source_outage_does_not_cancel(hass, beds24, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *two_flats())
    events = async_capture_events(hass, EVENT)
    assert await hass.config_entries.async_unload("beds24")
    assert await hass.config_entries.async_reload("control")
    await move("2027-01-05 15:00:00")
    assert types(events) == [("arrival", "1", "time")]
    assert len(ir.async_get(hass).issues) == 2
    assert await hass.config_entries.async_setup("beds24")
    await hass.async_block_till_done()
    assert types(events) == [("arrival", "1", "time")]
    assert not ir.async_get(hass).issues


async def test_whole_house_calendar_and_removed_unit(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08", room=11))
    source = beds24_entry(
        calendar_subentry("EG", ["10"]), calendar_subentry("Haus", ["11"])
    )
    control = control_entry(
        unit("eg", "calendar.eg", "calendar.haus"), unit("og", "calendar.haus")
    )
    events = async_capture_events(hass, EVENT)
    await setup(hass, source, control)
    assert sorted(e.data["unit"] for e in events) == ["EG", "OG"]
    events.clear()
    hass.config_entries.async_remove_subentry(control, "og")
    await hass.async_block_till_done()
    assert types(events) == [("booking_cancelled", "1", "unit_removed")]


async def test_get_bookings_action(hass, beds24, hass_read_only_user):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *two_flats())

    async def call(context=None, **data):
        result = await hass.services.async_call(
            "booking_control",
            "get_bookings",
            data,
            blocking=True,
            return_response=True,
            context=context,
        )
        return result["bookings"]

    assert (await call(unit="EG"))[0]["data"] == {"lang": "de"}
    assert await call(unit="OG") == []
    assert (await call(include_secrets=True))[0]["data"]["pin"] == "4711"
    with pytest.raises(Unauthorized):
        await call(Context(user_id=hass_read_only_user.id), include_secrets=True)


async def test_flows(hass, beds24):
    source, _ = two_flats()
    await setup(hass, source)
    flow = await hass.config_entries.flow.async_init(
        "booking_control", context={"source": "user"}
    )
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    entry = flow["result"]
    await hass.async_block_till_done()

    async def add(kind, data):
        flow = await hass.config_entries.subentries.async_init(
            (entry.entry_id, kind), context={"source": "user"}
        )
        flow = await hass.config_entries.subentries.async_configure(
            flow["flow_id"], data
        )
        await hass.async_block_till_done()
        return flow

    await add("unit", {"name": "EG", "calendars": ["calendar.eg"]})
    (unit_id,) = entry.subentries
    blocked = entry.subentries[unit_id].data["use_blocked"]
    assert blocked is False
    base = {
        "name": "Heizung",
        "units": [unit_id],
        "start_ref": "arrival",
        "start_offset": 0,
        "end_ref": "arrival",
        "end_offset": 0,
    }
    flow = await add("window", base)
    assert flow["errors"] == {"end_offset": "end_before_start"}
    flow = await add("window", {**base, "end_ref": "departure"})
    assert flow["type"] == "create_entry"
    window_id = next(k for k in entry.subentries if k != unit_id)
    assert state(hass, window_id).state == "off"


async def test_blueprints(hass, beds24, move, blueprints):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *two_flats(window("heizung", ["eg"], start_offset=-60)))
    on = async_mock_service(hass, "test", "on")
    off = async_mock_service(hass, "test", "off")
    say = async_mock_service(hass, "test", "say")
    folder = "buchungssteuerung/"
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "use_blueprint": {
                        "path": folder + "zeitfenster_schalten.yaml",
                        "input": {
                            "window": state(hass, "heizung").entity_id,
                            "start_actions": [
                                {
                                    "action": "test.on",
                                    "data": {"n": "{{ bookings | count }}"},
                                }
                            ],
                            "end_actions": [{"action": "test.off"}],
                        },
                    }
                },
                {
                    "use_blueprint": {
                        "path": folder + "buchungsereignis.yaml",
                        "input": {
                            "types": ["arrival"],
                            "units": ["EG"],
                            "extra_conditions": [
                                {
                                    "condition": "template",
                                    "value_template": "{{ data.lang == 'de' }}",
                                }
                            ],
                            "actions": [
                                {
                                    "action": "test.say",
                                    "data": {"lang": "{{ data.lang }}"},
                                }
                            ],
                        },
                    }
                },
            ]
        },
    )
    await hass.async_block_till_done()
    await move("2027-01-05 14:00:00")
    assert (len(on), len(off), len(say)) == (1, 0, 0)
    assert on[0].data["n"] == 1
    await move("2027-01-05 15:00:00")
    assert [c.data["lang"] for c in say] == ["de"]
    await move("2027-01-08 11:00:00")
    assert (len(on), len(off), len(say)) == (1, 1, 1)

    # Nach dem Neuladen wird der aktuelle Zustand erneut hergestellt.
    assert await hass.config_entries.async_reload("control")
    await hass.async_block_till_done()
    assert (len(on), len(off), len(say)) == (1, 2, 1)


async def test_api_is_ready_at_first_signal_after_reload(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    source, control = two_flats()
    await setup(hass, source, control)
    seen = []
    unsub = async_subscribe(hass, lambda: seen.append(async_get_stays(hass)))
    assert await hass.config_entries.async_reload("control")
    await hass.async_block_till_done()
    assert seen
    assert all(stays and stays[0].booking_id == "1" for stays in seen)

    assert await hass.config_entries.async_unload("control")
    assert async_get_stays(hass) is None
    unsub()


async def test_get_windows(hass, beds24, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    heat = window("heizung", ["eg", "og"], lead_entity="sensor.vorlauf")
    await setup(hass, *two_flats(heat))
    (info,) = async_get_windows(hass)
    assert info.unit_ids == {"eg", "og"}
    assert info.lead_entity == "sensor.vorlauf"
    assert info.active == ()
    await move("2027-01-05 15:00:00")
    (info,) = async_get_windows(hass)
    assert [stay.unit_id for stay in info.active] == ["eg"]


async def test_blocked_periods_only_count_when_enabled(hass, beds24):
    beds24.set(
        booking(
            1, "2027-01-05", "2027-01-08", status="black", firstName="", lastName=""
        )
    )
    source = beds24_entry(calendar_subentry("EG", ["10"], include_blocked=True))
    on = unit("an", "calendar.eg")
    on["data"]["use_blocked"] = True
    events = async_capture_events(hass, EVENT)
    await setup(hass, source, control_entry(unit("aus", "calendar.eg"), on))
    (event,) = events
    assert event.data["unit"] == "AN"
    assert event.data["status"] == "black"
    assert event.data["summary"] == "Blindbuchung 1"


async def test_window_filter_suggestions(hass, beds24):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-10", "2027-01-12", lang="en"),
    )
    source, control = two_flats()
    await setup(hass, source, control)
    flows = hass.config_entries.subentries

    def options(flow, name):
        schema = flow["data_schema"].schema
        return schema[next(k for k in schema if k == name)].config["options"]

    flow = await flows.async_init(("control", "window"), context={"source": "user"})
    assert options(flow, "filter_key") == ["lang", "pin"]
    base = {
        "name": "Gruss",
        "units": ["eg"],
        "start_ref": "arrival",
        "start_offset": 0,
        "end_ref": "departure",
        "end_offset": 0,
    }
    flow = await flows.async_configure(flow["flow_id"], {**base, "filter_key": "lang"})
    assert flow["step_id"] == "filter"
    assert options(flow, "filter_values") == ["de", "en"]
    flow = await flows.async_configure(flow["flow_id"], {"filter_values": ["en"]})
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()
    window_id = next(k for k in control.subentries if k not in ("eg", "og"))
    data = control.subentries[window_id].data
    assert (data["filter_key"], data["filter_values"]) == ("lang", ["en"])

    # Werte geheimer Schlüssel werden nicht vorgeschlagen.
    flow = await flows.async_init(
        ("control", "window"),
        context={"source": "reconfigure", "subentry_id": window_id},
    )
    flow = await flows.async_configure(flow["flow_id"], {**base, "filter_key": "pin"})
    assert options(flow, "filter_values") == []
    flows.async_abort(flow["flow_id"])

    # Ohne Schlüssel entfällt der Filter wieder.
    flow = await flows.async_init(
        ("control", "window"),
        context={"source": "reconfigure", "subentry_id": window_id},
    )
    flow = await flows.async_configure(flow["flow_id"], base)
    assert flow["reason"] == "reconfigure_successful"
    assert "filter_key" not in control.subentries[window_id].data


async def test_windows_follow_changed_arrival_time(hass, beds24, move):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    source = beds24_entry(
        calendar_subentry("EG", ["10"], check_in_source="info:ARRIVAL-TIME")
    )
    control = control_entry(
        unit("eg", "calendar.eg"), window("heizung", ["eg"], start_offset=-60)
    )
    await setup(hass, source, control)
    events = async_capture_events(hass, EVENT)
    beds24.bookings[1]["infoItems"] = [{"id": 1, "code": "ARRIVAL-TIME", "text": "11"}]
    await move("2027-01-02 12:00:00")
    (event,) = [e for e in events if e.data["type"] == "booking_changed"]
    assert "start" in event.data["changed"]
    await move("2027-01-05 10:00:00")
    assert state(hass, "heizung").state == "on"
