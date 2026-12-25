"""Türzugänge gegen ein nachgebautes UniFi Access."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from access_helpers import CONNECTION, PNG, access_entry, assignment
import base as shared
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.components.image import async_get_image
from homeassistant.helpers import entity_registry as er, issue_registry as ir

booking = shared.booking


def guest(number, arrival, departure, pin="4711", room=10, **extra):
    items = [{"id": 5, "code": "TUERCODE", "text": pin}] if pin is not None else []
    return booking(number, arrival, departure, room, infoItems=items, **extra)


def ts(text):
    return int(datetime.fromisoformat(text + "+01:00").timestamp())


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture
def move(hass, freezer):
    async def _move(target=None, minutes=6):
        if target:
            freezer.move_to(f"{target}+01:00")
        else:
            freezer.tick(timedelta(minutes=minutes))
        for _ in range(3):
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
            freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)

    return _move


FIELDS = ("lang", "pin=info:TUERCODE", "masterId")


@pytest.fixture
def start(hass, beds24, access, move):
    async def _start(*bookings, assignments=None, dry_run=False, **calendar):
        beds24.set(*bookings)
        await shared.setup(
            hass,
            shared.beds24_entry(
                shared.calendar_subentry("EG", ["10"], FIELDS, **calendar),
                shared.calendar_subentry("OG", ["11"], FIELDS, **calendar),
            ),
            shared.control_entry(
                shared.unit("eg", "calendar.eg"), shared.unit("og", "calendar.og")
            ),
            access_entry(
                *(
                    assignments
                    or (
                        assignment("a_eg", ["eg"], ["door:d1", "door:d3"]),
                        assignment("a_og", ["og"], ["door:d2", "door:d3"]),
                    )
                ),
                dry_run=dry_run,
            ),
        )
        await move("2027-01-01 12:01:00")

    return _start


def states(hass):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", "booking_access", "access_accesses"
    )
    return hass.states.get(entity_id).attributes["bookings"]


def problem(hass):
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", "booking_access", "access_problem"
    )
    return hass.states.get(entity_id).state


def issues(hass):
    return {
        key.removesuffix("_access")
        for domain, key in ir.async_get(hass).issues
        if domain == "booking_access"
    }


async def test_create_change_cancel(hass, beds24, access, start, move):
    await start(guest(1, "2027-06-05", "2027-06-08"))
    # Sofort angelegt, nicht erst zur Anreise: übersteht einen HA-Ausfall.
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    (visitor,) = access.visitors.values()
    assert visitor["start_time"] == ts("2027-06-05T14:00:00")  # 15:00 Sommerzeit
    assert (visitor["first_name"], visitor["last_name"]) == ("Anna", "Muster")
    assert states(hass) == {"1": "active"}
    assert (problem(hass), issues(hass)) == ("off", set())

    # Ohne Änderung wird nichts geschrieben.
    access.writes.clear()
    await move()
    await move()
    assert access.writes == []

    beds24.set(guest(1, "2027-06-06", "2027-06-10", pin="0815", room=11))
    await move()
    assert access.by_booking() == {"1": ("0815", ["d2", "d3"])}
    assert list(access.visitors) == ["v1"]
    assert access.visitors["v1"]["end_time"] == ts("2027-06-10T10:00:00")

    beds24.bookings[1]["status"] = "cancelled"
    await move()
    assert access.visitors == {}


async def test_removed_after_departure_with_offsets(hass, access, start, move):
    await start(
        guest(1, "2027-01-02", "2027-01-03"),
        assignments=[
            assignment("a", ["eg"], ["door:d1"], start_offset=-60, end_offset=30)
        ],
    )
    (visitor,) = access.visitors.values()
    assert visitor["start_time"] == ts("2027-01-02T14:00:00")
    assert visitor["end_time"] == ts("2027-01-03T11:30:00")
    await move("2027-01-03 11:20:00")
    assert access.by_booking() == {"1": ("4711", ["d1"])}
    await move("2027-01-03 11:40:00")
    assert access.visitors == {}


async def test_running_stay_created_from_now(access, start):
    await start(guest(1, "2026-12-30", "2027-01-03"))
    (visitor,) = access.visitors.values()
    assert visitor["start_time"] >= ts("2027-01-01T12:00:00")


async def test_foreign_visitors_untouched(access, start, move):
    access.visitors["x"] = {"id": "x", "remarks": "Handwerker", "resources": []}
    await start(guest(1, "2027-01-05", "2027-01-08"))
    await move()
    assert access.visitors["x"]["remarks"] == "Handwerker"
    assert len(access.visitors) == 2


async def test_outages(hass, beds24, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    # UniFi Access fällt aus, die Änderung wird nachgeholt.
    access.down = True
    beds24.set(guest(1, "2027-01-05", "2027-01-09"))
    await move()
    assert problem(hass) == "on"
    access.down = False
    await move()
    assert problem(hass) == "off"
    assert access.visitors["v1"]["end_time"] == ts("2027-01-09T11:00:00")

    # Beds24 fällt aus.
    access.writes.clear()
    beds24.fail = 500
    await move()
    # Beds24 oder die Buchungssteuerung wird entladen: Stand unbekannt.
    assert await hass.config_entries.async_unload("beds24")
    await move()
    assert await hass.config_entries.async_unload("control")
    await move()
    assert access.writes == []
    assert problem(hass) == "on"


async def test_unknown_calendar_blocks_orphan_delete(hass, access, start, move):
    """Leerer Buchungsstand ohne geladenen Kalender ist kein Storno."""
    await start(guest(1, "2027-01-05", "2027-01-08"))
    assert await hass.config_entries.async_unload("beds24")
    entry = hass.config_entries.async_get_entry("control")
    entry.runtime_data.engine.stays.clear()
    await move()
    assert len(access.visitors) == 1


async def test_adopts_after_lost_store(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    manager = hass.config_entries.async_get_entry("access").runtime_data
    assert await hass.config_entries.async_unload("access")
    await manager.async_remove_store()
    # Diese Fassung überschreibt vorhandene PINs nicht.
    access.overwrite_pin = False
    assert await hass.config_entries.async_setup("access")
    await move()
    assert list(access.visitors) == ["v1"]
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    assert states(hass) == {"1": "active"}


async def test_restart_keeps_visitors(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    access.writes.clear()
    assert await hass.config_entries.async_reload("access")
    await move()
    assert access.writes == []


async def test_missing_and_invalid_pin(hass, beds24, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08", pin=None))
    assert access.visitors == {}
    assert states(hass) == {"1": "pin_missing"}
    assert issues(hass) == set()
    await move("2027-01-04 09:00:00")
    assert issues(hass) == {"pin_missing"}
    assert problem(hass) == "on"

    beds24.set(guest(1, "2027-01-05", "2027-01-08", pin="4711"))
    await move()
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    assert issues(hass) == set()

    # Gelöschte oder unbrauchbare PIN sperrt niemanden aus, Zeiten folgen trotzdem.
    beds24.set(guest(1, "2027-01-05", "2027-01-09", pin="12a4"))
    await move()
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    assert access.visitors["v1"]["end_time"] == ts("2027-01-09T11:00:00")
    assert issues(hass) == {"pin_invalid"}


async def test_pin_swap(beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08", pin="1111"),
        guest(2, "2027-01-05", "2027-01-08", pin="2222", room=11),
    )
    beds24.set(
        guest(1, "2027-01-05", "2027-01-08", pin="2222"),
        guest(2, "2027-01-05", "2027-01-08", pin="1111", room=11),
    )
    await move()
    await move()
    assert access.by_booking() == {
        "1": ("2222", ["d1", "d3"]),
        "2": ("1111", ["d2", "d3"]),
    }


async def test_same_pin_conflict_and_waiting(hass, beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08"),
        guest(2, "2027-01-06", "2027-01-09", room=11),
        guest(3, "2027-01-20", "2027-01-22"),
    )
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    assert states(hass) == {"1": "active", "2": "pin_conflict", "3": "waiting"}
    assert issues(hass) == {"pin_conflict"}

    # Eine frühere Buchung bekommt die PIN, die spätere wartet dann.
    beds24.set(
        guest(3, "2027-01-20", "2027-01-22"), guest(4, "2027-01-10", "2027-01-12")
    )
    await move()
    assert list(access.by_booking()) == ["4"]
    await move("2027-01-12 11:10:00")
    assert access.by_booking() == {"3": ("4711", ["d1", "d3"])}


async def test_group_booking_shares_one_visitor(hass, beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08"),
        guest(2, "2027-01-05", "2027-01-08", pin=None, room=11, masterId=1),
    )
    assert access.by_booking() == {"1": ("4711", ["d1", "d2", "d3"])}
    assert states(hass) == {"1": "active", "2": "active"}
    # Unterschiedliche Abreise: keine Tür über das Ende hinaus öffnen.
    beds24.bookings[2]["departure"] = "2027-01-12"
    await move()
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    assert states(hass)["2"] == "pin_conflict"


async def test_rejected_pin(hass, beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08", pin="9999"),
        guest(2, "2027-01-05", "2027-01-08", pin="2222", room=11),
    )
    # Die PIN gehört einer Person im Team. Buchung 2 bleibt davon unberührt.
    assert states(hass) == {"1": "rejected", "2": "active"}
    assert issues(hass) == {"rejected"}
    assert problem(hass) == "on"
    access.writes.clear()
    await move()
    assert access.writes == []
    beds24.bookings[1]["infoItems"][0]["text"] = "3333"
    await move()
    assert access.by_booking()["1"][0] == "3333"

    # Bei einer abgelehnten Änderung gilt die bisherige PIN weiter.
    beds24.bookings[1]["infoItems"][0]["text"] = "9999"
    await move()
    assert access.by_booking()["1"][0] == "3333"
    assert states(hass)["1"] == "rejected"


async def test_manual_changes_are_reverted(access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    await move()
    access.visitors["v1"]["end_time"] += 86400
    access.pins.pop("v1")
    await move()
    assert access.visitors["v1"]["end_time"] == ts("2027-01-08T11:00:00")
    assert access.pins["v1"] == "4711"
    del access.visitors["v1"]
    access.pins.pop("v1")
    await move()
    assert access.by_booking() == {"1": ("4711", ["d1", "d3"])}
    access.visitors["v2"]["status"] = 4
    await move()
    assert list(access.visitors) == ["v3"]


async def test_incomplete_list_and_paging(access, start, move):
    many = [
        guest(n, f"2027-02-{n:02}", f"2027-02-{n + 1:02}", pin=str(1000 + n))
        for n in range(1, 28)
    ]
    await start(*many)
    assert len(access.visitors) == 27
    access.hidden = {"v3"}
    access.writes.clear()
    await move()
    assert access.writes == []


async def test_dry_run_writes_nothing(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"), dry_run=True)
    assert access.writes == []
    assert states(hass) == {"1": "planned"}
    assert issues(hass) == {"dry_run"}
    hass.config_entries.async_update_entry(
        hass.config_entries.async_get_entry("access"), options={"dry_run": False}
    )
    await move()
    assert states(hass) == {"1": "active"}
    assert issues(hass) == set()


async def test_deleted_unit_keeps_access(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    control = hass.config_entries.async_get_entry("control")
    hass.config_entries.async_remove_subentry(control, "eg")
    await move()
    assert len(access.visitors) == 1
    assert issues(hass) == {"unit_missing"}
    # Die Zuordnung selbst zu entfernen ist eindeutig gewollt.
    entry = hass.config_entries.async_get_entry("access")
    hass.config_entries.async_remove_subentry(entry, "a_eg")
    await move()
    assert access.visitors == {}


async def test_pin_never_leaks(hass, access, start, caplog):
    await start(guest(1, "2027-01-05", "2027-01-08", pin="473625"), secret_keys=[])
    assert issues(hass) == {"pin_not_secret"}
    shown = [s for s in hass.states.async_all() if not s.entity_id.startswith("cal")]
    access_states = [s for s in shown if "turzugang" in s.entity_id]
    assert len(access_states) == 10
    assert "473625" not in str([s.as_dict() for s in access_states])
    own = [r.getMessage() for r in caplog.records if "booking_access" in r.name]
    assert "473625" not in str(own)


async def test_expired_token_starts_reauth(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    access.auth_error = "CODE_ACCESS_TOKEN_INVALID"
    await move()
    await move()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"
    configure = hass.config_entries.flow.async_configure
    result = await configure(flow["flow_id"], {"token": "neu"})
    assert result["errors"] == {"base": "invalid_auth"}
    access.auth_error = None
    result = await configure(flow["flow_id"], {"token": "neu"})
    assert result["reason"] == "reauth_successful"
    await move()
    assert problem(hass) == "off"


async def test_flows(hass, beds24, access, start, move):
    flows = hass.config_entries.flow
    access.down = True
    result = await flows.async_init("booking_access", context={"source": "user"})
    result = await flows.async_configure(result["flow_id"], CONNECTION)
    assert result["errors"] == {"base": "cannot_connect"}
    access.down = False
    result = await flows.async_configure(result["flow_id"], CONNECTION)
    entry = result["result"]
    assert entry.options == {"dry_run": True}

    sub = hass.config_entries.subentries
    init = (entry.entry_id, "assignment")
    result = await sub.async_init(init, context={"source": "user"})
    assert result["reason"] == "no_units"
    await shared.setup(
        hass, shared.beds24_entry(), shared.control_entry(shared.unit("eg", "c.x"))
    )
    result = await sub.async_init(init, context={"source": "user"})
    data = {
        "name": "EG",
        "units": ["eg"],
        "resources": [],
        "pin_key": "PIN",
        "start_offset": -30,
        "end_offset": 0,
    }
    result = await sub.async_configure(result["flow_id"], data)
    assert result["errors"] == {"resources": "required"}
    data["resources"] = ["door:d1", "door_group:g1"]
    result = await sub.async_configure(result["flow_id"], data)
    assert result["type"] == "create_entry"
    (subentry,) = entry.subentries.values()
    assert subentry.data["pin_key"] == "pin"

    result = await sub.async_init(
        init,
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
    )
    data["resources"] = ["door:d2"]
    result = await sub.async_configure(result["flow_id"], data)
    assert result["reason"] == "reconfigure_successful"

    result = await flows.async_init(
        "booking_access",
        context={"source": "reconfigure", "entry_id": entry.entry_id},
    )
    result = await flows.async_configure(result["flow_id"], CONNECTION)
    assert result["reason"] == "reconfigure_successful"

    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(result["flow_id"], {"dry_run": False})
    assert entry.options == {"dry_run": False}
    await hass.async_block_till_done()


def test_translations_match():
    import json

    folder = Path(__file__).parents[1] / "custom_components/booking_access/translations"

    def keys(value, prefix=""):
        if not isinstance(value, dict):
            return {prefix}
        return {k for key, v in value.items() for k in keys(v, f"{prefix}.{key}")}

    de, en = (json.loads((folder / f"{n}.json").read_text()) for n in ("de", "en"))
    assert keys(de) == keys(en)


def rows(hass):
    registry = er.async_get(hass)
    found = []
    for number in range(1, 7):
        entity_id = registry.async_get_entity_id(
            "sensor", "booking_access", f"access_upcoming_{number}"
        )
        found.append(hass.states.get(entity_id))
    return found


def pending(hass):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", "booking_access", "access_pending_changes"
    )
    return hass.states.get(entity_id).state


async def check(hass, **data):
    result = await hass.services.async_call(
        "booking_access", "check_accesses", data, blocking=True, return_response=True
    )
    return result["Türzugang"]


async def test_preview_in_dry_run(hass, beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08", pin="473625"),
        guest(2, "2027-01-06", "2027-01-09", pin=None, room=11),
        guest(3, "2027-01-20", "2027-01-22", pin="473625"),
        dry_run=True,
        assignments=[
            assignment("a_eg", ["eg"], ["door:d1", "door:weg"], start_offset=-60),
            assignment("a_og", ["og"], ["door_group:g1"]),
        ],
    )
    shown = rows(hass)
    assert [s.state for s in shown] == [
        "05.01. 14:00 bis 08.01. 11:00: würde angelegt · "
        "Haus - Tür 1, nicht mehr vorhanden (door:weg)",
        "06.01. 15:00 bis 09.01. 11:00: PIN fehlt, kein Zugang · Alle (Gruppe)",
        "20.01. 14:00 bis 22.01. 11:00: wartet, PIN noch belegt · "
        "Haus - Tür 1, nicht mehr vorhanden (door:weg)",
        "keiner",
        "keiner",
        "keiner",
    ]
    assert shown[0].attributes["booking_id"] == "1"
    assert shown[0].attributes["units"] == ["EG"]
    assert pending(hass) == "1"

    result = await check(hass)
    assert result["test_mode"] is True
    assert [b["booking_id"] for b in result["bookings"]] == ["1", "2", "3"]
    result = await check(hass, booking_id="1")
    (row,) = result["bookings"]
    assert (row["start"], row["end"]) == ("05.01.2027 14:00", "08.01.2027 11:00")
    assert (row["status"], row["pin"]) == ("würde angelegt", "vorhanden")
    result = await check(hass, date="2027-01-09")
    assert [b["booking_id"] for b in result["bookings"]] == ["2"]
    assert "Buchung prüfen" in (await check(hass, booking_id="77"))["hint"]

    everything = str([s.as_dict() for s in shown]) + str(await check(hass))
    assert "473625" not in everything
    assert "Muster" not in everything
    assert access.writes == []


async def test_preview_when_active(hass, beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08", pin="9999"),
        guest(2, "2027-01-05", "2027-01-08", pin="2222", room=11),
        guest(3, "2027-01-05", "2027-01-08", pin="2222", masterId=2),
    )
    result = {b["booking_id"]: b for b in (await check(hass))["bookings"]}
    assert result["1"]["status"] == "von UniFi Access abgelehnt (CODE_PIN_TEST)"
    assert result["2"]["status"] == result["3"]["status"] == "angelegt"
    assert result["2"]["shared_with"] == ["3"]
    # Abschalten zeigt vorab, was gelöscht würde.
    hass.config_entries.async_update_entry(
        hass.config_entries.async_get_entry("access"), options={"dry_run": True}
    )
    await move()
    beds24.bookings[1]["status"] = "cancelled"
    await move()
    assert (await check(hass))["removed"] == {"1": "würde gelöscht"}
    assert pending(hass) == "1"
    assert len(access.visitors) == 2


async def test_check_names_missing_assignment(hass, start):
    await start(
        guest(1, "2027-01-05", "2027-01-08", room=11),
        assignments=[assignment("a", ["eg"], ["door:d1"])],
    )
    result = await check(hass, booking_id="1")
    assert result["without_access"] == {"1": "Für OG gibt es keine Türzuordnung."}


@pytest.mark.parametrize(
    ("summary", "data", "expected"),
    [
        ("Anna Muster", {}, ("Anna", "Muster")),
        ("Anna Maria Luise Muster", {}, ("Anna Maria Luise", "Muster")),
        ("Jan Peter van der Berg", {}, ("Jan Peter", "van der Berg")),
        ("anna maria muster", {}, ("anna maria", "muster")),
        ("Muster", {}, ("Muster", "7")),
        (
            "Ana García López",
            {"first_name": "Ana", "last_name": "García López"},
            ("Ana", "García López"),
        ),
        ("Muster", {"last_name": "Muster"}, ("Muster", "7")),
    ],
)
def test_split_name(summary, data, expected):
    from types import SimpleNamespace

    from custom_components.booking_access.plan import split_name

    stay = SimpleNamespace(booking_id="7", summary=summary, data=data)
    assert split_name(stay) == expected


async def test_existing_visitor_gets_corrected_name(hass, access, start, move):
    """Bis 0.2.0 standen weitere Vornamen im Nachnamen."""
    await start(guest(1, "2027-01-05", "2027-01-08", firstName="Anna Maria"))
    manager = hass.config_entries.async_get_entry("access").runtime_data
    manager.records["1"]["name"] = "Anna Maria Muster"
    access.visitors["v1"].update(first_name="Anna", last_name="Maria Muster")
    await move()
    (visitor,) = access.visitors.values()
    assert visitor["first_name"] == "Anna Maria"
    assert visitor["last_name"] == "Muster"
    assert access.pins["v1"] == "4711"


async def qr(hass, booking_id="1"):
    from custom_components.booking_access.api import async_get_qr_code

    return await async_get_qr_code(hass, booking_id)


def qr_folder(hass):
    return Path(hass.config.path(".storage", "booking_access_qr", "access"))


@pytest.fixture(autouse=True)
def _clean_qr(hass):
    import shutil

    shutil.rmtree(qr_folder(hass), ignore_errors=True)
    yield
    shutil.rmtree(qr_folder(hass), ignore_errors=True)


async def test_qr_lifecycle(hass, beds24, access, start, move):
    await start(
        guest(1, "2027-01-05", "2027-01-08"),
        guest(2, "2027-01-05", "2027-01-08", room=11, masterId=1),
    )
    assert await qr(hass) == PNG + b"v1-1"
    # Teil einer Gruppe: derselbe Gastnutzer, derselbe Code.
    assert await qr(hass, "2") == PNG + b"v1-1"
    assert await qr(hass, "3") is None
    (file,) = qr_folder(hass).iterdir()
    assert (file.name, file.stat().st_mode & 0o777) == ("1.png", 0o600)
    assert (await check(hass))["bookings"][0]["qr_code"] == "vorhanden"

    # Geänderte Zeiten: neu geholt, aber nicht neu zugewiesen.
    beds24.bookings[1]["departure"] = beds24.bookings[2]["departure"] = "2027-01-09"
    await move()
    assert access.qr == {"v1": 1}
    assert await qr(hass) == PNG + b"v1-1"
    # Verlorene Datei wird ersetzt.
    file.unlink()
    await move()
    assert access.qr == {"v1": 1}
    assert await qr(hass) == PNG + b"v1-1"
    # Neuer Gastnutzer, neuer Code.
    del access.visitors["v1"]
    access.pins.clear()
    await move()
    assert await qr(hass) == PNG + b"v2-1"

    beds24.bookings[1]["status"] = beds24.bookings[2]["status"] = "cancelled"
    await move()
    assert await qr(hass) is None
    assert list(qr_folder(hass).iterdir()) == []


@pytest.mark.parametrize(
    ("error", "status"), [("CODE_UNAUTHORIZED", None), (None, 404), ("CODE_X", None)]
)
async def test_qr_failure_keeps_pins(hass, access, start, move, error, status):
    access.qr_error, access.qr_status = error, status
    await start(
        guest(1, "2027-01-05", "2027-01-08"),
        guest(2, "2027-01-05", "2027-01-08", pin="2222", room=11),
    )
    assert [pin for pin, _ in access.by_booking().values()] == ["4711", "2222"]
    assert issues(hass) == {"qr_failed"}
    assert problem(hass) == "off"
    # Kein neuer Token-Dialog, die PINs funktionieren ja.
    assert hass.config_entries.flow.async_progress() == []
    access.writes.clear()
    await move()
    assert access.writes == []
    assert issues(hass) == {"qr_failed"}
    access.qr_error = access.qr_status = None
    await move(minutes=61)
    assert await qr(hass) and await qr(hass, "2")
    assert issues(hass) == set()


async def test_qr_kept_when_adopted(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    manager = hass.config_entries.async_get_entry("access").runtime_data
    assert await hass.config_entries.async_unload("access")
    await manager.async_remove_store()
    assert not qr_folder(hass).exists()
    assert await hass.config_entries.async_setup("access")
    await move()
    # Ein verschickter Code bleibt gültig.
    assert access.qr == {"v1": 1}
    assert await qr(hass) == PNG + b"v1-1"


async def test_qr_for_accesses_of_older_version(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    manager = hass.config_entries.async_get_entry("access").runtime_data
    for key in ("qr", "qr_saved"):
        del manager.records["1"][key]
    access.qr.clear()
    await move()
    assert await qr(hass) == PNG + b"v1-1"


async def test_no_qr_in_dry_run(access, start):
    await start(guest(1, "2027-01-05", "2027-01-08"), dry_run=True)
    assert access.qr == {}


async def test_qr_image_entities(hass, access, start, move):
    await start(guest(1, "2027-01-05", "2027-01-08"))
    registry = er.async_get(hass)
    images = [e for e in registry.entities.values() if e.domain == "image"]
    assert len(images) == 6
    assert all(e.disabled_by for e in images)
    ids = [
        registry.async_get_entity_id(
            "image", "booking_access", f"access_upcoming_qr_{number}"
        )
        for number in (1, 2)
    ]
    for entity_id in ids:
        registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload("access")
    await move()
    assert hass.states.get(ids[0]).state.startswith("2027-01-01T")
    assert hass.states.get(ids[1]).state == "unavailable"
    image = await async_get_image(hass, ids[0])
    assert (image.content_type, image.content) == ("image/png", PNG + b"v1-1")


async def test_accesses_for_other_modules(hass, beds24, access, start, move):
    from custom_components.booking_access.api import async_get_accesses

    assert async_get_accesses(hass) is None
    await start(guest(1, "2027-01-05", "2027-01-08"))
    info = async_get_accesses(hass)["1"]
    assert info.end.timestamp() == ts("2027-01-08 11:00")
    assert info.qr_saved
    # Bei einer Störung ist der Stand unbekannt, nicht leer.
    access.down = True
    await move()
    assert async_get_accesses(hass) is None
    access.down = False
    beds24.bookings[1]["status"] = "cancelled"
    await move()
    assert async_get_accesses(hass) == {}
    await hass.config_entries.async_unload("access")
    assert async_get_accesses(hass) is None
