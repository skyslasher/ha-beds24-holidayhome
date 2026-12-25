"""Modul 1: Kalender aus Beds24."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from base import beds24_entry, booking, calendar_subentry, setup
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.exceptions import HomeAssistantError

from custom_components.beds24_calendar.api import async_get_bookings
from custom_components.beds24_calendar.models import (
    extract_data,
    parse_field,
    parse_guest_time,
)

BERLIN = ZoneInfo("Europe/Berlin")
EG = "calendar.eg"


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


async def poll(hass, freezer):
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def events(hass, entity_id=EG):
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": entity_id,
            "start_date_time": "2027-01-01 00:00:00",
            "end_date_time": "2027-12-31 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    return result[entity_id]["events"]


async def test_calendar_with_metadata(hass, beds24):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-02-01", "2027-02-03", room=11),
        booking(3, "2027-03-01", "2027-03-03", status="request"),
    )
    await setup(hass, beds24_entry(calendar_subentry("EG", ["10"])))
    (event,) = await events(hass)
    assert event["start"] == "2027-01-05T15:00:00+01:00"
    assert event["end"] == "2027-01-08T11:00:00+01:00"
    assert event["summary"] == "Anna Muster"
    assert event["description"].splitlines() == [
        "buchung: 1",
        "status: confirmed",
        "lang: de",
        "pin: (geheim)",
    ]
    (item,) = async_get_bookings(hass, EG)
    assert item.data == {"lang": "de", "pin": "4711"}
    assert item.public_data == {"lang": "de"}
    assert hass.states.get("sensor.beds24_letzter_abgleich") or hass.states.get(
        "sensor.beds24_last_sync"
    )


async def test_units_time_override_and_paging(hass, beds24):
    beds24.page_size = 1
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", room=11, unitId=1),
        booking(2, "2027-03-27", "2027-03-29", room=11, unitId=2),
    )
    entry = beds24_entry(
        calendar_subentry("EG", ["11:2"], check_in="14:30:00", check_out="24:00")
    )
    await setup(hass, entry)
    (item,) = async_get_bookings(hass, EG)
    # Über die Zeitumstellung hinweg bleibt die Uhrzeit richtig.
    assert item.start == datetime(2027, 3, 27, 14, 30, tzinfo=BERLIN)
    assert item.end == datetime(2027, 3, 30, 0, 0, tzinfo=BERLIN)
    assert item.end.isoformat().endswith("+02:00")


async def test_missing_booking_is_verified(hass, beds24, freezer):
    beds24.set(*(booking(n, f"2027-01-0{n}", f"2027-01-0{n + 1}") for n in (2, 4, 6)))
    await setup(hass, beds24_entry(calendar_subentry("EG", ["10"])))
    assert len(async_get_bookings(hass, EG)) == 3

    beds24.hidden = {2}  # Lücke in der Liste, Buchung existiert noch
    beds24.bookings[4]["status"] = "cancelled"
    del beds24.bookings[6]
    await poll(hass, freezer)
    assert [b.id for b in async_get_bookings(hass, EG)] == ["2"]


@pytest.mark.parametrize("status", [500, 429, 401])
async def test_outage_keeps_bookings(hass, beds24, freezer, status):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    entry = beds24_entry(calendar_subentry("EG", ["10"]))
    await setup(hass, entry)
    beds24.fail = status
    await poll(hass, freezer)
    assert len(await events(hass)) == 1

    # Auch nach einem Neustart ohne Beds24 gilt der gespeicherte Stand.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(await events(hass)) == 1
    assert bool(hass.config_entries.flow.async_progress()) is (status == 401)


async def test_payment_tokens_are_not_stored(hass, beds24, hass_storage):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, beds24_entry(calendar_subentry("EG", ["10"])))
    stored = hass_storage["beds24_calendar.beds24"]["data"]
    assert "stripeToken" not in stored["bookings"]["1"]


async def test_webhook_triggers_refresh(hass, beds24, hass_client_no_auth, freezer):
    await setup(hass, beds24_entry(calendar_subentry("EG", ["10"])))
    assert async_get_bookings(hass, EG) == []
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    client = await hass_client_no_auth()
    response = await client.post("/api/webhook/hook", json={"booking": {"id": 666}})
    assert response.status == 200
    await hass.async_block_till_done()
    assert [b.id for b in async_get_bookings(hass, EG)] == ["1"]


async def test_config_and_calendar_flow(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    flow = await hass.config_entries.flow.async_init(
        "beds24_calendar", context={"source": "user"}
    )
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"auth_type": "invite_code", "credential": " abc "}
    )
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()
    entry = flow["result"]
    assert entry.data["refresh_token"] == "r"
    assert entry.unique_id == "99"

    flow = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "calendar"), context={"source": "user"}
    )
    fields = next(k for k in flow["data_schema"].schema if k == "fields")
    options = flow["data_schema"].schema[fields].config["options"]
    assert "info:TUERCODE" in str(options)
    values = {"name": "EG", "rooms": ["10"], "statuses": ["confirmed"]}
    flow = await hass.config_entries.subentries.async_configure(
        flow["flow_id"], {**values, "fields": ["gibtsnicht"]}
    )
    assert flow["errors"] == {"fields": "invalid_field"}
    flow = await hass.config_entries.subentries.async_configure(
        flow["flow_id"], {**values, "fields": ["pin=info:TUERCODE", "lang"]}
    )
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()
    assert len(await events(hass)) == 1

    options_flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert "/api/webhook/" in options_flow["description_placeholders"]["webhook_url"]


def test_fields():
    raw = {
        "custom1": " x ",
        "numChild": 0,
        "infoItems": [
            {"id": 2, "code": "Pin", "text": "neu"},
            {"id": 1, "code": "PIN", "text": "alt"},
        ],
    }
    master = {"infoItems": [{"id": 9, "code": "WLAN", "text": "ja"}]}

    def run(*texts):
        return extract_data(raw, master, [parse_field(t) for t in texts])

    assert run("info:*", "numChild", "farbe=custom1", "email") == {
        "pin": "neu",
        "wlan": "ja",
        "num_child": 0,
        "farbe": "x",
    }
    assert run("code=info:pin") == {"code": "neu"}
    for bad in ("", "x=", "=lang", "info:", "a=info:*", "stripeToken"):
        with pytest.raises(ValueError):
            parse_field(bad)


async def test_blocked_periods(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08", status="black"))
    old = calendar_subentry("Alt", ["10"], statuses=["confirmed", "black"])
    entry = beds24_entry(
        calendar_subentry("Ohne", ["10"]),
        calendar_subentry("Mit", ["10"], include_blocked=True),
        old,
    )
    await setup(hass, entry)
    assert await events(hass, "calendar.ohne") == []
    assert len(await events(hass, "calendar.mit")) == 1
    assert len(await events(hass, "calendar.alt")) == 1

    # Die frühere Einstellung erscheint als eingeschaltete Option.
    flow = await hass.config_entries.subentries.async_init(
        ("beds24", "calendar"),
        context={"source": "reconfigure", "subentry_id": "cal_alt"},
    )
    keys = {str(k): k.description for k in flow["data_schema"].schema}
    assert keys["include_blocked"] == {"suggested_value": True}
    assert keys["statuses"] == {"suggested_value": ["confirmed"]}


async def test_sync_button(hass, beds24):
    await setup(hass, beds24_entry(calendar_subentry("EG", ["10"])))
    (button,) = hass.states.async_entity_ids("button")

    async def press():
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )

    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    beds24.requests.clear()
    await press()
    assert [b.id for b in async_get_bookings(hass, EG)] == ["1"]
    assert {u.path for u in beds24.requests} == {"/v2/properties", "/v2/bookings"}

    beds24.fail = 500
    with pytest.raises(HomeAssistantError):
        await press()
    assert len(async_get_bookings(hass, EG)) == 1
    beds24.fail = None
    await press()


async def test_past_bookings(hass, beds24):
    beds24.set(
        booking(1, "2026-06-01", "2026-06-05"),
        booking(2, "2026-10-10", "2026-10-15"),
        booking(3, "2026-12-20", "2026-12-24"),
    )
    entry = beds24_entry(
        calendar_subentry("Standard", ["10"]),
        calendar_subentry("Lang", ["10"], days_back=365),
        calendar_subentry("Keine", ["10"], days_back=0),
    )
    await setup(hass, entry)

    async def shown(name):
        calendar = hass.data["entity_components"]["calendar"].get_entity(name)
        start, end = (datetime(y, 1, 1, tzinfo=BERLIN) for y in (2026, 2028))
        return [e.uid for e in await calendar.async_get_events(hass, start, end)]

    assert await shown("calendar.standard") == ["2", "3"]
    assert await shown("calendar.lang") == ["1", "2", "3"]
    assert await shown("calendar.keine") == []
    # Andere Module bekommen unabhängig davon immer 30 Tage.
    for name in ("standard", "lang", "keine"):
        found = async_get_bookings(hass, f"calendar.{name}")
        assert [b.id for b in found] == ["3"]
    query = next(u.query for u in beds24.requests if u.path == "/v2/bookings")
    assert query["departureFrom"] == "2026-01-01"


async def test_check_bookings(hass, beds24):
    beds24.set(
        booking(1, "2026-11-01", "2026-11-05", status="black"),
        booking(2, "2026-06-01", "2026-06-05", room=11),
        booking(3, "2026-12-01", "2026-12-05", status="cancelled"),
    )
    entry = beds24_entry(
        calendar_subentry("Mit", ["10"], include_blocked=True),
        calendar_subentry("Ohne", ["10"]),
    )
    await setup(hass, entry)

    async def check(**data):
        result = await hass.services.async_call(
            "beds24_calendar",
            "check_bookings",
            data,
            blocking=True,
            return_response=True,
        )
        assert "Muster" not in str(result)
        return result["Beds24"]

    for query in ({"booking_id": "1"}, {"date": "2026-11-03"}):
        (item,) = (await check(**query))["bookings"]
        assert item["room"] == "Haus: EG"
        assert item["calendars"] == {
            "Mit": ["Wird angezeigt: 01.11.2026 15:00 bis 05.11.2026 11:00"],
            "Ohne": ['"Blindbuchungen übernehmen" ist ausgeschaltet'],
        }
    (item,) = (await check(booking_id="2"))["bookings"]
    assert item["calendars"]["Mit"] == [
        "Raum oder Einheit ist nicht ausgewählt",
        "Die Abreise liegt mehr als 90 Tage zurück",
        "Beim letzten Abgleich nicht in der Liste von Beds24",
    ]
    (item,) = (await check(booking_id="3"))["bookings"]
    assert item["found_by"] == ["nur Stornos"]
    assert "Blackout" in (await check(date="2026-07-01"))["hint"]


@pytest.mark.parametrize(
    ("text", "minutes"),
    [
        ("11:00", 660), ("9:05", 545), ("11.30", 690), ("1130", 690), ("11", 660),
        (" 11 Uhr ", 660), ("11:00 Uhr", 660), ("11h30", 690), ("14:00:00", 840),
        ("2 pm", 840), ("12 am", 0), ("0:00", 0), ("24:00", 1440),
        ("11-13", None), ("spät", None), ("25:00", None), ("11:75", None),
        ("24:30", None), ("14 pm", None), ("", None),
    ],
)  # fmt: skip
def test_guest_times(text, minutes):
    expected = None if minutes is None else timedelta(minutes=minutes)
    assert parse_guest_time(text) == expected


async def test_times_from_info_codes(hass, beds24, freezer):
    def codes(**values):
        return [
            {"id": n, "code": k.replace("_", "-"), "text": v}
            for n, (k, v) in enumerate(values.items())
        ]

    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", infoItems=codes(ARRIVAL_TIME="11:00")),
        booking(
            2, "2027-01-10", "2027-01-12", infoItems=codes(DEPARTURE_TIME="14 Uhr")
        ),
        booking(3, "2027-01-15", "2027-01-17", infoItems=codes(ARRIVAL_TIME="mittags")),
        booking(4, "2027-01-20", "2027-01-22", masterId=1, infoItems=[]),
    )
    entry = beds24_entry(
        calendar_subentry(
            "EG",
            ["10"],
            check_in_source="info:arrival-time",
            check_out_source="info:DEPARTURE-TIME",
        )
    )
    await setup(hass, entry)
    found = [(e["start"][5:16], e["end"][5:16]) for e in await events(hass)]
    assert found == [
        ("01-05T11:00", "01-08T11:00"),
        ("01-10T15:00", "01-12T14:00"),
        ("01-15T15:00", "01-17T11:00"),
        ("01-20T11:00", "01-22T11:00"),
    ]
    descriptions = [e["description"] for e in await events(hass)]
    assert "hinweis: Anreisezeit nicht lesbar: 'mittags'" in descriptions[2]
    assert "hinweis" not in descriptions[0]

    beds24.bookings[1]["infoItems"] = codes(ARRIVAL_TIME="13:30")
    await poll(hass, freezer)
    assert (await events(hass))[0]["start"] == "2027-01-05T13:30:00+01:00"


async def test_time_source_is_validated(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, beds24_entry())
    flows = hass.config_entries.subentries
    flow = await flows.async_init(("beds24", "calendar"), context={"source": "user"})
    values = {"name": "EG", "rooms": ["10"], "statuses": ["confirmed"]}
    for bad in ("ARRIVAL-TIME", "info:*", "x=info:A"):
        flow = await flows.async_configure(
            flow["flow_id"], {**values, "check_in_source": bad}
        )
        assert flow["errors"] == {"check_in_source": "invalid_field"}
    flow = await flows.async_configure(
        flow["flow_id"], {**values, "check_in_source": "info:ARRIVAL-TIME"}
    )
    assert flow["type"] == "create_entry"
