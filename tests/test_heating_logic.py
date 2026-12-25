"""Rechenregeln."""

from datetime import UTC, datetime, timedelta

from custom_components.booking_heating.logic import (
    Demand,
    Phase,
    Settings,
    lead_minutes,
    next_phase,
)

NOW = datetime(2027, 1, 5, 9, tzinfo=UTC)
HEATING = Settings(comfort=21, eco=16, rate=1, buffer=timedelta(hours=1))
WATER = Settings(
    comfort=55,
    eco=20,
    rate=10,
    buffer=timedelta(hours=2),
    legionella=True,
    legionella_setpoint=65,
    legionella_min=60,
    hold=timedelta(hours=1),
)


def test_lead_follows_temperature():
    assert lead_minutes(HEATING.lead(16)) == 360
    assert lead_minutes(HEATING.lead(20.5)) == 90
    assert lead_minutes(HEATING.lead(20.45)) == 95
    assert lead_minutes(HEATING.lead(25)) == 60
    assert lead_minutes(HEATING.lead(-60)) == 72 * 60


def test_lead_uses_room_target_for_flow_temperature():
    flow = Settings(comfort=45, eco=20, rate=1, buffer=timedelta(), room_target=21)
    assert lead_minutes(flow.lead(17)) == 240
    assert flow.fallback_temperature == 16


def test_water_lead_includes_run():
    # 4 h aufheizen, 1 h halten, 2 h Reserve.
    assert lead_minutes(WATER.lead(20)) == 420


def test_phases():
    def phase(old, demand, done=False, temperature=20):
        return next_phase(WATER, old, demand, done, temperature, NOW)

    soon = Demand(True, arrival=NOW + timedelta(hours=7))
    assert phase(Phase.IDLE, Demand(False)) is Phase.IDLE
    assert phase(Phase.IDLE, soon) is Phase.LEGIONELLA
    assert phase(Phase.LEGIONELLA, soon, done=True) is Phase.COMFORT
    assert phase(Phase.IDLE, Demand(True, True, soon.arrival)) is Phase.COMFORT
    # Zu knapp für einen neuen Lauf, ein begonnener geht weiter.
    late = Demand(True, arrival=NOW + timedelta(hours=1))
    assert phase(Phase.IDLE, late) is Phase.COMFORT
    assert phase(Phase.LEGIONELLA, late) is Phase.LEGIONELLA
    # Nach der letzten Abreise, Zeitfenster läuft nur noch nach.
    assert phase(Phase.COMFORT, Demand(True)) is Phase.COMFORT
