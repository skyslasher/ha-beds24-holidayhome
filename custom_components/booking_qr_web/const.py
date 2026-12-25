"""Konstanten der QR-Codes auf dem Webspace."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "booking_qr_web"
DEFAULT_PORT: Final = 21

CONF_ENCRYPTION: Final = "encryption"
CONF_FOLDER: Final = "folder"
ENCRYPT_VERIFY: Final = "tls"
ENCRYPT_NO_VERIFY: Final = "tls_unverified"
ENCRYPT_NONE: Final = "none"
ENCRYPTIONS: Final = [ENCRYPT_VERIFY, ENCRYPT_NO_VERIFY, ENCRYPT_NONE]

CONF_URL_PREFIX: Final = "url_prefix"
CONF_INFO_CODE: Final = "info_code"
CONF_RETRIES: Final = "retries"
CONF_RETRY_MINUTES: Final = "retry_minutes"
CONF_NOTIFY: Final = "notify"
CONF_CHECK_URL: Final = "check_url"

DEFAULT_INFO_CODE: Final = "QRCODEURL"
DEFAULT_RETRIES: Final = 3
DEFAULT_RETRY_MINUTES: Final = 10

# Der Takt, in dem fällige Wiederholungen und Löschungen gesucht werden.
TICK: Final = timedelta(minutes=1)
REMINDER: Final = timedelta(hours=24)
