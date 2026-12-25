"""Modul 3.4 und 3.6: Sprache und Eigentümermodus."""

from __future__ import annotations

from unittest.mock import patch

from base import (
    beds24_entry,
    booking,
    calendar_subentry,
    control_entry,
    setup,
    unit,
)
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.booking_display.logic import parse_language
from homeassistant.components.frontend.storage import async_user_store
from homeassistant.helpers import entity_registry as er, issue_registry as ir

FIELDS = ["sprache=info:SPRACHE", "eigentuemer=info:EIGENTUEMER"]


def info(**codes):
    return {"infoItems": [{"code": k.upper(), "text": v} for k, v in codes.items()]}


def interface(key, unit_id, users=(), **data):
    return {
        "subentry_id": key,
        "subentry_type": "interface",
        "title": key,
        "unique_id": None,
        "data": {
            "unit": unit_id,
            "users": list(users),
            "language_key": "sprache",
            "default_language": "de",
            "fallback_language": "en",
            "lead": 0,
            "owner_key": "eigentuemer",
            "owner_values": [],
            **data,
        },
    }


def display_entry(*subentries):
    return MockConfigEntry(
        domain="booking_display",
        entry_id="display",
        title="Buchungsanzeige",
        subentries_data=list(subentries),
    )


def base_entries():
    return (
        beds24_entry(
            calendar_subentry("EG", ["10"], FIELDS),
            calendar_subentry("OG", ["11"], FIELDS),
        ),
        control_entry(unit("eg", "calendar.eg"), unit("og", "calendar.og")),
    )


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture
def move(hass, freezer):
    async def _move(target):
        freezer.move_to(f"{target}+01:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    return _move


@pytest.fixture
async def user(hass):
    return (await hass.auth.async_create_user("Display EG")).id


@pytest.fixture
def show(hass):
    """Sprache und Eigentümermodus, wie sie das Dashboard sieht."""

    def _show(key="d"):
        registry = er.async_get(hass)
        return tuple(
            hass.states.get(
                registry.async_get_entity_id(p, "booking_display", f"{key}_{k}")
            ).state
            for p, k in (("sensor", "language"), ("binary_sensor", "owner_mode"))
        )

    return _show


async def profile(hass, user_id):
    return (await async_user_store(hass, user_id)).data.get("language")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("de", "de"),
        (" DE ", "de"),
        ("de_AT", "de"),
        ("Deutsch", "de"),
        ("pt-br", "pt-BR"),
        ("en-gb", "en-GB"),
        ("no", "nb"),
        ("zh", "zh-Hans"),
        ("zh-TW", "zh-Hant"),
        ("klingonisch", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_language(text, code):
    assert parse_language(text) == code


async def test_stay_sets_and_resets(hass, beds24, move, user, show):
    store = await async_user_store(hass, user)
    await store.async_set_item("language", {"language": "fr", "time_format": "24"})
    pushed = []
    store.async_subscribe("language", lambda: pushed.append(store.data["language"]))
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", **info(sprache="Englisch")),
        booking(2, "2027-01-08", "2027-01-10", **info(eigentuemer="ja")),
        booking(
            3, "2027-01-10", "2027-01-12", **info(sprache="xx", eigentuemer="nein")
        ),
    )
    await setup(hass, *base_entries(), display_entry(interface("d", "eg", [user])))
    assert show() == ("de", "off")
    await move("2027-01-05 14:59:59")
    assert show() == ("de", "off")
    await move("2027-01-05 15:00:00")
    assert show() == ("en", "off")
    # Übrige Einstellungen des Profils bleiben, offene Displays erfahren es.
    assert await profile(hass, user) == {"language": "en", "time_format": "24"}
    assert [p["language"] for p in pushed] == ["de", "en"]
    await move("2027-01-08 11:00:00")
    assert show() == ("de", "off")
    await move("2027-01-08 15:00:00")
    assert show() == ("de", "on")
    await move("2027-01-10 11:00:00")
    assert show() == ("de", "off")
    await move("2027-01-10 15:00:00")
    assert show() == ("en", "off")
    await move("2027-01-12 11:00:00")
    assert show() == ("de", "off")
    assert (await profile(hass, user))["language"] == "de"


async def test_change_and_cancel_during_stay(hass, beds24, move, user, show):
    beds24.set(booking(1, "2027-01-05", "2027-01-08", **info(sprache="fr")))
    await setup(hass, *base_entries(), display_entry(interface("d", "eg", [user])))
    await move("2027-01-05 15:00:00")
    assert show() == ("fr", "off")
    beds24.bookings[1].update(info(sprache="it", eigentuemer="1"))
    await move("2027-01-05 16:00:00")
    assert show() == ("it", "on")
    beds24.bookings[1]["status"] = "cancelled"
    await move("2027-01-05 17:00:00")
    assert show() == ("de", "off")
    assert (await profile(hass, user))["language"] == "de"


async def test_guest_choice_survives_until_next_booking(hass, beds24, move, user):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", **info(sprache="en")),
        booking(2, "2027-01-08", "2027-01-10", **info(sprache="en")),
    )
    await setup(hass, *base_entries(), display_entry(interface("d", "eg", [user])))
    await move("2027-01-05 15:00:00")
    store = await async_user_store(hass, user)
    await store.async_set_item("language", {"language": "nl"})
    await move("2027-01-06 15:00:00")
    assert await hass.config_entries.async_reload("display")
    await hass.async_block_till_done()
    assert (await profile(hass, user))["language"] == "nl"
    await move("2027-01-08 15:00:00")
    assert (await profile(hass, user))["language"] == "en"


