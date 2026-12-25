"""QR-Codes auf dem Webspace: vom Zugang bis zur Push-Meldung."""

from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import re

import access_helpers as doors
import base as shared
from ftp_server import Server
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
import homeassistant.util.dt as dt_util

PNG = doors.PNG
WEB = "https://web.example/qr/"
PHONE = "notify.telefon"


def guest(number, arrival="2027-01-05", departure="2027-01-08", **extra):
    items = [{"id": 5, "code": "TUERCODE", "text": str(4000 + number)}]
    return shared.booking(number, arrival, departure, infoItems=items, **extra)


@pytest.fixture
def ftp(socket_enabled, tmp_path):
    server = Server(tmp_path)
    yield server
    if server._run.is_set():
        server.stop()


@pytest.fixture(autouse=True)
def _own_qr_folder(monkeypatch, tmp_path_factory):
    """Der Konfigurationsordner der Testumgebung ist allen Läufen gemeinsam."""
    from custom_components.booking_access.qr_store import QrStore

    original = QrStore.__init__
    folder = tmp_path_factory.mktemp("qr")

    def init(self, hass, entry_id):
        original(self, hass, entry_id)
        self._folder = folder / entry_id

    monkeypatch.setattr(QrStore, "__init__", init)


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture
def pushes(hass):
    calls = []

    async def send(call):
        if calls and calls[0] == "kaputt":
            raise HomeAssistantError("kaputt")
        calls.append(call.data["message"])

    hass.services.async_register("notify", "send_message", send)
    hass.states.async_set(PHONE, "unknown")
    return calls


