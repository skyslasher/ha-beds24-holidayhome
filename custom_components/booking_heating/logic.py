"""Rechenregeln, ohne Abhängigkeit von Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
import math

from .const import MAX_LEAD


class Phase(StrEnum):
    """Betriebsart einer Anlage."""

    IDLE = "idle"
    COMFORT = "comfort"
    LEGIONELLA = "legionella"


@dataclass(slots=True, frozen=True)
class Settings:
    """Einstellungen einer Anlage. `hold` ist nur beim Legionellenlauf gesetzt."""

    comfort: float
    eco: float
    rate: float
    buffer: timedelta
    # Raumtemperatur, falls `comfort` eine Vorlauftemperatur des Heizkreises ist.
    room_target: float | None = None
    legionella: bool = False
    legionella_setpoint: float = 0
    legionella_min: float = 0
    hold: timedelta = timedelta()

    @property
    def warm(self) -> float:
        """Messwert, bei dem die Anlage als aufgeheizt gilt."""
        return self.comfort if self.room_target is None else self.room_target

    @property
    def fallback_temperature(self) -> float:
        """Vorsichtige Annahme, wenn kein Messwert vorliegt."""
        if self.room_target is None:
            return self.eco
        return self.room_target - 5

    def setpoint(self, phase: Phase) -> float:
        """Sollwert der Betriebsart."""
        return {
            Phase.IDLE: self.eco,
            Phase.COMFORT: self.comfort,
            Phase.LEGIONELLA: self.legionella_setpoint,
        }[phase]

    def heat_up(self, temperature: float, target: float) -> timedelta:
        """Dauer des Aufheizens bei gleichmäßiger Aufheizrate."""
        return timedelta(hours=max(0.0, target - temperature) / self.rate)

    def run_time(self, temperature: float) -> timedelta:
        """Dauer eines Legionellenlaufs samt Haltezeit."""
        return self.heat_up(temperature, self.legionella_min) + self.hold

    def lead(self, temperature: float) -> timedelta:
        """Nötiger Vorlauf vor der Anreise."""
        if self.legionella:
            needed = self.run_time(temperature)
        else:
            needed = self.heat_up(temperature, self.warm)
        return min(needed + self.buffer, MAX_LEAD)


def lead_minutes(lead: timedelta) -> int:
    """Auf 5 Minuten aufgerundet, damit der Sensor nicht ständig wechselt."""
    return math.ceil(lead.total_seconds() / 300) * 5


@dataclass(slots=True, frozen=True)
class Demand:
    """Was die Buchungen gerade verlangen."""

    active: bool
    occupied: bool = False
    # Nächste Anreise unter den Buchungen, für die das Zeitfenster läuft.
    arrival: datetime | None = None


def next_phase(
    settings: Settings,
    phase: Phase,
    demand: Demand,
    run_done: bool,
    temperature: float,
    now: datetime,
) -> Phase:
    """Betriebsart, die jetzt gelten soll."""
    if not demand.active:
        return Phase.IDLE
    # Niemand soll beim Legionellenlauf zapfen, auch nicht in der Nachbarwohnung.
    if not settings.legionella or run_done or demand.occupied or demand.arrival is None:
        return Phase.COMFORT
    # Ein begonnener Lauf geht weiter. Ein neuer beginnt nur, wenn er noch passt.
    if phase is Phase.LEGIONELLA:
        return phase
    if demand.arrival - now >= settings.run_time(temperature):
        return Phase.LEGIONELLA
    return Phase.COMFORT
