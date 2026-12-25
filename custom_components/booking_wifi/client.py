"""Zugriff auf die offizielle UniFi-Network-API mit API-Schlüssel."""

from __future__ import annotations

from typing import Any

import aiohttp

PAGE_SIZE = 100
TIMEOUT = aiohttp.ClientTimeout(total=20)

# Diese Felder liefert die API, nimmt sie beim Schreiben aber nicht an.
READ_ONLY = {"id", "metadata"}


class WifiError(Exception):
    """UniFi ist nicht erreichbar oder lehnt die Anfrage ab."""


class WifiAuthError(WifiError):
    """Der API-Schlüssel ist ungültig oder hat zu wenig Rechte."""


def passphrase(wifi: dict[str, Any]) -> str | None:
    """Das Passwort, falls UniFi es lesbar ausgibt."""
    value = (wifi.get("securityConfiguration") or {}).get("passphrase")
    if not isinstance(value, str) or not 8 <= len(value) <= 63:
        return None
    return None if not value.strip("*•") else value


def is_supported(wifi: dict[str, Any]) -> bool:
    """Nur WLANs mit genau einem gemeinsamen Passwort."""
    security = wifi.get("securityConfiguration") or {}
    return "PERSONAL" in security.get("type", "") and not security.get("presharedKeys")


class UnifiClient:
    """Liest WLANs und setzt ihr Passwort."""

    def __init__(
        self, session: aiohttp.ClientSession, host: str, api_key: str, site_id: str = ""
    ) -> None:
        self._session = session
        self._base = f"https://{host}/proxy/network/integration/v1"
        self._headers = {"X-API-KEY": api_key, "Accept": "application/json"}
        self._site = f"/sites/{site_id}"

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            async with self._session.request(
                method,
                self._base + path,
                headers=self._headers,
                timeout=TIMEOUT,
                allow_redirects=False,
                **kwargs,
            ) as response:
                if response.status in (401, 403):
                    raise WifiAuthError(f"UniFi antwortet mit {response.status}")
                if not 200 <= response.status < 300:
                    raise WifiError(
                        f"UniFi antwortet mit {response.status}"
                        f"{await self._reason(response)}"
                    )
                return await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise WifiError(f"UniFi nicht erreichbar: {type(err).__name__}") from err

    @staticmethod
    async def _reason(response: aiohttp.ClientResponse) -> str:
        """Nur der Fehlercode: der Meldungstext könnte das Passwort enthalten."""
        try:
            code = (await response.json(content_type=None)).get("code")
        except (aiohttp.ClientError, AttributeError, ValueError):
            return ""
        return f" ({code})" if isinstance(code, str) else ""

    async def _list(self, path: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        while True:
            page = await self._request(
                "get", path, params={"offset": len(items), "limit": PAGE_SIZE}
            )
            try:
                items += page["data"]
                if not page["data"] or len(items) >= page["totalCount"]:
                    return items
            except (KeyError, TypeError) as err:
                raise WifiError("Unerwartete Antwort von UniFi") from err

    async def sites(self) -> list[dict[str, Any]]:
        """Alle Standorte der Konsole."""
        return await self._list("/sites")

    async def wifis(self) -> list[dict[str, Any]]:
        """Alle WLANs des Standorts, ohne Passwörter."""
        return await self._list(f"{self._site}/wifi/broadcasts")

    async def wifi(self, wifi_id: str) -> dict[str, Any]:
        """Ein WLAN mit allen Einstellungen."""
        wifi = await self._request("get", f"{self._site}/wifi/broadcasts/{wifi_id}")
        if not isinstance(wifi, dict) or not isinstance(wifi.get("name"), str):
            raise WifiError("Unerwartete Antwort von UniFi")
        return wifi

    async def set_passphrase(self, wifi: dict[str, Any], password: str) -> None:
        """Schreibt das WLAN mit neuem Passwort zurück.

        Die API kennt nur das Ersetzen des ganzen WLANs. Deshalb geht alles
        unverändert zurück, was gerade gelesen wurde.
        """
        body = {key: value for key, value in wifi.items() if key not in READ_ONLY}
        body["securityConfiguration"] = {
            **wifi["securityConfiguration"],
            "passphrase": password,
        }
        await self._request(
            "put", f"{self._site}/wifi/broadcasts/{wifi['id']}", json=body
        )
