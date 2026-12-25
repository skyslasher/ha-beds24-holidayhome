"""QR-Codes der nächsten Zugänge, zum Ansehen in der Oberfläche."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import SHOWN_ACCESSES
from .entity import BookingAccessEntity
from .manager import BookingAccessEntry, Manager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BookingAccessEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt je angezeigtem Zugang ein Bild an."""
    async_add_entities(
        UpcomingQrImage(hass, entry.runtime_data, index)
        for index in range(SHOWN_ACCESSES)
    )


class UpcomingQrImage(BookingAccessEntity, ImageEntity):
    """QR-Code zum gleich nummerierten Zugang.

    Ab Werk ausgeschaltet: Jede in Home Assistant angemeldete Person könnte das
    Bild sehen, auch ein Display in der Wohnung.
    """

    _attr_content_type = "image/png"
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = None

    def __init__(self, hass: HomeAssistant, manager: Manager, index: int) -> None:
        ImageEntity.__init__(self, hass)
        BookingAccessEntity.__init__(self, manager, "upcoming_qr")
        self._index = index
        self._attr_unique_id = f"{manager.entry.entry_id}_upcoming_qr_{index + 1}"
        self._attr_translation_placeholders = {"number": str(index + 1)}
        self._update()

    async def async_added_to_hass(self) -> None:
        """Folgt jedem Abgleich."""
        self.async_on_remove(self.manager.async_subscribe(self._updated))

    @property
    def _booking_id(self) -> str | None:
        rows = self.manager.overview
        return rows[self._index]["booking_id"] if self._index < len(rows) else None

    @callback
    def _update(self) -> None:
        saved = self.manager.qr_saved(self._booking_id) if self._booking_id else None
        self._attr_available = saved is not None
        self._attr_image_last_updated = dt_util.parse_datetime(saved) if saved else None

    @callback
    def _updated(self) -> None:
        self._update()
        self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        """Das Bild aus der geschützten Ablage."""
        if (booking_id := self._booking_id) is None:
            return None
        return await self.manager.async_qr_code(booking_id)
