"""Rechenkern: Welche Sprache und welcher Modus gelten gerade?

Alles ergibt sich aus dem Buchungsstand und der Uhrzeit. Deshalb stimmt das
Ergebnis auch nach einem Neustart oder einer geänderten Buchung.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from homeassistant.generated.languages import LANGUAGES

# Gleiche Regel wie beim Filter der Zeitfenster in der Buchungssteuerung.
FALSE_VALUES = {"", "0", "nein", "no", "false", "off", "aus"}

_CODES = {code.casefold(): code for code in LANGUAGES}

# Info-Felder werden von Hand gepflegt, deshalb gelten auch ausgeschriebene
# Namen. Dazu kommen Codes, die Home Assistant anders schreibt.
_ALIASES = {
    alias: code
    for code, aliases in {
        "cs": "tschechisch czech čeština cz",
        "da": "dänisch danish dansk dk",
        "de": "deutsch german ger deu",
        "en": "englisch english eng",
        "es": "spanisch spanish español",
        "fi": "finnisch finnish suomi",
        "fr": "französisch french français",
        "hr": "kroatisch croatian hrvatski",
        "hu": "ungarisch hungarian magyar",
        "it": "italienisch italian italiano",
        "nb": "no norwegisch norwegian norsk",
        "nl": "niederländisch holländisch dutch nederlands",
        "pl": "polnisch polish polski",
        "pt": "portugiesisch portuguese português",
        "ro": "rumänisch romanian română",
        "ru": "russisch russian русский",
        "sk": "slowakisch slovak slovenčina",
        "sl": "slowenisch slovenian slovenščina",
        "sv": "schwedisch swedish svenska",
        "tr": "türkisch turkish türkçe",
        "uk": "ukrainisch ukrainian українська",
        "zh-Hans": "zh zh-cn zh-sg chinesisch chinese 中文",
        "zh-Hant": "zh-tw zh-hk zh-mo",
    }.items()
    for alias in aliases.split()
}


class Stay(Protocol):
    """Der Teil eines Aufenthalts aus der Buchungssteuerung, der hier zählt."""

    unit_id: str
    start: datetime
    end: datetime
    data: dict[str, Any]

    @property
    def key(self) -> str:
        """Eindeutiger Schlüssel des Aufenthalts."""


def parse_language(value: Any) -> str | None:
    """Übersetzt `de`, `DE`, `de_AT` oder `Deutsch` in einen Sprachcode."""
    text = str(value or "").strip().casefold().replace("_", "-")
    while text:
        if code := _CODES.get(text) or _ALIASES.get(text):
            return code
        text = text.rpartition("-")[0]
    return None


@dataclass(frozen=True, slots=True)
class Interface:
    """Eine Gruppe von Displays in einer Wohneinheit."""

    unit_id: str
    default_language: str
    fallback_language: str
    language_key: str | None = None
    lead: timedelta = timedelta()
    owner_key: str | None = None
    owner_values: list[str] = field(default_factory=list)

    def language(self, data: Mapping[str, Any]) -> str:
        """Sprache einer Buchung.

        Ohne Angabe gilt die Standardsprache, bei einer unbekannten Sprache
        die Ersatzsprache.
        """
        value = str(data.get(self.language_key or "") or "").strip()
        if not value:
            return self.default_language
        return parse_language(value) or self.fallback_language

    def is_owner(self, data: Mapping[str, Any]) -> bool:
        """Ist das eine Eigentümerbuchung?"""
        if not self.owner_key:
            return False
        value = str(data.get(self.owner_key, "")).strip().casefold()
        if self.owner_values:
            return value in {v.strip().casefold() for v in self.owner_values}
        return value not in FALSE_VALUES


@dataclass(frozen=True, slots=True)
class State:
    """Was die Displays gerade zeigen sollen."""

    language: str
    owner_mode: bool
    # Buchung, aus der die Sprache stammt; None ohne Buchung.
    stay_key: str | None


def evaluate(
    interface: Interface, stays: Iterable[Stay], now: datetime
) -> tuple[State, datetime | None]:
    """Aktueller Zustand und der Zeitpunkt der nächsten möglichen Änderung."""
    stays = [stay for stay in stays if stay.unit_id == interface.unit_id]
    stays.sort(key=lambda stay: (stay.start, stay.key))
    current = [stay for stay in stays if stay.start <= now < stay.end]
    # Die Sprache darf vor der Anreise wechseln, aber erst nach der Abreise
    # des vorigen Gastes.
    soon = [stay for stay in stays if stay.start - interface.lead <= now < stay.start]
    shown = current[-1] if current else soon[0] if soon else None
    state = State(
        language=interface.language(shown.data)
        if shown
        else interface.default_language,
        # Bei überlappenden Buchungen geht der Gast vor.
        owner_mode=bool(current)
        and all(interface.is_owner(stay.data) for stay in current),
        stay_key=shown.key if shown else None,
    )
    moments = (
        moment
        for stay in stays
        for moment in (stay.start - interface.lead, stay.start, stay.end)
    )
    return state, min((m for m in moments if m > now), default=None)
