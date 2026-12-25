"""Zeichnet QR-Codes als PNG."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import segno
import segno.helpers

CARD_WIDTH = 800
MARGIN = 40
# Beigelegt, weil die Standardschrift von Pillow keine Umlaute kennt.
FONT = Path(__file__).with_name("DejaVuSans.ttf")


def _code(ssid: str, password: str, hidden: bool) -> segno.QRCode:
    """QR-Code, den die Kamera-App von iPhone und Android als WLAN erkennt."""
    return segno.helpers.make_wifi(
        ssid=ssid, password=password, security="WPA", hidden=hidden
    )


def _png(code: segno.QRCode, scale: int) -> bytes:
    buffer = io.BytesIO()
    code.save(buffer, kind="png", scale=scale)
    return buffer.getvalue()


def qr_png(ssid: str, password: str, hidden: bool) -> bytes:
    """Nur der QR-Code."""
    return _png(_code(ssid, password, hidden), 12)


def _font(text: str, size: int) -> ImageFont.FreeTypeFont:
    """Größte Schrift bis `size`, mit der der Text in die Breite passt."""
    while True:
        font = ImageFont.truetype(FONT, size)
        if size <= 16 or font.getlength(text) <= CARD_WIDTH - 2 * MARGIN:
            return font
        size -= 2


def card_png(ssid: str, password: str, hidden: bool) -> bytes:
    """QR-Code mit WLAN-Name und Passwort darunter, für Geräte ohne Kamera."""
    code = _code(ssid, password, hidden)
    # Ganze Bildpunkte je Kästchen, damit der Code scharf bleibt.
    scale = CARD_WIDTH // code.symbol_size()[0]
    qr = Image.open(io.BytesIO(_png(code, scale))).convert("RGB")

    card = Image.new("RGB", (CARD_WIDTH, qr.height + 170), "white")
    card.paste(qr, ((CARD_WIDTH - qr.width) // 2, 0))
    draw = ImageDraw.Draw(card)
    middle = CARD_WIDTH // 2
    top = qr.height
    draw.text((middle, top + 20), ssid, "#444444", _font(ssid, 40), anchor="mm")
    draw.text((middle, top + 95), password, "black", _font(password, 56), anchor="mm")
    buffer = io.BytesIO()
    card.save(buffer, "PNG")
    return buffer.getvalue()