async def test_lead_waits_for_departure(hass, beds24, move, show):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", **info(sprache="fr")),
        booking(2, "2027-01-08", "2027-01-10", **info(sprache="it", eigentuemer="ja")),
    )
    await setup(hass, *base_entries(), display_entry(interface("d", "eg", lead=300)))
    await move("2027-01-05 09:59:00")
    assert show() == ("de", "off")
    await move("2027-01-05 10:00:00")
    assert show() == ("fr", "off")
    await move("2027-01-08 10:30:00")
    assert show() == ("fr", "off")
    # Der Eigentümermodus wartet immer bis zur Anreise.
    await move("2027-01-08 11:00:00")
    assert show() == ("it", "off")
    await move("2027-01-08 15:00:00")
    assert show() == ("it", "on")


async def test_units_are_independent_and_guest_wins(hass, beds24, move, show):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", **info(eigentuemer="Eigentümer")),
        booking(2, "2027-01-05", "2027-01-08", room=11, **info(sprache="es")),
        booking(3, "2027-01-06", "2027-01-07", **info(sprache="pl")),
    )
    displays = display_entry(
        interface("d", "eg", owner_values=["eigentümer"]),
        interface("o", "og", owner_values=["eigentümer"]),
    )
    await setup(hass, *base_entries(), displays)
    await move("2027-01-05 15:00:00")
    assert (show("d"), show("o")) == (("de", "on"), ("es", "off"))
    await move("2027-01-06 15:00:00")
    assert show("d") == ("pl", "off")
    await move("2027-01-07 11:00:00")
    assert show("d") == ("de", "on")


async def test_unknown_state_changes_nothing(hass, beds24, move, user, show):
    beds24.set(booking(1, "2027-01-05", "2027-01-08", **info(sprache="fr")))
    await setup(hass, *base_entries(), display_entry(interface("d", "eg", [user])))
    await move("2027-01-05 15:00:00")
    assert await hass.config_entries.async_unload("control")
    assert await hass.config_entries.async_reload("display")
    await hass.async_block_till_done()
    assert show() == ("unavailable", "unavailable")
    assert (await profile(hass, user))["language"] == "fr"
    assert await hass.config_entries.async_setup("control")
    await hass.async_block_till_done()
    assert show() == ("fr", "off")


async def test_missing_unit_and_deleted_user(hass, beds24, user, show):
    source, control = base_entries()
    await setup(hass, source, control, display_entry(interface("d", "eg", ["weg"])))
    assert show() == ("de", "off")
    hass.config_entries.async_remove_subentry(control, "eg")
    await hass.async_block_till_done()
    assert show() == ("unavailable", "unavailable")
    assert ir.async_get(hass).async_get_issue("booking_display", "unit_missing_d")


async def test_profile_failure_keeps_sensors(hass, beds24, move, user, show):
    beds24.set(booking(1, "2027-01-05", "2027-01-08", **info(sprache="fr")))
    target = "homeassistant.components.frontend.storage.async_user_store"
    with patch(target, side_effect=TypeError):
        await setup(hass, *base_entries(), display_entry(interface("d", "eg", [user])))
        await move("2027-01-05 15:00:00")
    assert show() == ("fr", "off")
    issues = ir.async_get(hass)
    assert issues.async_get_issue("booking_display", "profile_not_writable")
    # Der nächste Abgleich holt es nach.
    await move("2027-01-05 15:10:00")
    hass.config_entries.async_get_entry("display").runtime_data.async_update()
    await hass.async_block_till_done()
    assert (await profile(hass, user))["language"] == "fr"
    assert not issues.async_get_issue("booking_display", "profile_not_writable")


async def test_flows(hass, beds24, user, show):
    await setup(hass, *base_entries())
    flow = await hass.config_entries.flow.async_init(
        "booking_display", context={"source": "user"}
    )
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    entry = flow["result"]
    await hass.async_block_till_done()
    subentries = hass.config_entries.subentries

    async def submit(context, data):
        flow = await subentries.async_init(
            (entry.entry_id, "interface"), context=context
        )
        assert flow["type"] == "form"
        flow = await subentries.async_configure(flow["flow_id"], data)
        await hass.async_block_till_done()
        return flow

    data = {
        "name": "Display EG",
        "unit": "eg",
        "users": [user],
        "language_key": "sprache",
        "default_language": "de",
        "fallback_language": "en",
        "lead": 0,
    }
    assert (await submit({"source": "user"}, data))["type"] == "create_entry"
    (key,) = entry.subentries
    assert show(key) == ("de", "off")
    flow = await submit({"source": "user"}, {**data, "unit": "og"})
    assert flow["errors"] == {"users": "user_taken"}
    flow = await submit(
        {"source": "reconfigure", "subentry_id": key},
        {**data, "default_language": "nl"},
    )
    assert flow["reason"] == "reconfigure_successful"
    assert show(key) == ("nl", "off")
    assert (await profile(hass, user))["language"] == "nl"
