"""Blueprint "Musikanlage" zusammen mit Modul 1 und 2 und nachgebauten Geräten."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
import shutil

# Vor dem ersten Test laden, sonst verdeckt der Testordner von Home Assistant
# gleichen Namens unsere Integrationen.
import custom_components.booking_control  # noqa: F401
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

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature as F,
    MediaPlayerState as S,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

SOURCE = Path(__file__).parent.parent / "blueprints/automation/buchungssteuerung"
AMP = (
    F.TURN_ON | F.TURN_OFF | F.VOLUME_SET | F.VOLUME_MUTE | F.SELECT_SOURCE
    | F.SELECT_SOUND_MODE
)
SPEAKER = (
    F.VOLUME_SET | F.VOLUME_MUTE | F.STOP | F.PAUSE | F.CLEAR_PLAYLIST
    | F.SHUFFLE_SET | F.REPEAT_SET | F.GROUPING
)


class Player(MediaPlayerEntity):
    """Ein Gerät, das Befehle ausführt und mitschreibt."""

    _attr_should_poll = False

    def __init__(self, name, features, state, **attrs):
        self._attr_name = self._attr_unique_id = name
        self.entity_id = f"media_player.{name}"
        self._attr_supported_features = features
        self._attr_state = state
        self.log = []
        self.broken = False
        for key, value in attrs.items():
            setattr(self, f"_attr_{key}", value)

    def _do(self, _name, **attrs):
        self.log.append(_name)
        if self.broken:
            raise HomeAssistantError("Gerät antwortet nicht")
        self.update(**attrs)

    def update(self, **attrs):
        for key, value in attrs.items():
            setattr(self, f"_attr_{key}", value)
        self.async_write_ha_state()

    async def async_turn_on(self):
        self._do("on", state=S.ON)

    async def async_turn_off(self):
        self._do("off", state=S.OFF)

    async def async_set_volume_level(self, volume):
        self._do("volume", volume_level=volume)

    async def async_mute_volume(self, mute):
        self._do("mute", is_volume_muted=mute)

    async def async_select_source(self, source):
        # Wie viele Verstärker: eigene Lautstärke je Quelle.
        self._do("source", source=source, volume_level=0.9)

    async def async_select_sound_mode(self, sound_mode):
        self._do("sound_mode", sound_mode=sound_mode)

    async def async_media_stop(self):
        self._do("stop", state=S.IDLE)

    async def async_media_pause(self):
        self._do("pause", state=S.PAUSED)

    async def async_clear_playlist(self):
        self._do("clear")

    async def async_set_shuffle(self, shuffle):
        self._do("shuffle", shuffle=shuffle)

    async def async_set_repeat(self, repeat):
        self._do("repeat", repeat=repeat)

    async def async_unjoin_player(self):
        self._do("unjoin", group_members=[self.entity_id])


@pytest.fixture(autouse=True)
def _now(freezer):
    freezer.move_to("2027-01-01 12:00:00+01:00")


@pytest.fixture(autouse=True)
def _blueprint(hass):
    target = Path(hass.config.path("blueprints/automation/buchungssteuerung"))
    shutil.copytree(SOURCE, target, dirs_exist_ok=True)
    yield
    shutil.rmtree(target)


async def breathe():
    """Lässt alles laufen, was ohne Wartezeit laufen kann.

    `async_block_till_done` würde auf die Pausen der Automation warten.
    """
    for _ in range(300):
        await asyncio.sleep(0)


@pytest.fixture
def move(hass, freezer):
    """Springt zu einem Zeitpunkt und lässt danach Pausen ablaufen."""

    async def _move(target, wait=60):
        freezer.move_to(f"2027-01-{target}:00+01:00")
        async_fire_time_changed(hass)
        await breathe()
        await tick(wait)

    async def tick(seconds):
        for _ in range(seconds // 5):
            freezer.tick(timedelta(seconds=5))
            async_fire_time_changed(hass, dt_util.utcnow())
            await breathe()

    _move.tick = tick
    return _move


@pytest.fixture
async def players(hass):
    amp = Player(
        "amp", AMP, S.OFF, source_list=["TV", "Radio"], source="Radio",
        sound_mode_list=["Stereo", "Kino"], volume_level=0.8, is_volume_muted=True,
    )
    speaker = Player(
        "speaker", SPEAKER, S.PLAYING, volume_level=0.7, shuffle=True, repeat="all",
        group_members=["media_player.speaker", "media_player.kitchen"],
    )
    for name in ("homeassistant", "persistent_notification", "media_player"):
        assert await async_setup_component(hass, name, {})
    await hass.data["media_player"].async_add_entities([amp, speaker])
    return amp, speaker


def entity(hass, subentry, key="window"):
    return er.async_get(hass).async_get_entity_id(
        "binary_sensor", "booking_control", f"{subentry}_{key}"
    )


async def automation(hass, window_entity, **inputs):
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "musik",
                "alias": "Musik",
                "use_blueprint": {
                    "path": "buchungssteuerung/musikanlage.yaml",
                    "input": {
                        "window": window_entity,
                        "players": ["media_player.amp", "media_player.speaker"],
                        "problem_actions": [
                            {
                                "action": "test.problem",
                                "data": {"list": "{{ problems }}"},
                            }
                        ],
                        "reset_actions": [
                            {
                                "action": "test.reset",
                                "data": {
                                    "id": "{{ booking.booking_id | default('-') }}",
                                    "lang": "{{ data.lang | default('-') }}",
                                },
                            }
                        ],
                        **inputs,
                    },
                },
            }
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get("automation.musik").state == "on"


@pytest.fixture
def resets(hass):
    return async_mock_service(hass, "test", "reset")


@pytest.fixture
def problems(hass):
    return async_mock_service(hass, "test", "problem")


def flats(*windows):
    return (
        beds24_entry(calendar_subentry("EG", ["10"]), calendar_subentry("OG", ["11"])),
        control_entry(unit("eg", "calendar.eg"), unit("og", "calendar.og"), *windows),
    )


def ids(calls):
    return [str(call.data["id"]) for call in calls]


async def test_arrival_reset_and_departure(hass, beds24, move, players, resets, problems):
    amp, speaker = players
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *flats(window("musik", ["eg"], start_offset=-60)))
    await automation(hass, entity(hass, "musik"), source="TV", sound_mode="Stereo")
    await move("05 13:00")
    assert amp.log == speaker.log == []
    await move("05 14:00")
    assert amp.log == [
        "on", "volume", "source", "sound_mode", "volume", "mute",
    ]
    assert amp.source == "TV"
    assert amp.sound_mode == "Stereo"
    assert amp.volume_level == 0.25
    assert amp.is_volume_muted is False
    assert speaker.log == ["stop", "unjoin", "clear", "volume", "shuffle", "repeat"]
    assert (speaker.shuffle, speaker.repeat, speaker.state) == (False, "off", S.IDLE)
    assert [c.data["lang"] for c in resets] == ["de"]
    # Der Lautsprecher hat keine Quellen: das wird gemeldet, nicht verschluckt.
    (problem,) = problems
    assert len(problem.data["list"]) == 2
    assert all("media_player.speaker" in text for text in problem.data["list"])

    # Während des Aufenthalts fasst die Automation nichts mehr an.
    amp.log.clear()
    speaker.log.clear()
    speaker.update(state=S.PLAYING, volume_level=0.6)
    await move("05 15:00")
    await move("08 10:00")
    assert amp.log == speaker.log == []
    await move("08 11:00")
    assert amp.log == ["off"]
    assert speaker.log == ["stop"]


async def test_restart_keeps_guest_settings(hass, beds24, move, players, resets, problems):
    amp, speaker = players
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    source, control = flats(window("musik", ["eg"]))
    await setup(hass, source, control)
    await automation(hass, entity(hass, "musik"))
    await move("05 15:00")
    assert len(resets) == 1
    amp.update(state=S.OFF)
    amp.log.clear()
    speaker.log.clear()
    assert await hass.config_entries.async_reload("control")
    await breathe()
    await move.tick(60)
    assert amp.log == speaker.log == []
    assert len(resets) == 1


async def test_departure_during_outage(hass, beds24, move, players, resets, problems, freezer):
    amp, _ = players
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *flats(window("musik", ["eg"])))
    await automation(hass, entity(hass, "musik"))
    await move("05 15:00")
    amp.log.clear()
    assert await hass.config_entries.async_unload("control")
    freezer.move_to("2027-01-08 20:00:00+01:00")
    hass.set_state(CoreState.starting)
    assert await hass.config_entries.async_setup("control")
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await breathe()
    await move.tick(30)
    assert amp.log == ["off"]


async def test_shared_system(hass, beds24, move, players, resets, problems):
    """Eine Anlage für zwei Wohnungen: Anwesende Gäste behalten ihre Einstellung."""
    amp, _ = players
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-06", "2027-01-10", room=11),
        booking(3, "2027-01-10", "2027-01-12"),
    )
    await setup(hass, *flats(window("musik", ["eg", "og"], start_offset=-60)))
    await automation(hass, entity(hass, "musik"))
    await move("05 14:00")
    assert ids(resets) == ["1"]
    await move("06 14:00")
    await move("06 15:00")
    await move("08 11:00")
    assert ids(resets) == ["1"]
    assert "off" not in amp.log
    await move("10 11:00")
    assert amp.log[-1] == "off"
    await move("10 14:00")
    assert ids(resets) == ["1", "3"]


async def test_same_start_resets_and_late_booking_does_not(
    hass, beds24, move, players, resets, problems
):
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-05", "2027-01-08", room=11),
    )
    await setup(hass, *flats(window("musik", ["eg", "og"])))
    await automation(hass, entity(hass, "musik"))
    await move("05 15:00")
    assert set(ids(resets)) == {"1", "2"}
    resets.clear()
    # Am selben Tag kommt noch eine Buchung dazu, während Gäste da sind.
    beds24.bookings[3] = booking(3, "2027-01-05", "2027-01-07", room=11)
    await move("05 17:00")
    assert len(hass.states.get(entity(hass, "musik")).attributes["bookings"]) == 3
    assert ids(resets) == []


async def test_long_lead_resets_after_last_guest_left(
    hass, beds24, move, players, resets, problems
):
    """Das Zeitfenster des nächsten Gastes beginnt vor der Abreise des letzten."""
    amp, _ = players
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-08", "2027-01-10", lang="en"),
    )
    await setup(hass, *flats(window("musik", ["eg"], start_offset=-360)))
    await automation(hass, entity(hass, "musik"))
    await move("05 09:00")
    await move("08 09:00")
    assert ids(resets) == ["1"]
    await move("08 11:00")
    assert ids(resets) == ["1", "2"]
    assert resets[1].data["lang"] == "en"
    assert "off" not in amp.log
    await move("08 15:00")
    assert ids(resets) == ["1", "2"]


async def test_overlapping_windows_never_reset_after_arrival(
    hass, beds24, move, players, resets, problems
):
    """Das alte Zeitfenster endet erst, wenn der nächste Gast schon da ist."""
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08"),
        booking(2, "2027-01-08", "2027-01-10"),
    )
    musik = window("musik", ["eg"], start_offset=-360, end_offset=360)
    await setup(hass, *flats(musik))
    await automation(hass, entity(hass, "musik"))
    await move("05 09:00")
    await move("08 09:00")
    await move("08 11:00")
    assert ids(resets) == ["1", "2"]
    await move("08 15:00")
    await move("08 17:00")
    assert ids(resets) == ["1", "2"]


async def test_extension_turns_on_without_reset(
    hass, beds24, move, players, resets, problems
):
    amp, _ = players
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *flats(window("musik", ["eg"])))
    await automation(hass, entity(hass, "musik"))
    await move("05 15:00")
    await move("08 11:00")
    assert amp.state == S.OFF
    amp.log.clear()
    beds24.bookings[1]["departure"] = "2027-01-09"
    await move("08 12:00")
    assert amp.log == ["on"]
    assert len(resets) == 1


async def test_other_windows_are_ignored(hass, beds24, move, players, resets, problems):
    amp, speaker = players
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    heat = window("heizung", ["eg"], start_offset=-600)
    await setup(hass, *flats(window("musik", ["eg"]), heat))
    await automation(hass, entity(hass, "musik"))
    await move("05 05:00")
    assert amp.log == speaker.log == []
    await move("05 15:00")
    assert len(resets) == 1


async def test_occupied_sensor_and_reset_condition(
    hass, beds24, move, players, resets, problems
):
    amp, _ = players
    beds24.set(
        booking(1, "2027-01-05", "2027-01-08", lang="fr"),
        booking(2, "2027-01-09", "2027-01-10"),
        booking(3, "2027-01-09", "2027-01-12", room=11),
    )
    await setup(hass, *flats())
    await automation(
        hass,
        entity(hass, "eg", "occupied"),
        reset_conditions=[
            {"condition": "template", "value_template": "{{ data.lang != 'fr' }}"}
        ],
    )
    await move("05 15:00")
    assert amp.log == ["on"]
    await move("08 11:00")
    assert amp.log == ["on", "off"]
    await move("09 15:00")
    assert ids(resets) == ["2"]
    await move("10 11:00")
    assert amp.log[-1] == "off"


async def test_power_socket(hass, beds24, move, players, resets, problems):
    """Geräte an einer Steckdose brauchen Zeit, bis sie erreichbar sind."""
    amp, speaker = players
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"strom": {}}}
    )
    amp.update(available=False)
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *flats(window("musik", ["eg"])))
    await automation(hass, entity(hass, "musik"), power=["input_boolean.strom"])
    await move("05 15:00")
    assert hass.states.get("input_boolean.strom").state == "on"
    assert amp.log == speaker.log == []
    amp.update(available=True)
    await breathe()
    await move.tick(30)
    assert amp.volume_level == 0.25
    assert problems == []
    await move("08 11:00", wait=10)
    assert amp.log[-1] == "off"
    assert hass.states.get("input_boolean.strom").state == "on"
    await move.tick(30)
    assert hass.states.get("input_boolean.strom").state == "off"


async def test_unreachable_and_broken_devices(
    hass, beds24, move, players, resets, problems
):
    amp, speaker = players
    amp.update(available=False)
    speaker.broken = True
    beds24.set(booking(1, "2027-01-05", "2027-01-08"))
    await setup(hass, *flats(window("musik", ["eg"])))
    await automation(hass, entity(hass, "musik"))
    await move("05 15:00", wait=240)
    # Ein Fehler hält die übrigen Schritte nicht auf.
    assert speaker.log == ["stop", "unjoin", "clear", "volume", "shuffle", "repeat"]
    (problem,) = problems
    assert problem.data["list"] == [
        "media_player.amp ist nicht erreichbar.",
        "media_player.speaker: Lautstärke wurde nicht übernommen.",
    ]


async def test_manual_run_and_default_notification(
    hass, beds24, move, players, resets
):
    amp, _ = players
    await setup(hass, *flats(window("musik", ["eg"])))
    await automation(
        hass,
        entity(hass, "musik"),
        source="Kassette",
        problem_actions=[
            {
                "action": "persistent_notification.create",
                "data": {"message": "{{ problems | join('\n') }}"},
            }
        ],
    )
    created = async_capture_events(hass, "call_service")
    await hass.services.async_call(
        "automation", "trigger", {"entity_id": "automation.musik"}
    )
    await breathe()
    await move.tick(60)
    assert amp.volume_level == 0.25
    assert ids(resets) == ["-"]
    (notice,) = [
        e.data for e in created if e.data["domain"] == "persistent_notification"
    ]
    assert 'media_player.amp: Quelle "Kassette" gibt es nicht.' in notice[
        "service_data"
    ]["message"]
