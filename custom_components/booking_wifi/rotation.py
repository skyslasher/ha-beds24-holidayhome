"""Entscheidet, wann ein WLAN ein neues Passwort braucht.

Ohne Abhängigkeit von Home Assistant. Das Modul merkt sich je Passwort, welche
Gäste es kennen. Ein Wechsel ist fällig, sobald einer davon abgereist ist und
keiner der übrigen noch da ist.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
import secrets
from typing import Protocol

from .words import WORDS


class StayLike(Protocol):
    """Der Teil eines Aufenthalts aus Modul 2, der hier zählt."""

    unit_id: str
    start: datetime
    end: datetime

    @property
    def key(self) -> str: ...


@dataclass(slots=True)
class Decision:
    """Ergebnis einer Prüfung."""

    due: bool
    # Wechsel verpasst: der nächste Gast ist schon da und nutzt das alte Passwort.
    missed: bool
    # Aufenthalte, die gerade laufen, mit ihrem Ende.
    present: dict[str, datetime]
    next_check: datetime | None


def decide(
    now: datetime,
    stays: Iterable[StayLike],
    units: Collection[str],
    known_units: Collection[str],
    users: dict[str, datetime],
    delay: timedelta,
    grace: timedelta,
) -> Decision:
    """Prüft ein WLAN.

    `units` sind die Wohneinheiten des WLANs, `known_units` alle vorhandenen,
    `users` die Gäste, die das aktuelle Passwort kennen.
    """
    by_key = {s.key: s for s in stays if s.unit_id in units or s.key in users}
    present = {k: s for k, s in by_key.items() if s.start <= now < s.end}
    newcomers = present.keys() - users.keys()

    left = False
    waiting = False
    moments = [m for s in by_key.values() for m in (s.start, s.end, s.end + delay)]
    for key, last_end in users.items():
        if key in present:
            continue
        if stay := by_key.get(key):
            end = stay.end
        elif key.partition("|")[0] in known_units:
            end = now - delay  # storniert oder gelöscht
        else:
            end = last_end  # Wohneinheit entfernt: das letzte bekannte Ende gilt
            moments.append(end + delay)
        # Die Karenz nach der Abreise endet spätestens mit der nächsten Anreise.
        if (
            stay
            and stay.start > now
            or now >= end + delay
            or (now >= end and newcomers)
        ):
            left = True
        else:
            waiting = True

    settled = [k for k in newcomers if now - present[k].start > grace]
    staying = present.keys() & users.keys()
    return Decision(
        due=left and not waiting and not staying and not settled,
        missed=left and not staying and bool(settled),
        present={k: s.end for k, s in present.items()},
        next_check=min((m for m in moments if m > now), default=None),
    )


def new_password(current: str | None = None) -> str:
    """Drei verschiedene Wörter mit Bindestrichen, nie das aktuelle Passwort."""
    while True:
        password = "-".join(secrets.SystemRandom().sample(WORDS, 3))
        if password != current:
            return password