@pytest.fixture
def move(hass, freezer):
    """Lässt Zeit in Minutenschritten vergehen."""

    async def _move(minutes=6, to=None):
        if to:
            freezer.move_to(f"{to}+01:00")
            minutes = 6
        for _ in range(minutes):
            freezer.tick(timedelta(minutes=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)

    return _move


def connection(server, **extra):
    return {
        "host": "127.0.0.1",
        "port": server.port,
        "encryption": "none",
        "username": "u",
        "password": "p",
        "folder": "qr",
        **extra,
    }


OPTIONS = {
    "url_prefix": WEB,
    "info_code": "QR",
    "retries": 2,
    "retry_minutes": 10,
    "notify": [PHONE],
}


@pytest.fixture
def start(hass, beds24, access, pushes, ftp, move):
    async def _start(*bookings, fields=("lang", "pin=info:TUERCODE"), **options):
        beds24.set(*bookings)
        entry = MockConfigEntry(
            domain="booking_qr_web",
            entry_id="web",
            title="QR",
            data=connection(ftp),
            options={**OPTIONS, **options},
        )
        await shared.setup(
            hass,
            shared.beds24_entry(shared.calendar_subentry("EG", ["10"], fields)),
            shared.control_entry(shared.unit("eg", "calendar.eg")),
            doors.access_entry(doors.assignment("a", ["eg"], ["door:d1"])),
            entry,
        )
        await move()
        return entry

    return _start


async def test_lifecycle(hass, beds24, access, ftp, start, move):
    await start(guest(1), guest(2))
    files = ftp.files
    assert sorted(files.values()) == [PNG + b"v1-1", PNG + b"v2-1"]
    assert all(re.fullmatch(r"[0-9a-f]{64}\.png", name) for name in files)
    (url,) = beds24.info(1, "QR")
    assert files[url.removeprefix(WEB)] == PNG + b"v1-1"
    assert hass.states.get("sensor.qr_published_qr_codes").state == "2"
    assert hass.states.get("binary_sensor.qr_problem").state == "off"

    # Ohne Änderung keine weitere Verbindung.
    logins, writes = ftp.logins, len(beds24.writes)
    await move(20)
    assert (ftp.logins, len(beds24.writes)) == (logins, writes)

    # Neuer Code nach Neuanlage: gleiche Adresse, neues Bild.
    visitor = next(k for k, v in access.visitors.items() if v["remarks"].endswith(":1"))
    del access.visitors[visitor]
    access.pins.pop(visitor)
    await move(12)
    assert ftp.files[url.removeprefix(WEB)] == PNG + b"v3-1"
    assert beds24.info(1, "QR") == [url]

    # Storno löscht, Verlängerung erhält, Ende löscht.
    beds24.bookings[2]["status"] = "cancelled"
    beds24.bookings[1]["departure"] = "2027-01-10"
    await move(12)
    assert list(ftp.files) == [url.removeprefix(WEB)]
    await move(to="2027-01-09 12:00:00")
    assert len(ftp.files) == 1
    await move(to="2027-01-10 11:05:00")
    assert ftp.files == {}


async def test_unknown_state_deletes_nothing(hass, access, ftp, start, move):
    await start(guest(1))
    access.down = True
    await move(12)
    await hass.config_entries.async_unload("access")
    await move(12)
    assert len(ftp.files) == 1
    # Die gespeicherte Abreise gilt trotzdem.
    await move(to="2027-01-08 11:05:00")
    assert ftp.files == {}


async def test_upload_errors_are_combined(hass, beds24, ftp, pushes, start, move):
    ftp.stop()
    await start(guest(1), guest(2), guest(3))
    assert pushes == []
    await move(10)
    assert pushes == []
    await move(12)
    (message,) = pushes
    assert "Hochladen: Der FTP-Server ist nicht erreichbar" in message
    assert "Buchung 1, 2, 3." in message
    assert message.count("\n") == 1
    assert ir.async_get(hass).async_get_issue("booking_qr_web", "failed_web")

    # Weitere Fehler lösen keine eigene Meldung aus, auch nicht nach Neustart.
    beds24.bookings[4] = guest(4, "2027-02-05", "2027-02-08")
    await move(60)
    await hass.config_entries.async_reload("web")
    await move(60)
    assert len(pushes) == 1
    await move(60 * 24 - 130)
    assert len(pushes) == 1
    await move(20)
    assert len(pushes) == 2
    assert "Buchung 1, 2, 3, 4." in pushes[1]

    ftp.start()
    await move(11)
    assert len(ftp.files) == 4
    assert len(pushes) == 2
    assert not ir.async_get(hass).async_get_issue("booking_qr_web", "failed_web")


async def test_delete_errors(beds24, ftp, pushes, start, move):
    await start(guest(1), guest(2))
    ftp.writable(False)
    beds24.bookings[1]["status"] = "cancelled"
    await move(12)
    assert len(ftp.files) == 2
    assert pushes == []
    await move(25)
    (message,) = pushes
    assert "Löschen: Der FTP-Server lehnt den Vorgang ab (550)" in message
    # Weder Adresse noch Dateiname gehören in eine Meldung.
    assert not any(name[:20] in message for name in ftp.files)
    ftp.writable(True)
    await move(11)
    assert len(ftp.files) == 1


async def test_already_deleted_file_is_fine(beds24, ftp, pushes, start, move):
    await start(guest(1))
    for path in (ftp.root / "qr").iterdir():
        path.unlink()
    beds24.bookings[1]["status"] = "cancelled"
    await move(60)
    assert pushes == []


async def test_info_code_errors(hass, beds24, ftp, pushes, start, move):
    beds24.scopes = ["read:bookings"]
    await start(guest(1))
    assert len(ftp.files) == 1
    await move(25)
    (message,) = pushes
    assert "Schreibrecht" in message
    # Eine andere Art von Störung wird sofort gemeldet, aber gemeinsam.
    ftp.stop()
    beds24.bookings[2] = guest(2)
    await move(40)
    assert len(pushes) == 2
    assert "Hochladen" in pushes[1]
    assert "Schreibrecht" in pushes[1]
    beds24.scopes = ["write:bookings"]
    # Andere Rechte gibt es nur mit neuem Zugang, danach lädt das Konto neu.
    await hass.config_entries.async_reload("beds24")
    ftp.start()
    await move(12)
    assert len(beds24.info(1, "QR")) == len(beds24.info(2, "QR")) == 1


async def test_foreign_info_code_is_kept(beds24, pushes, start, move):
    await start(guest(1), info_code="TUERCODE", retries=0)
    assert beds24.info(1, "TUERCODE") == ["4001"]
    assert len(pushes) == 1


async def test_push_target_unavailable(hass, ftp, pushes, start, move):
    hass.states.async_set(PHONE, "unavailable")
    ftp.stop()
    await start(guest(1), retries=0)
    assert pushes == []
    hass.states.async_set(PHONE, "unknown")
    await move(11)
    assert len(pushes) == 1


async def test_changed_prefix_and_folder(hass, beds24, ftp, start, move):
    entry = await start(guest(1))
    (name,) = ftp.files
    hass.config_entries.async_update_entry(
        entry, options={**OPTIONS, "url_prefix": "https://neu.example/"}
    )
    await move(2)
    assert beds24.info(1, "QR") == [f"https://neu.example/{name}"]
    assert list(ftp.files) == [name]

    (ftp.root / "neu").mkdir()
    hass.config_entries.async_update_entry(entry, data=connection(ftp, folder="/neu"))
    await move(2)
    assert ftp.files == {}
    (moved,) = (ftp.root / "neu").iterdir()
    assert moved.name != name
    assert beds24.info(1, "QR") == [f"https://neu.example/{moved.name}"]


async def test_renew_button(hass, beds24, ftp, start):
    await start(guest(1))
    (name,) = ftp.files
    (ftp.root / "qr" / name).unlink()
    beds24.bookings[1]["infoItems"].clear()
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": hass.states.async_entity_ids("button")},
        blocking=True,
    )
    assert list(ftp.files) == [name]
    assert beds24.info(1, "QR") == [WEB + name]


