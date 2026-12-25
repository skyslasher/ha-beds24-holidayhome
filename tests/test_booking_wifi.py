"""Modul 3.5: WLAN-Passwort je Buchung."""

from __future__ import annotations

import copy
import io
import json
import re

from PIL import Image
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
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.booking_wifi.rotation import new_password
from custom_components.booking_wifi.words import WORDS
from homeassistant.components.image import async_get_image
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir

HOST = "192.168.1.1"
OLD = "altes-start-passwort"
THREE_WORDS = re.compile(r"[a-z]{4,8}(-[a-z]{4,8}){2}")


class FakeUnifi:
    """Antwortet wie die UniFi-Network-API, soweit das Modul sie nutzt."""

    def __init__(self):
        self.sites = [{"id": "s1", "internalReference": "default", "name": "Default"}]
        self.wifis = {}
        self.puts = []
        self.fail = None
        self.lose_answer = False
        self.masked = False
        self.add("w1", "Gast EG")
        self.add("w2", "Gast OG")

    def add(self, key, name, security="WPA2_PERSONAL", **extra):
        self.wifis[key] = {
            "type": "STANDARD",
            "id": key,
            "name": name,
            "metadata": {"origin": "USER_DEFINED"},
            "enabled": True,
            "hideName": False,
            "clientIsolationEnabled": True,
            "broadcastingFrequenciesGHz": [2.4, 5],
            "securityConfiguration": {
                "type": security,
                "passphrase": OLD,
                "pmfMode": "OPTIONAL",
                **extra,
            },
        }

    def password(self, key="w1"):
        return self.wifis[key]["securityConfiguration"]["passphrase"]

    async def __call__(self, method, url, data):
        def answer(status=200, body=None):
            return AiohttpClientMockResponse(method, url, status=status, json=body)

        if self.fail:
            return answer(self.fail, {"code": "api.fail", "message": "geheim"})
        path = url.path.removeprefix("/proxy/network/integration/v1")
        if path == "/sites":
            return answer(body=self._page(self.sites, url))
        if path == "/sites/s1/wifi/broadcasts":
            items = [{"id": w["id"], "name": w["name"]} for w in self.wifis.values()]
            return answer(body=self._page(items, url))
        key = path.removeprefix("/sites/s1/wifi/broadcasts/")
        if key not in self.wifis:
            return answer(404, {})
        if method.lower() == "put":
            assert "id" not in data and "metadata" not in data
            self.puts.append((key, copy.deepcopy(data)))
            self.wifis[key].update(copy.deepcopy(data))
            if self.lose_answer:
                raise TimeoutError
        body = copy.deepcopy(self.wifis[key])
        if self.masked:
            body["securityConfiguration"]["passphrase"] = "********"
        return answer(body=body)

    @staticmethod
    def _page(items, url):
        start = int(url.query["offset"])
        part = items[start : start + 1]  # erzwingt mehrere Seiten
        return {
            "offset": start,
            "limit": 1,
            "count": len(part),
            "totalCount": len(items),
            "data": part,
        }


