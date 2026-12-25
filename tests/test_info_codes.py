"""Info-Codes in Beds24 schreiben."""

from base import beds24_entry, booking, calendar_subentry, setup
import pytest

from custom_components.beds24_calendar.api import InfoCodeError, async_set_info_code


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture
async def write(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, beds24_entry(calendar_subentry("EG", ["10"])))

    async def _write(text, code="QR", number="1", replace=False):
        await async_set_info_code(hass, number, code, text, lambda old: replace)

    return _write


async def test_create_update_and_skip(beds24, write):
    await write("a")
    assert beds24.info(1, "QR") == ["a"]
    assert beds24.info(1, "TUERCODE") == ["4711"]
    await write("a", code="qr")
    assert len(beds24.writes) == 1
    await write("b", replace=True)
    assert beds24.info(1, "QR") == ["b"]


async def test_foreign_text_is_kept(beds24, write):
    with pytest.raises(InfoCodeError, match="anderen Text"):
        await write("a", code="TUERCODE")
    assert beds24.info(1, "TUERCODE") == ["4711"]
    assert beds24.writes == []


async def test_lost_reply_creates_no_duplicate(beds24, write):
    beds24.lose_reply = True
    with pytest.raises(InfoCodeError):
        await write("a")
    beds24.lose_reply = False
    await write("a")
    assert beds24.info(1, "QR") == ["a"]


async def test_missing_scope_and_booking(hass, beds24, write):
    beds24.scopes = ["read:bookings", "read:properties"]
    with pytest.raises(InfoCodeError, match="Schreibrecht"):
        await write("a")
    # Fehlendes Schreibrecht darf das Lesen nicht in Frage stellen.
    assert hass.config_entries.flow.async_progress() == []
    with pytest.raises(InfoCodeError, match="kennt die Buchung"):
        await write("a", number="77")


async def test_new_credential_keeps_calendars(hass, beds24, write):
    entry = hass.config_entries.async_get_entry("beds24")
    hass.config_entries.async_update_entry(entry, unique_id="99")
    flow = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"auth_type": "invite_code", "credential": "neu"}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data == {"refresh_token": "r", "webhook_id": "hook"}
    assert len(entry.subentries) == 1


async def test_reason_from_beds24_without_secret(beds24, write, caplog):
    beds24.ignore_writes = True
    beds24.post_result = {
        "success": False,
        "errors": [{"field": "infoItems", "message": "invalid value geheim"}],
    }
    with pytest.raises(InfoCodeError, match=r"infoItems: invalid value \.\.\."):
        await write("geheim")
    beds24.post_result = {"success": True, "warnings": [{"message": "ignored geheim"}]}
    await write("geheim")
    assert "Hinweis von Beds24 zu Buchung 1: ignored ..." in caplog.text


async def test_missing_scope_is_asked_once(beds24, write):
    beds24.scopes = ["read:bookings", "read:properties"]
    with pytest.raises(InfoCodeError, match="Vorhanden: read:bookings, read:prop"):
        await write("a")
    requests = len(beds24.requests)
    with pytest.raises(InfoCodeError, match="Schreibrecht"):
        await write("a")
    assert len(beds24.requests) == requests


async def test_new_credential_allows_writing(hass, beds24, write):
    beds24.scopes = ["read:bookings"]
    with pytest.raises(InfoCodeError):
        await write("a")
    entry = hass.config_entries.async_get_entry("beds24")
    hass.config_entries.async_update_entry(entry, unique_id="99")
    beds24.scopes = ["read:bookings", "write:bookings"]
    flow = await entry.start_reconfigure_flow(hass)
    # Auch wenn der Refresh-Token zufällig gleich bleibt, muss neu geladen werden.
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"auth_type": "invite_code", "credential": "neu"}
    )
    await hass.async_block_till_done()
    await write("a")
    assert beds24.info(1, "QR") == ["a"]


async def test_long_life_token_is_read_only(hass, beds24):
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    beds24.scopes = ["read:bookings"]
    entry = beds24_entry(calendar_subentry("EG", ["10"]))
    object.__setattr__(entry, "data", {"long_life_token": "lang", "webhook_id": "hook"})
    await setup(hass, entry)
    with pytest.raises(InfoCodeError, match="können nur lesen"):
        await async_set_info_code(hass, "1", "QR", "a", lambda old: False)