async def test_remove_entry_cleans_webspace(hass, hass_storage, ftp, start):
    await start(guest(1), guest(2))
    assert "booking_qr_web.web" in hass_storage
    await hass.config_entries.async_remove("web")
    assert ftp.files == {}
    assert "booking_qr_web.web" not in hass_storage


async def test_url_stays_secret(hass, start, move, caplog, hass_storage):
    await start(guest(1), fields=("pin=info:TUERCODE", "info:*"))
    await move()
    stored = hass_storage["booking_qr_web.web"]["data"]["files"]["1"]["name"]
    # Testumgebung und FTP-Server protokollieren den Namen selbst.
    messages = [
        r.getMessage()
        for r in caplog.records
        if not r.name.startswith(("pytest_homeassistant", "pyftpdlib"))
    ]
    assert [m for m in messages if stored in m] == []
    issue = ir.async_get(hass).async_get_issue("booking_qr_web", "url_not_secret_web")
    assert issue.translation_placeholders == {"items": "qr"}
    states = [
        s.as_dict_json.decode()
        for s in hass.states.async_all()
        if s.entity_id != "calendar.eg"
    ]
    assert not any(stored in state for state in states)


@pytest.fixture
def web(aioclient_mock, ftp):
    """Webserver, der den FTP-Ordner ausliefert."""

    class Web:
        listing = False
        folder = "qr"

    async def serve(method, url, data):
        name = url.path.removeprefix("/qr/")
        path = ftp.root / Web.folder / name
        if name and path.is_file():
            return AiohttpClientMockResponse(method, url, response=path.read_bytes())
        if not name and Web.listing:
            names = " ".join(p.name for p in path.iterdir())
            return AiohttpClientMockResponse(method, url, response=names.encode())
        return AiohttpClientMockResponse(method, url, status=404)

    aioclient_mock.get(re.compile(r"https://web\.example/.*"), side_effect=serve)
    return Web


FORM = {**OPTIONS, "url_prefix": WEB.rstrip("/"), "check_url": True}


async def test_setup_flow(hass, ftp, web, start):
    await start(guest(1))
    await hass.config_entries.async_remove("web")

    async def step(flow, data):
        return await hass.config_entries.flow.async_configure(flow["flow_id"], data)

    flow = await hass.config_entries.flow.async_init(
        "booking_qr_web", context={"source": "user"}
    )
    for change, error in (
        ({"password": "x"}, "invalid_auth"),
        ({"folder": "/fehlt"}, "folder_missing"),
        ({"encryption": "tls"}, "no_tls"),
        ({"port": 1}, "cannot_connect"),
    ):
        result = await step(flow, connection(ftp, **change))
        assert result["errors"] == {"base": error}
    ftp.writable(False)
    assert (await step(flow, connection(ftp)))["errors"] == {"base": "not_writable"}
    ftp.writable(True)
    result = await step(flow, connection(ftp))
    assert result["step_id"] == "settings"

    web.folder = "."
    result = await step(flow, FORM)
    assert result["errors"] == {"base": "url_mismatch"}
    web.folder, web.listing = "qr", True
    result = await step(flow, FORM)
    assert result["errors"] == {"base": "listing_public"}
    web.listing = False
    result = await step(flow, {**FORM, "url_prefix": "web.example", "info_code": "a:b"})
    assert result["errors"] == {
        "url_prefix": "invalid_url",
        "info_code": "invalid_code",
    }
    assert ftp.files == {}
    result = await step(flow, FORM)
    assert result["type"] == "create_entry"
    assert result["options"] == OPTIONS
    await hass.async_block_till_done(wait_background_tasks=True)

    flow = await hass.config_entries.flow.async_init(
        "booking_qr_web", context={"source": "user"}
    )
    assert flow["reason"] == "already_configured"
    entry = hass.config_entries.async_entries("booking_qr_web")[0]
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {**FORM, "retries": 5}
    )
    assert result["type"] == "create_entry"
    assert entry.options["retries"] == 5
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_change_server(hass, ftp, tmp_path_factory, start, move):
    entry = await start(guest(1))
    other = Server(tmp_path_factory.mktemp("neu"))
    flow = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], connection(other)
    )
    assert result["reason"] == "reconfigure_successful"
    await move()
    assert ftp.files == {}
    assert len(other.files) == 1
    other.stop()


