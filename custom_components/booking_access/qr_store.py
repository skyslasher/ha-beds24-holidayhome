"""Ablage der QR-Codes. Wer das Bild hat, kann die Türen öffnen."""

from __future__ import annotations

from collections.abc import Iterable
import os
from pathlib import Path
import re
import shutil

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import STORAGE_DIR

from .const import DOMAIN


class QrStore:
    """PNG-Dateien unter .storage, nur für den Benutzer von Home Assistant lesbar.

    Bewusst nicht unter `www` oder `media`: Diese Ordner sind über das Netz
    erreichbar, `www` sogar ohne Anmeldung.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._folder = Path(hass.config.path(STORAGE_DIR, f"{DOMAIN}_qr", entry_id))

    def _path(self, key: str) -> Path:
        # Die Nummer kann aus einer Bemerkung in UniFi Access stammen.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise ValueError(key)
        return self._folder / f"{key}.png"

    async def async_read(self, key: str) -> bytes | None:
        """Das Bild oder None."""

        def read() -> bytes | None:
            try:
                return self._path(key).read_bytes()
            except (OSError, ValueError):
                return None

        return await self._hass.async_add_executor_job(read)

    async def async_write(self, key: str, content: bytes) -> None:
        """Ersetzt das Bild in einem Schritt."""

        def write() -> None:
            path = self._path(key)
            self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.unlink(missing_ok=True)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as file:
                file.write(content)
            temporary.replace(path)

        await self._hass.async_add_executor_job(write)

    async def async_prune(self, keep: Iterable[str]) -> set[str]:
        """Löscht Bilder beendeter Zugänge und nennt die vorhandenen."""
        wanted = set(keep)

        def prune() -> set[str]:
            found = set()
            for path in self._folder.glob("*"):
                if path.suffix == ".png" and path.stem in wanted:
                    found.add(path.stem)
                else:
                    path.unlink(missing_ok=True)
            return found

        return await self._hass.async_add_executor_job(prune)

    async def async_remove(self) -> None:
        """Löscht alle Bilder."""
        await self._hass.async_add_executor_job(
            lambda: shutil.rmtree(self._folder, ignore_errors=True)
        )