@pytest.fixture
def unifi(aioclient_mock):
    fake = FakeUnifi()
    pattern = re.compile(rf"https://{re.escape(HOST)}/.*")
    aioclient_mock.get(pattern, side_effect=fake)
    aioclient_mock.put(pattern, side_effect=fake)
    return fake


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture
def move(hass, freezer):
    async def _move(target):
        freezer.move_to(f"2027-01-{target}:00+01:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    return _move


def wifi(key, units, delay=30):
    return {
        "subentry_id": f"sub_{key}",
        "subentry_type": "wifi",
        "title": key,
        "unique_id": key,
        "data": {"wifi_id": key, "units": units, "delay": delay},
    }


def wifi_entry(*subentries):
    return MockConfigEntry(
        domain="booking_wifi",
        entry_id="wlan",
        title="UniFi Default",
        unique_id="s1",
        data={
            "host": HOST,
            "api_key": "k",
            "verify_ssl": False,
            "site_id": "s1",
        },
        subentries_data=list(subentries),
    )


async def start(hass, *subentries):
    entry = wifi_entry(*subentries)
    await setup(
        hass,
        beds24_entry(calendar_subentry("EG", ["10"]), calendar_subentry("OG", ["11"])),
        control_entry(unit("eg", "calendar.eg"), unit("og", "calendar.og")),
        entry,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def entity(hass, domain, name, key="w1"):
    return er.async_get(hass).async_get_entity_id(
        domain, "booking_wifi", f"sub_{key}_{name}"
    )


def issues(hass):
    return {i for d, i in ir.async_get(hass).issues if d == "booking_wifi"}


def test_password():
    assert len(WORDS) == len(set(WORDS)) >= 700
    assert all(re.fullmatch("[a-z]{4,8}", word) for word in WORDS)
    for _ in range(200):
        password = new_password()
        assert THREE_WORDS.fullmatch(password) and len(set(password.split("-"))) == 3


async def test_changes_between_guests(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"), booking(2, "2027-01-05", "2027-01-08")
    )
    before = copy.deepcopy(unifi.wifis["w1"])
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    await move("05 11:00")
    assert unifi.puts == []  # Wartezeit nach der Abreise
    await move("05 11:30")
    first = unifi.password()
    assert THREE_WORDS.fullmatch(first)
    before["securityConfiguration"]["passphrase"] = first
    assert unifi.wifis["w1"] == before  # sonst nichts verändert
    for moment in ("05 15:00", "06 12:00", "08 11:00"):
        await move(moment)
        assert len(unifi.puts) == 1
    await move("08 11:30")
    assert len(unifi.puts) == 2 and unifi.password() != first
    await move("09 12:00")
    assert len(unifi.puts) == 2
    state = hass.states.get(entity(hass, "sensor", "last_rotation"))
    assert state.state == "2027-01-08T10:30:00+00:00"


async def test_setup_changes_nothing(hass, beds24, unifi, move):
    beds24.set(booking(1, "2026-12-30", "2027-01-05"))
    await start(hass, wifi("w1", ["eg"]))
    assert unifi.puts == []
    image = await async_get_image(hass, entity(hass, "image", "qr_code"))
    assert image.content.startswith(b"\x89PNG")


async def test_shared_wifi_waits_for_everyone(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"),
        booking(2, "2027-01-03", "2027-01-07", room=11),
    )
    await start(hass, wifi("w1", ["eg", "og"]), wifi("w2", ["og"]))
    for moment in ("02 15:00", "03 15:00", "05 12:00", "06 12:00"):
        await move(moment)
        assert unifi.puts == []
    await move("07 11:30")
    assert sorted(key for key, _ in unifi.puts) == ["w1", "w2"]
    assert unifi.password("w1") != unifi.password("w2")


async def test_next_arrival_ends_the_delay(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"), booking(2, "2027-01-05", "2027-01-08")
    )
    await start(hass, wifi("w1", ["eg"], delay=600))
    await move("02 15:00")
    await move("05 14:59")
    assert unifi.puts == []
    await move("05 15:00")
    assert len(unifi.puts) == 1


async def test_cancelled_and_extended(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"), booking(2, "2027-01-10", "2027-01-12")
    )
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    beds24.bookings[2]["status"] = "cancelled"  # nie da gewesen
    beds24.bookings[1]["departure"] = "2027-01-06"
    await move("03 12:00")
    await move("05 12:00")
    assert unifi.puts == []
    beds24.bookings[1]["status"] = "cancelled"  # während des Aufenthalts
    await move("05 13:00")
    assert len(unifi.puts) == 1


async def test_retry_issue_and_late_change(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"), booking(2, "2027-01-05", "2027-01-08")
    )
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    unifi.fail = 503
    for moment in ("05 11:30", "05 11:36", "05 11:42", "05 11:48"):
        await move(moment)
    assert issues(hass) == {"rotation_failed_sub_w1"}
    image = await async_get_image(hass, entity(hass, "image", "qr_code"))
    assert image.content  # letzter Stand bleibt sichtbar
    unifi.fail = None
    await move("05 15:30")  # Gast ist gerade erst da
    assert len(unifi.puts) == 1
    assert issues(hass) == set()


async def test_does_not_disconnect_a_settled_guest(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"), booking(2, "2027-01-05", "2027-01-08")
    )
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    unifi.fail = 503
    await move("05 11:30")
    await move("05 17:00")
    unifi.fail = None
    await move("05 17:10")
    assert unifi.puts == []
    assert "rotation_missed_sub_w1" in issues(hass)
    await move("08 11:30")
    assert len(unifi.puts) == 1
    assert issues(hass) == set()


async def test_lost_answer_keeps_one_password(hass, beds24, unifi, move):
    beds24.set(booking(1, "2027-01-02", "2027-01-05"))
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    unifi.lose_answer = True
    await move("05 11:30")
    password = unifi.password()
    assert password != OLD
    await move("05 11:36")
    assert unifi.password() == password and len(unifi.puts) == 1


async def test_lost_answer_noticed_late(hass, beds24, unifi, move):
    beds24.set(
        booking(1, "2027-01-02", "2027-01-05"), booking(2, "2027-01-05", "2027-01-08")
    )
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    unifi.lose_answer = True
    await move("05 11:30")
    unifi.lose_answer, unifi.fail = False, 503
    password = unifi.password()
    await move("05 17:00")
    unifi.fail = None
    await move("05 17:10")
    assert unifi.password() == password and issues(hass) == set()
    await move("08 11:30")
    assert unifi.password() != password  # der nächste Gast bekommt ein eigenes


async def test_outage_of_home_assistant(hass, beds24, unifi, move, freezer):
    beds24.set(booking(1, "2027-01-02", "2027-01-05"))
    entry = await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await move("06 12:00")
    assert unifi.puts == []
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(unifi.puts) == 1


async def test_unknown_bookings_change_nothing(hass, beds24, unifi, move):
    beds24.set(booking(1, "2027-01-02", "2027-01-05"))
    await start(hass, wifi("w1", ["eg"]))
    await move("02 15:00")
    assert await hass.config_entries.async_unload("control")
    await move("05 12:00")
    assert unifi.puts == []


async def test_images_and_secrecy(hass, beds24, unifi, move, caplog):
    beds24.set(booking(1, "2027-01-02", "2027-01-05"))
    await start(hass, wifi("w1", ["eg"]))
    entity_id = entity(hass, "image", "qr_code")
    before = await async_get_image(hass, entity_id)
    state = hass.states.get(entity_id)
    await move("02 15:00")
    await move("05 11:30")
    after = await async_get_image(hass, entity_id)
    assert after.content != before.content
    assert hass.states.get(entity_id).state != state.state
    assert (
        hass.states.get(entity_id).attributes["entity_picture"]
        != state.attributes["entity_picture"]
    )
    card = await async_get_image(hass, entity(hass, "image", "card"))
    assert Image.open(io.BytesIO(card.content)).width == 800
    states = json.dumps([s.as_dict() for s in hass.states.async_all()], default=str)
    logged = [r.getMessage() for r in caplog.records if "booking_wifi" in r.name]
    assert logged and unifi.password() not in states + "".join(logged)

    # Von Hand in UniFi geändert: der QR-Code zieht nach.
    unifi.wifis["w1"]["securityConfiguration"]["passphrase"] = "von-hand-gesetzt"
    await move("05 12:00")
    assert (await async_get_image(hass, entity_id)).content != after.content


async def test_masked_password(hass, beds24, unifi, move):
    unifi.masked = True
    beds24.set(booking(1, "2027-01-02", "2027-01-05"))
    await start(hass, wifi("w1", ["eg"]))
    entity_id = entity(hass, "image", "qr_code")
    assert hass.states.get(entity_id).state == "unavailable"
    await move("02 15:00")
    await move("05 11:30")
    assert len(unifi.puts) == 1
    await move("05 12:00")
    assert len(unifi.puts) == 1
    assert (await async_get_image(hass, entity_id)).content


async def test_button(hass, beds24, unifi, move):
    beds24.set(booking(1, "2026-12-30", "2027-01-05"))
    await start(hass, wifi("w1", ["eg"]))
    press = {"entity_id": entity(hass, "button", "rotate")}
    await hass.services.async_call("button", "press", press, blocking=True)
    assert len(unifi.puts) == 1
    unifi.fail = 400
    with pytest.raises(HomeAssistantError, match=r"400 \(api.fail\)"):
        await hass.services.async_call("button", "press", press, blocking=True)
    unifi.fail = None
    await move("05 11:30")
    assert len(unifi.puts) == 2


async def test_flows(hass, beds24, unifi):
    unifi.add("w3", "Firma", security="WPA2_ENTERPRISE")
    unifi.add("w4", "Viele", presharedKeys=[{"network": {}, "passphrase": "x" * 8}])
    await setup(
        hass,
        beds24_entry(calendar_subentry("EG", ["10"])),
        control_entry(unit("eg", "calendar.eg")),
    )
    flows = hass.config_entries.flow
    flow = await flows.async_init("booking_wifi", context={"source": "user"})
    data = {"host": f"https://{HOST}/", "api_key": "k", "verify_ssl": False}
    unifi.fail = 401
    flow = await flows.async_configure(flow["flow_id"], dict(data))
    assert flow["errors"] == {"base": "invalid_auth"}
    unifi.fail = None
    flow = await flows.async_configure(flow["flow_id"], dict(data))
    entry = flow["result"]
    assert entry.data == {**data, "host": HOST, "site_id": "s1"}
    await hass.async_block_till_done()

    subflows = hass.config_entries.subentries
    source = {"source": "user"}
    flow = await subflows.async_init((entry.entry_id, "wifi"), context=source)
    for bad in ("w3", "w4"):
        flow = await subflows.async_configure(
            flow["flow_id"], {"wifi_id": bad, "units": ["eg"], "delay": 30}
        )
        assert flow["errors"] == {"wifi_id": "unsupported"}
    flow = await subflows.async_configure(
        flow["flow_id"], {"wifi_id": "w1", "units": ["eg"], "delay": 30}
    )
    assert flow["type"] == "create_entry" and flow["title"] == "Gast EG"
    await hass.async_block_till_done(wait_background_tasks=True)
    (key,) = entry.subentries

    flow = await subflows.async_init(
        (entry.entry_id, "wifi"),
        context={"source": "reconfigure", "subentry_id": key},
    )
    flow = await subflows.async_configure(flow["flow_id"], {"units": [], "delay": 5})
    assert flow["errors"] == {"units": "required"}
    await subflows.async_configure(flow["flow_id"], {"units": ["eg"], "delay": 5})
    assert entry.subentries[key].data == {"wifi_id": "w1", "units": ["eg"], "delay": 5}
    await hass.async_block_till_done(wait_background_tasks=True)

    unifi.fail = 401
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    (reauth,) = flows.async_progress()
    unifi.fail = None
    flow = await flows.async_configure(reauth["flow_id"], {"api_key": "neu"})
    assert flow["reason"] == "reauth_successful"
    assert entry.data["api_key"] == "neu"
    await hass.async_block_till_done(wait_background_tasks=True)
