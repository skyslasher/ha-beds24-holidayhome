"""Hochladen und Löschen per FTP oder FTPS (explizites TLS).

`ftplib` blockiert, deshalb läuft alles im Executor.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import ftplib
import io
import logging
import ssl
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.util.ssl import client_context, client_context_no_verify

from .const import CONF_ENCRYPTION, ENCRYPT_NONE, ENCRYPT_VERIFY

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 30


class WebspaceError(Exception):
    """Fehler am Webspace. `key` ist der Schlüssel der Übersetzung."""

    def __init__(self, key: str, text: str) -> None:
        super().__init__(text)
        self.key = key


class ConnectionFailed(WebspaceError):
    """Keine Verbindung oder Anmeldung: betrifft alle Dateien."""


@dataclass(frozen=True, slots=True)
class Upload:
    """Legt eine Datei an oder ersetzt sie."""

    folder: str
    name: str
    content: bytes


@dataclass(frozen=True, slots=True)
class Delete:
    """Löscht eine Datei. Fehlt sie schon, ist das ein Erfolg."""

    folder: str
    name: str


class _FtpTls(ftplib.FTP_TLS):
    """Nutzt für Datenverbindungen dieselbe TLS-Sitzung.

    Viele Server verlangen das, ftplib macht es nicht von selbst.
    """

    def ntransfercmd(
        self, cmd: str, rest: int | str | None = None
    ) -> tuple[Any, int | None]:
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            assert isinstance(self.sock, ssl.SSLSocket)
            conn = self.context.wrap_socket(
                conn, server_hostname=self.host, session=self.sock.session
            )
        return conn, size


class Webspace:
    """Zugang zum Webspace. Jeder Aufruf öffnet eine eigene Verbindung."""

    def __init__(self, hass: HomeAssistant, data: Mapping[str, Any]) -> None:
        self._hass = hass
        self._host: str = data[CONF_HOST]
        self._port = int(data[CONF_PORT])
        self._user: str = data[CONF_USERNAME]
        self._password: str = data[CONF_PASSWORD]
        self._encryption: str = data[CONF_ENCRYPTION]

    @property
    def server(self) -> str:
        """Kennung des Zugangs, um einen Wechsel zu bemerken."""
        return f"{self._user}@{self._host.lower()}:{self._port}"

    async def async_run(
        self, operations: Iterable[Upload | Delete]
    ) -> list[WebspaceError | None]:
        """Führt alles über eine Verbindung aus und nennt je Schritt den Fehler."""
        return await self._hass.async_add_executor_job(self._run, list(operations))

    def _run(self, operations: list[Upload | Delete]) -> list[WebspaceError | None]:
        results: list[WebspaceError | None] = []
        try:
            with self._connect() as ftp:
                home = ftp.pwd()
                for operation in operations:
                    results.append(_execute(ftp, home, operation))
        except ConnectionFailed as err:
            results.extend([err] * (len(operations) - len(results)))
        return results

    @contextmanager
    def _connect(self) -> Iterator[ftplib.FTP]:
        ftp: ftplib.FTP
        if self._encryption == ENCRYPT_NONE:
            ftp = ftplib.FTP(timeout=TIMEOUT)
        else:
            verify = self._encryption == ENCRYPT_VERIFY
            ftp = _FtpTls(
                context=client_context() if verify else client_context_no_verify(),
                timeout=TIMEOUT,
            )
        try:
            try:
                ftp.connect(self._host, self._port)
                if isinstance(ftp, ftplib.FTP_TLS):
                    # Vor der Anmeldung, damit das Passwort nie offen übertragen wird.
                    _start_tls(ftp)
                ftp.login(self._user, self._password)
                if isinstance(ftp, ftplib.FTP_TLS):
                    ftp.prot_p()
            except ftplib.error_perm as err:
                raise ConnectionFailed(
                    "invalid_auth", f"FTP-Anmeldung abgelehnt ({_code(err)})"
                ) from err
            yield ftp
        except ssl.SSLCertVerificationError as err:
            raise ConnectionFailed(
                "certificate", "Das Zertifikat des FTP-Servers ist nicht gültig"
            ) from err
        except (*ftplib.all_errors, ValueError) as err:
            _LOGGER.debug("FTP-Verbindung gescheitert: %s", type(err).__name__)
            raise ConnectionFailed(
                "cannot_connect",
                f"Der FTP-Server ist nicht erreichbar ({_code(err)})",
            ) from err
        finally:
            ftp.close()


def _start_tls(ftp: ftplib.FTP_TLS) -> None:
    try:
        ftp.auth()
    except ftplib.error_perm as err:
        raise ConnectionFailed(
            "no_tls", f"Der FTP-Server bietet keine Verschlüsselung an ({_code(err)})"
        ) from err


def _execute(
    ftp: ftplib.FTP, home: str, operation: Upload | Delete
) -> WebspaceError | None:
    """Nur abgebrochene Verbindungen verlassen diese Funktion als Ausnahme."""
    try:
        try:
            ftp.cwd(home)
            if operation.folder:
                ftp.cwd(operation.folder)
        except ftplib.error_perm as err:
            return WebspaceError(
                "folder_missing", f"Der Ordner ist nicht erreichbar ({_code(err)})"
            )
        if isinstance(operation, Upload):
            ftp.storbinary(f"STOR {operation.name}", io.BytesIO(operation.content))
            size = _size(ftp, operation.name)
            if size is not None and size != len(operation.content):
                return WebspaceError("not_writable", "Die Datei kam unvollständig an")
        else:
            _delete(ftp, operation.name)
    except (ftplib.error_perm, ftplib.error_temp) as err:
        if _code(err) == "421":
            raise
        # Der Text der Antwort kann den geheimen Dateinamen enthalten.
        return WebspaceError(
            "not_writable", f"Der FTP-Server lehnt den Vorgang ab ({_code(err)})"
        )
    return None


def _size(ftp: ftplib.FTP, name: str) -> int | None:
    try:
        ftp.voidcmd("TYPE I")
        return ftp.size(name)
    except (ftplib.error_perm, ftplib.error_temp):
        return None


def _delete(ftp: ftplib.FTP, name: str) -> None:
    try:
        ftp.delete(name)
    except ftplib.error_perm:
        # 550 heißt "gibt es nicht" oder "darfst du nicht".
        try:
            names = ftp.nlst()
        except ftplib.error_perm as err:
            # Manche Server melden so einen leeren Ordner.
            if _code(err) != "550":
                raise
            names = []
        if any(entry.rpartition("/")[2] == name for entry in names):
            raise


def _code(err: Exception) -> str:
    """FTP-Code oder Art des Fehlers, ohne Text vom Server."""
    text = str(err)[:3]
    if isinstance(err, ftplib.Error) and text.isdigit():
        return text
    return "Zeitüberschreitung" if isinstance(err, TimeoutError) else type(err).__name__
