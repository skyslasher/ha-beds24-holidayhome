"""Testhilfen: ein nachgebautes UniFi Access neben dem nachgebauten Beds24."""

from __future__ import annotations

import re

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

PNG = b"\x89PNG\r\n\x1a\n"
PREFIX = "/api/v1/developer"


class FakeAccess:
    """Antwortet wie UniFi Access, auch mit HTTP 200 im Fehlerfall."""

    def __init__(self):
        self.visitors = {}
        self.pins = {"staff": "9999"}
        self.down = False
        self.auth_error = None
        self.overwrite_pin = True
        self.hidden = set()
        self.writes = []
        self.qr = {}
        self.qr_error = None
        self.qr_status = None
        self.next_id = 1

    async def __call__(self, method, url, data):
        method = method.upper()
        if self.down:
            raise TimeoutError
        if self.auth_error:
            return self._reply(method, url, code=self.auth_error)
        parts = url.path.removeprefix(PREFIX).strip("/").split("/")
        if method != "GET":
            self.writes.append((method, "/".join(parts), data))
        if "qr_codes" in parts:
            return self._qr(method, url, parts)
        if parts == ["doors"]:
            items = [
                {"id": f"d{n}", "name": f"Tür {n}", "full_name": f"Haus - Tür {n}"}
                for n in range(1, 4)
            ]
            return self._reply(method, url, items)
        if parts == ["door_groups"]:
            return self._reply(method, url, [{"id": "g1", "name": "Alle"}])
        if len(parts) == 1:
            if method == "POST":
                visitor_id = f"v{self.next_id}"
                self.next_id += 1
                self.visitors[visitor_id] = {
                    "id": visitor_id,
                    "status": "ACTIVE",
                    **data,
                }
                return self._reply(method, url, {"id": visitor_id})
            page, size = int(url.query["page_num"]), int(url.query["page_size"])
            items = [self._show(v) for v in self.visitors if v not in self.hidden]
            return self._reply(method, url, items[(page - 1) * size : page * size])
        visitor_id = parts[1]
        if visitor_id not in self.visitors:
            return self._reply(method, url, code="CODE_USER_WORKER_NOT_EXISTS")
        if len(parts) == 3:
            if method == "DELETE":
                self.pins.pop(visitor_id, None)
                return self._reply(method, url)
            pin = data["pin_code"]
            taken = any(p == pin and v != visitor_id for v, p in self.pins.items())
            if taken or (visitor_id in self.pins and not self.overwrite_pin):
                return self._reply(method, url, code="CODE_PIN_TEST")
            self.pins[visitor_id] = pin
        elif method == "PUT":
            self.visitors[visitor_id].update(data)
        elif method == "DELETE":
            assert url.query["is_force"] == "true"
            del self.visitors[visitor_id]
            self.pins.pop(visitor_id, None)
        else:
            return self._reply(method, url, self._show(visitor_id))
        return self._reply(method, url)

    def _qr(self, method, url, parts):
        if self.qr_status:
            return AiohttpClientMockResponse(method, url, status=self.qr_status)
        if self.qr_error:
            return self._reply(method, url, code=self.qr_error)
        if method == "PUT":
            assert parts[1] in self.visitors
            self.qr[parts[1]] = self.qr.get(parts[1], 0) + 1
            return self._reply(method, url)
        visitor_id = parts[-1]
        if visitor_id not in self.qr:
            return self._reply(method, url, code="CODE_QR_TEST_NOT_EXIST")
        content = PNG + f"{visitor_id}-{self.qr[visitor_id]}".encode()
        return AiohttpClientMockResponse(method, url, response=content)

    def _show(self, visitor_id):
        pin = {"token": "hash"} if visitor_id in self.pins else None
        return {**self.visitors[visitor_id], "pin_code": pin}

    @staticmethod
    def _reply(method, url, data=None, code="SUCCESS"):
        return AiohttpClientMockResponse(
            method, url, json={"code": code, "msg": "", "data": data}
        )

    def by_booking(self):
        """{Buchung: (PIN, Türen)}"""
        return {
            v["remarks"].partition(":")[2]: (
                self.pins.get(k),
                sorted(r["id"] for r in v["resources"]),
            )
            for k, v in self.visitors.items()
            if v["remarks"].startswith("home-assistant-buchung:")
        }


@pytest.fixture
def access(aioclient_mock):
    fake = FakeAccess()
    pattern = re.compile(re.escape("https://konsole:12445") + ".*")
    for method in ("get", "post", "put", "delete"):
        getattr(aioclient_mock, method)(pattern, side_effect=fake)
    return fake


CONNECTION = {"host": "konsole", "port": 12445, "token": "t", "verify_ssl": False}


def assignment(key, units, resources, **extra):
    return {
        "subentry_id": key,
        "subentry_type": "assignment",
        "title": key,
        "unique_id": None,
        "data": {
            "units": units,
            "resources": resources,
            "pin_key": "pin",
            "start_offset": 0,
            "end_offset": 0,
            **extra,
        },
    }


def access_entry(*subentries, dry_run=False):
    return MockConfigEntry(
        domain="booking_access",
        entry_id="access",
        title="Türzugang",
        data=CONNECTION,
        options={"dry_run": dry_run},
        subentries_data=list(subentries),
    )
