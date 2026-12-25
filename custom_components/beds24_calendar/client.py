"""Schmaler Client für die Beds24 API V2.

Geschrieben werden ausschließlich Info-Codes.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

import aiohttp

from homeassistant.util import dt as dt_util

from .const import BASE_URL

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=30)
MAX_PAGES = 100
TOKEN_MIN_AGE = timedelta(minutes=15)


class Beds24Error(Exception):
    """Beds24 ist nicht erreichbar oder antwortet unerwartet."""


class Beds24AuthError(Beds24Error):
    """Die Zugangsdaten sind ungültig oder haben zu wenig Rechte."""


class Beds24Refused(Beds24AuthError):
    """HTTP 403 beim Holen des Tokens: gesperrt oder ungültig, nicht erkennbar."""


class Beds24Client:
    """Kümmert sich um Token, Seiten und Fehler."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        refresh_token: str | None = None,
        long_life_token: str | None = None,
    ) -> None:
        self._session = session
        self._refresh_token = refresh_token
        self._long_life_token = long_life_token
        self._token: str | None = long_life_token
        self._token_expires: datetime | None = None
        self._token_fetched: datetime | None = None
        self.credits_remaining: int | None = None

    async def exchange_invite_code(self, code: str) -> str:
        """Tauscht den einmaligen Invite-Code gegen einen Refresh-Token."""
        path = "/authentication/setup"
        body = _checked(
            path,
            await self._send(
                path,
                headers={"code": code, "deviceName": "Home Assistant"},
                auth_request=True,
            ),
        )
        if not (refresh_token := body.get("refreshToken")):
            raise Beds24AuthError("Antwort ohne Refresh-Token")
        self._refresh_token = refresh_token
        self._set_token(body)
        return refresh_token

    @property
    def read_only(self) -> bool:
        """Langlebige Token gibt es bei Beds24 nur mit Leserechten."""
        return self._long_life_token is not None

    async def token_details(self) -> dict[str, Any]:
        """Liefert Kontonummer und Rechte des Tokens."""
        body = await self._get("/authentication/details")
        if body.get("validToken") is False:
            raise Beds24AuthError("Token ist ungültig")
        return body.get("token") or {}

    async def properties(self) -> list[dict[str, Any]]:
        """Alle Unterkünfte samt Räumen."""
        return await self._get_all("/properties", {"includeAllRooms": "true"})

    async def bookings(self, **params: str) -> list[dict[str, Any]]:
        """Buchungen mit Info-Codes.

        Es wird absichtlich nie nach mehreren Räumen oder Status zugleich
        gefiltert, damit eine abweichende Listen-Schreibweise der API nicht
        unbemerkt Buchungen ausblendet.
        """
        return await self._get_all("/bookings", {**params, "includeInfoItems": "true"})

    async def save_info_items(self, items: dict[str, dict[str, Any]]) -> dict[str, str]:
        """Schreibt je Buchung einen Info-Code, alle in einer Anfrage.

        Mit ID wird ein Eintrag geändert, sonst angelegt. Liefert die von Beds24
        abgelehnten Buchungen mit Grund.
        """
        payload = [
            {"id": int(booking_id), "infoItems": [item]}
            for booking_id, item in items.items()
        ]
        body = await self._authorized("/bookings", method="post", json=payload)
        if isinstance(body, dict):
            body = [body]
        if not isinstance(body, list) or not body:
            raise Beds24Error("Unerwartete Antwort beim Schreiben")
        if len(body) != len(items):
            # Nicht zuzuordnen. Ob alles ankam, zeigt der nächste Abruf.
            reasons = "; ".join(filter(None, map(_messages, body)))
            if not any(_succeeded(result) for result in body):
                raise Beds24Error(reasons or "Beds24 hat nichts gespeichert")
            _LOGGER.warning("Unvollständige Antwort von Beds24 beim Schreiben")
            return {}
        rejected = {}
        for (booking_id, item), result in zip(items.items(), body, strict=True):
            # Der Text ist geheim und darf nicht mit der Meldung ins Protokoll.
            reason = _messages(result).replace(str(item["text"]), "...")
            if not _succeeded(result):
                rejected[booking_id] = "Beds24 hat den Info-Code nicht gespeichert" + (
                    f" ({reason})" if reason else ""
                )
            elif reason:
                _LOGGER.warning(
                    "Hinweis von Beds24 zu Buchung %s: %s", booking_id, reason
                )
        return rejected

    async def _get_all(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            body = await self._get(path, {**params, "page": str(page)})
            data = body.get("data")
            if body.get("success") is not True or not isinstance(data, list):
                raise Beds24Error(f"Unerwartete Antwort von {path}")
            items.extend(data)
            if not (body.get("pages") or {}).get("nextPageExists"):
                return items
        raise Beds24Error(f"{path} liefert mehr als {MAX_PAGES} Seiten")

    async def _get(
        self, path: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        return _checked(path, await self._authorized(path, params=params))

    async def _authorized(self, path: str, **kwargs: Any) -> Any:
        try:
            return await self._send(
                path, headers={"token": await self._get_token()}, **kwargs
            )
        except Beds24AuthError:
            # Lehnt Beds24 einen frischen Token ab, liegt es nicht an ihm. Jeder
            # neue kostet Abfragen und kann den Zugang zusätzlich sperren.
            if self._long_life_token or (
                self._token_fetched
                and dt_util.utcnow() - self._token_fetched < TOKEN_MIN_AGE
            ):
                raise
        # Der Zugriffstoken kann vorzeitig ungültig werden: einmal neu holen.
        self._token = None
        return await self._send(
            path, headers={"token": await self._get_token()}, **kwargs
        )

    async def _get_token(self) -> str:
        if self._token and (
            self._token_expires is None or dt_util.utcnow() < self._token_expires
        ):
            return self._token
        if not self._refresh_token:
            raise Beds24AuthError("Kein Refresh-Token vorhanden")
        path = "/authentication/token"
        body = _checked(
            path,
            await self._send(
                path,
                headers={"refreshToken": self._refresh_token},
                auth_request=True,
            ),
        )
        self._set_token(body)
        assert self._token
        return self._token

    def _set_token(self, body: dict[str, Any]) -> None:
        if not (token := body.get("token")):
            raise Beds24AuthError("Antwort ohne Token")
        self._token = token
        lifetime = max(int(body.get("expiresIn") or 3600) - 300, 60)
        self._token_fetched = dt_util.utcnow()
        self._token_expires = self._token_fetched + timedelta(seconds=lifetime)

    async def _send(
        self,
        path: str,
        *,
        headers: dict[str, str],
        method: str = "get",
        params: dict[str, str] | None = None,
        json: Any = None,
        auth_request: bool = False,
    ) -> Any:
        try:
            async with self._session.request(
                method,
                BASE_URL + path,
                headers=headers,
                params=params,
                json=json,
                timeout=TIMEOUT,
            ) as response:
                self._read_credits(response)
                status = response.status
                if status == 429:
                    raise Beds24Error("Das Abfragelimit von Beds24 ist erreicht")
                if status >= 400:
                    text = f"{path}: HTTP {status}{await _error_text(response)}"
                    if status == 403 and auth_request:
                        raise Beds24Refused(text)
                    if status in (401, 403) or (auth_request and status == 400):
                        raise Beds24AuthError(text)
                    raise Beds24Error(text)
                return await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise Beds24Error(f"{path}: {type(err).__name__}") from err

    def _read_credits(self, response: aiohttp.ClientResponse) -> None:
        # Wiki und API-Beschreibung nennen verschiedene Namen für diese Angabe.
        for name in ("X-FiveMinCreditLimit-Remaining", "x-five-min-limit-remaining"):
            try:
                self.credits_remaining = int(float(response.headers[name]))
            except (KeyError, ValueError):
                continue
            return


def _succeeded(result: Any) -> bool:
    return isinstance(result, dict) and result.get("success") is True


def _messages(result: Any) -> str:
    """Begründungen, die Beds24 je Eintrag mitschickt."""
    if not isinstance(result, dict):
        return ""
    found: list[str] = []
    for kind in ("errors", "warnings"):
        entries = result.get(kind)
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict):
                parts = (entry.get("field"), entry.get("message"))
                found.append(": ".join(str(part) for part in parts if part))
            else:
                found.append(str(entry))
    return "; ".join(text for text in found if text)[:300]


async def _error_text(response: aiohttp.ClientResponse) -> str:
    """Die Begründung von Beds24 zu einem Fehlercode."""
    try:
        body = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return f" ({str(error)[:200]})" if error else ""


def _checked(path: str, body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or body.get("success") is False:
        raise Beds24Error(f"{path}: Beds24 meldet einen Fehler")
    return body