async def test_old_server_unreachable(hass, ftp, tmp_path_factory, start, move):
    entry = await start(guest(1))
    ftp.stop()
    other = Server(tmp_path_factory.mktemp("neu"))
    hass.config_entries.async_update_entry(entry, data=connection(other))
    await move()
    issues = ir.async_get(hass)
    assert "u@127.0.0.1" in str(
        issues.async_get_issue("booking_qr_web", "old_server_web")
    )
    assert len(other.files) == 1
    await move(to="2027-01-08 11:05:00")
    assert not issues.async_get_issue("booking_qr_web", "old_server_web")
    other.stop()


@pytest.fixture(scope="session")
def certificate(tmp_path_factory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt_util.utcnow()
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=9))
        .sign(key, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("cert") / "cert.pem"
    path.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return path


async def test_encrypted(hass, socket_enabled, tmp_path, certificate):
    from pyftpdlib.handlers import TLS_FTPHandler

    from custom_components.booking_qr_web.check import async_check_folder
    from custom_components.booking_qr_web.ftp import Webspace, WebspaceError

    server = Server(
        tmp_path,
        TLS_FTPHandler,
        certfile=str(certificate),
        tls_control_required=True,
        tls_data_required=True,
    )
    try:
        data = connection(server, encryption="tls_unverified")
        await async_check_folder(Webspace(hass, data), "qr")
        with pytest.raises(WebspaceError) as err:
            await async_check_folder(
                Webspace(hass, {**data, "encryption": "tls"}), "qr"
            )
        assert err.value.key == "certificate"
    finally:
        server.stop()


def test_translations_match():
    folder = Path(__file__).parents[1] / "custom_components/booking_qr_web/translations"

    def keys(node, path=""):
        if isinstance(node, dict):
            return {k for n, v in node.items() for k in keys(v, f"{path}/{n}")}
        return {path}

    german, english = (
        keys(json.loads((folder / f"{lang}.json").read_text())) for lang in ("de", "en")
    )
    assert german == english


async def press(hass):
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.qr_upload_everything_again"},
        blocking=True,
    )


def booking_states(hass):
    return hass.states.get("sensor.qr_published_qr_codes").attributes["bookings"]


async def test_accepted_but_not_stored(hass, beds24, pushes, start, move, caplog):
    beds24.ignore_writes = True
    await start(guest(1), guest(2))
    assert "danach steht dort aber nichts" in caplog.text
    assert booking_states(hass)["1"].startswith("Adresse fehlt noch in Beds24: ")
    # Trotz der Erfolgsmeldungen zählen die Versuche als Fehler.
    await move(25)
    (message,) = pushes
    assert "Buchung 1, 2." in message

    # Der Knopf nennt den Grund, und er steht erneut im Protokoll.
    caplog.clear()
    with pytest.raises(HomeAssistantError, match="danach steht dort aber nichts"):
        await press(hass)
    assert "danach steht dort aber nichts" in caplog.text
    beds24.ignore_writes = False
    await press(hass)
    assert len(beds24.info(1, "QR")) == len(beds24.info(2, "QR")) == 1
    assert booking_states(hass) == {"1": "fertig", "2": "fertig"}
    assert hass.states.get("binary_sensor.qr_problem").state == "off"


async def test_old_failure_is_logged_again(hass, beds24, start, move, caplog):
    beds24.scopes = ["read:bookings"]
    await start(guest(1))
    await hass.config_entries.async_reload("web")
    caplog.clear()
    await move(12)
    assert "Schreibrecht" in caplog.text
    caplog.clear()
    with pytest.raises(HomeAssistantError, match="Schreibrecht"):
        await press(hass)
    assert "Schreibrecht" in caplog.text


async def test_false_success_of_older_version_heals(hass, beds24, start, move):
    entry = await start(guest(1))
    beds24.bookings[1]["infoItems"].clear()
    # So sah der gespeicherte Stand bis 0.1.1 aus.
    record = entry.runtime_data.files["1"]
    for key in ("written_at", "confirmed"):
        record.pop(key)
    await move(20)
    assert len(beds24.info(1, "QR")) == 1


async def test_removed_info_code_is_restored(beds24, pushes, start, move):
    await start(guest(1))
    beds24.bookings[1]["infoItems"].clear()
    await move(7)
    assert len(beds24.info(1, "QR")) == 1
    writes = len(beds24.writes)
    await move(20)
    assert len(beds24.writes) == writes
    assert pushes == []
