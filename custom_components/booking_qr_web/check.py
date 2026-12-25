"""Prüft bei der Einrichtung Schreibrechte und öffentliche Adresse."""

from __future__ import annotations

import secrets

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .ftp import Delete, Upload, Webspace, WebspaceError

TIMEOUT = aiohttp.ClientTimeout(total=20)


def new_name() -> str:
    """256 Bit Zufall. Aus der Buchungsnummer wäre ein Hash erratbar."""
    return f"{secrets.token_hex(32)}.png"


async def async_check_folder(space: Webspace, folder: str) -> None:
    """Legt eine Testdatei an und löscht sie wieder; wirft WebspaceError."""
    name = new_name()
    for error in await space.async_run(
        [Upload(folder, name, b"test"), Delete(folder, name)]
    ):
        if error:
            raise error


async def async_check_url(
    hass: HomeAssistant, space: Webspace, folder: str, prefix: str
) -> None:
    """Prüft, ob Ordner und URL-Präfix zusammenpassen; wirft WebspaceError."""
    name, content = new_name(), secrets.token_hex(16).encode()
    try:
        if error := (await space.async_run([Upload(folder, name, content)]))[0]:
            raise error
        if await _fetch(hass, prefix + name) != content:
            raise WebspaceError(
                "url_mismatch", "Unter der Adresse liegt die Testdatei nicht"
            )
        # Zeigt der Server den Ordnerinhalt, nützt der geheime Name nichts.
        if name.encode() in await _fetch(hass, prefix):
            raise WebspaceError("listing_public", "Der Ordnerinhalt ist öffentlich")
    finally:
        await space.async_run([Delete(folder, name)])


async def _fetch(hass: HomeAssistant, url: str) -> bytes:
    try:
        async with async_get_clientsession(hass).get(url, timeout=TIMEOUT) as response:
            return await response.read() if response.status == 200 else b""
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise WebspaceError(
            "url_unreachable", f"Adresse nicht erreichbar ({type(err).__name__})"
        ) from err
