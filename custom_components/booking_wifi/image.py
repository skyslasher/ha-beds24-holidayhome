"""QR-Code je WLAN, einmal allein und einmal mit Name und Passwort."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BookingWifiCoordinator, BookingWifiEntry
from .entity import BookingWifiEntity
from .render import card_png, qr_png


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingWifiEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je WLAN zwei Bilder an."""
    coordinator = entry.runtime_data
    for key in coordinator.wifis:
        async_add_entities(
            [WifiImage(coordinator, key, kind) for kind in ("qr_code", "card")],
            config_subentry_id=key,
        )


class WifiImage(BookingWifiEntity, ImageEntity):
    """Bild, dessen Zustand der Zeitpunkt der letzten Änderung ist."""

    _attr_content_type = "image/png"

    def __init__(
        self, coordinator: BookingWifiCoordinator, subentry_id: str, kind: str
    ) -> None:
        BookingWifiEntity.__init__(self, coordinator, subentry_id, kind)
        ImageEntity.__init__(self, coordinator.hass)
        self._render = qr_png if kind == "qr_code" else card_png
        self._cache: tuple[datetime | None, bytes] | None = None
        self._attr_image_last_updated = self.wifi.seen_at

    @property
    def available(self) -> bool:
        """Ohne bekanntes Passwort gibt es kein Bild."""
        return self.wifi.password is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._attr_image_last_updated != self.wifi.seen_at:
            # Neues Token, damit Displays kein altes Bild aus dem Cache zeigen.
            self.async_update_token()
            self._attr_image_last_updated = self.wifi.seen_at
        super()._handle_coordinator_update()

    def image(self) -> bytes | None:
        """Zeichnet das Bild beim ersten Abruf nach einem Wechsel."""
        wifi = self.wifi
        if wifi.password is None:
            return None
        if self._cache is None or self._cache[0] != wifi.seen_at:
            self._cache = (
                wifi.seen_at,
                self._render(wifi.ssid, wifi.password, wifi.hidden),
            )
        return self._cache[1]
