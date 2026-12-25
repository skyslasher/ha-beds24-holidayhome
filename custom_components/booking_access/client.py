"""Zugriff auf die lokale Schnittstelle von UniFi Access."""

from __future__ import annotations

import json as jsonlib
from typing import Any

import aiohttp

API = "/api/v1/developer"
PAGE_SIZE = 25
PNG = b"\x89PNG\r\n\x1a\n"
TIMEOUT = aiohttp.ClientTimeout(total=20)

AUTH_CODES = {"CODE_AUTH_FAILED", "CODE_ACCESS_TOKEN_INVALID", "CODE_UNAUTHORIZED"}


class AccessError(Exception):
    """UniFi Access ist nicht erreichbar oder antwortet unverständlich."""


class AccessAuthError(AccessError):
    """Token ungültig oder ohne das nötige Recht."""


class AccessRejected(Exception):
    """UniFi Access hat genau diese Anfrage abgelehnt."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    @property
    def not_found(self) -> bool:
        """Das angesprochene Objekt gibt es nicht."""
        return "NOT_EXIST" in self.code or "NOT_FOUND" in self.code


def _parse(status: int, content: bytes) -> dict[str, Any]:
    """Prüft die Antwort und liefert ihren Inhalt."""
    try:
        body = jsonlib.loads(content)
    except ValueError:
        body = None
    # Fehler stehen im Feld `code`, der HTTP-Status ist dabei oft 200.
    code = body.get("code") if isinstance(body, dict) else None
    if status == 401 or code in AUTH_CODES:
        raise AccessAuthError(str(code or status))
    if status == 429 or status >= 500 or not isinstance(code, str):
        raise AccessError(f"HTTP {status}")
    if code != "SUCCESS":
        raise AccessRejected(code)
    return body


class AccessClient:
    """Türen lesen, Gastnutzer verwalten."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        token: str,
    ) -> None:
        self._session = session
        self._base = f"https://{host}:{port}{API}"
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return _parse(*await self._send(method, path, json=json, params=params))

    async def _send(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> tuple[int, bytes]:
        try:
            async with self._session.request(
                method,
                self._base + path,
                headers=self._headers,
                json=json,
                params=params,
                timeout=TIMEOUT,
                # Sonst ginge das Token an ein fremdes Ziel.
                allow_redirects=False,
            ) as response:
                return response.status, await response.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AccessError(type(err).__name__) from err

    async def resources(self) -> dict[str, str]:
        """Türen und Türgruppen als {`art:id`: Name}."""
        doors = await self._request("GET", "/doors")
        groups = await self._request("GET", "/door_groups")
        found = {
            f"door:{door['id']}": door.get("full_name")
            or door.get("name")
            or door["id"]
            for door in doors.get("data") or []
        }
        for group in groups.get("data") or []:
            found[f"door_group:{group['id']}"] = (
                f"{group.get('name') or group['id']} (Gruppe)"
            )
        return found

    async def visitors(self) -> list[dict[str, Any]]:
        """Alle Gastnutzer über alle Seiten."""
        found: dict[str, dict[str, Any]] = {}
        page = 1
        while True:
            body = await self._request(
                "GET",
                "/visitors",
                params={"page_num": str(page), "page_size": str(PAGE_SIZE)},
            )
            items = body.get("data") or []
            new = {str(item["id"]): item for item in items} if items else {}
            fresh = new.keys() - found.keys()
            found.update(new)
            # Manche Versionen begrenzen die Seite selbst, daher nicht die Länge
            # prüfen, sondern lesen, bis nichts Neues mehr kommt.
            if not fresh:
                return list(found.values())
            page += 1

    async def visitor(self, visitor_id: str) -> dict[str, Any] | None:
        """Ein Gastnutzer oder None, wenn es ihn sicher nicht gibt."""
        try:
            return (await self._request("GET", f"/visitors/{visitor_id}")).get("data")
        except AccessRejected as err:
            if err.not_found:
                return None
            raise

    async def create(self, fields: dict[str, Any]) -> str:
        """Legt einen Gastnutzer an und liefert seine ID."""
        body = await self._request("POST", "/visitors", json=fields)
        try:
            return str(body["data"]["id"])
        except (KeyError, TypeError) as err:
            raise AccessError("Antwort ohne ID") from err

    async def update(self, visitor_id: str, fields: dict[str, Any]) -> None:
        """Ändert die angegebenen Felder."""
        await self._request("PUT", f"/visitors/{visitor_id}", json=fields)

    async def delete(self, visitor_id: str) -> None:
        """Löscht endgültig, nicht nur als storniert markiert."""
        try:
            await self._request(
                "DELETE", f"/visitors/{visitor_id}", params={"is_force": "true"}
            )
        except AccessRejected as err:
            if not err.not_found:
                raise

    async def set_pin(self, visitor_id: str, pin: str) -> None:
        """Weist eine PIN zu."""
        await self._request(
            "PUT", f"/visitors/{visitor_id}/pin_codes", json={"pin_code": pin}
        )

    async def clear_pin(self, visitor_id: str) -> None:
        """Entfernt die PIN."""
        await self._request("DELETE", f"/visitors/{visitor_id}/pin_codes")

    async def assign_qr(self, visitor_id: str) -> None:
        """Lässt UniFi Access einen QR-Code erzeugen (ab Version 3.3.10)."""
        await self._request("PUT", f"/visitors/{visitor_id}/qr_codes")

    async def download_qr(self, visitor_id: str) -> bytes:
        """Der QR-Code als PNG. Braucht das Recht view:credential."""
        status, content = await self._send(
            "GET", f"/credentials/qr_codes/download/{visitor_id}"
        )
        if status == 200 and content.startswith(PNG):
            return content
        _parse(status, content)
        raise AccessError("Antwort ohne Bild")
