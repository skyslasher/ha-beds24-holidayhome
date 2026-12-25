"""Gemeinsame Testhilfen: ein nachgebautes Beds24-Konto."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

REPO = Path(__file__).parent.parent
API = "https://api.beds24.com/v2"


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    return


@pytest.fixture(autouse=True)
async def _timezone(hass):
    await hass.config.async_set_time_zone("Europe/Berlin")


def booking(number, arrival, departure, room=10, **extra):
    return {
        "id": number,
        "propertyId": 1,
        "roomId": room,
        "unitId": 1,
        "status": "confirmed",
        "arrival": arrival,
        "departure": departure,
        "firstName": "Anna",
        "lastName": "Muster",
        "lang": "de",
        "masterId": None,
        "stripeToken": "tok_geheim",
        "infoItems": [{"id": 5, "code": "TUERCODE", "text": "4711"}],
        **extra,
    }


class FakeBeds24:
    """Antwortet wie die API V2, soweit das Modul sie nutzt."""

    def __init__(self):
        self.bookings = {}
        self.fail = None
        self.page_size = 100
        self.requests = []
        self.hidden = set()
        self.scopes = ["all:bookings"]
        self.writes = []
        self.lose_reply = False
        # Beds24 bestätigt, speichert aber nicht.
        self.ignore_writes = False
        self.refuse_posts = None
        self.post_result = {"success": True}
        self.next_info_id = 1000

    def set(self, *items):
        self.bookings = {item["id"]: item for item in items}

    async def __call__(self, method, url, data):
        self.requests.append(url)
        if self.fail:
            return AiohttpClientMockResponse(method, url, status=self.fail)
        path = url.path.removeprefix("/v2")
        if method.upper() == "POST":
            return self._post(method, url, data)
        query = url.query
        if path == "/authentication/setup":
            body = {"token": "t", "expiresIn": 86400, "refreshToken": "r"}
        elif path == "/authentication/token":
            body = {"token": "t", "expiresIn": 86400}
        elif path == "/authentication/details":
            body = {
                "validToken": True,
                "token": {"ownerId": 99, "scopes": self.scopes},
            }
        elif path == "/properties":
            rooms = [
                {"id": 10, "name": "EG", "units": [{"id": 1, "name": "1"}]},
                {"id": 11, "name": "OG", "units": [{"id": 1}, {"id": 2}]},
            ]
            body = self._page(
                [
                    {
                        "id": 1,
                        "name": "Haus",
                        "checkInStart": "15:00",
                        "checkOutEnd": "11:00",
                        "roomTypes": rooms,
                    }
                ],
                query,
            )
        else:
            items = list(self.bookings.values())
            if "id" in query:
                items = [i for i in items if str(i["id"]) == query["id"]]
            else:
                items = [
                    i
                    for i in items
                    if i["id"] not in self.hidden
                    and i["departure"] > query["departureFrom"]
                    and i["arrival"] < query.get("arrivalTo", "9999")
                ]
            if status := query.get("status"):
                items = [i for i in items if i["status"] == status]
            else:
                items = [i for i in items if i["status"] != "cancelled"]
            body = self._page(items, query)
        return AiohttpClientMockResponse(
            method, url, json=body, headers={"X-FiveMinCreditLimit-Remaining": "88"}
        )

    def _post(self, method, url, data):
        """Info-Codes: ohne ID anlegen, mit ID ändern."""
        assert url.path == "/v2/bookings"
        if "all:bookings" not in self.scopes and "write:bookings" not in self.scopes:
            return AiohttpClientMockResponse(method, url, status=403)
        if self.refuse_posts:
            return AiohttpClientMockResponse(
                method, url, status=403, json={"error": self.refuse_posts}
            )
        self.writes.extend(data)
        for item in () if self.ignore_writes else data:
            infos = self.bookings[item["id"]].setdefault("infoItems", [])
            for info in item["infoItems"]:
                if "id" in info:
                    next(i for i in infos if i["id"] == info["id"]).update(info)
                else:
                    infos.append({"id": self.next_info_id, **info})
                    self.next_info_id += 1
        if self.lose_reply:
            raise TimeoutError
        return AiohttpClientMockResponse(
            method, url, status=201, json=[self.post_result for _ in data]
        )

    def info(self, number, code):
        """Alle Texte zu einem Info-Code."""
        return [
            item["text"]
            for item in self.bookings[number]["infoItems"]
            if item["code"] == code
        ]

    def _page(self, items, query):
        start = (int(query["page"]) - 1) * self.page_size
        part = items[start : start + self.page_size]
        more = start + self.page_size < len(items)
        return {"success": True, "data": part, "pages": {"nextPageExists": more}}


@pytest.fixture
def beds24(aioclient_mock):
    import re

    fake = FakeBeds24()
    for method in ("get", "post"):
        getattr(aioclient_mock, method)(
            re.compile(re.escape(API) + ".*"), side_effect=fake
        )
    return fake


def calendar_subentry(title, rooms, fields=("lang", "pin=info:TUERCODE"), **extra):
    return {
        "subentry_id": f"cal_{title.lower()}",
        "subentry_type": "calendar",
        "title": title,
        "unique_id": None,
        "data": {
            "rooms": rooms,
            "statuses": ["confirmed", "new"],
            "fields": list(fields),
            "secret_keys": ["pin"],
            **extra,
        },
    }


def beds24_entry(*subentries):
    return MockConfigEntry(
        domain="beds24_calendar",
        entry_id="beds24",
        title="Beds24",
        data={"refresh_token": "r", "webhook_id": "hook"},
        subentries_data=list(subentries),
    )


def unit(key, *calendars):
    return {
        "subentry_id": key,
        "subentry_type": "unit",
        "title": key.upper(),
        "unique_id": None,
        "data": {"calendars": list(calendars)},
    }


def window(key, units, **data):
    return {
        "subentry_id": key,
        "subentry_type": "window",
        "title": key,
        "unique_id": None,
        "data": {"units": units, **data},
    }


def control_entry(*subentries):
    return MockConfigEntry(
        domain="booking_control",
        entry_id="control",
        title="Buchungssteuerung",
        subentries_data=list(subentries),
    )


async def setup(hass, *entries):
    for entry in entries:
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
def blueprints(hass):
    target = Path(hass.config.path("blueprints/automation/buchungssteuerung"))
    shutil.copytree(
        REPO / "blueprints/automation/buchungssteuerung", target, dirs_exist_ok=True
    )
    yield
    shutil.rmtree(target)
