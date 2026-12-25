"""Vorlauf, Betriebsart und Messwerte je Anlage."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import PlantEntity
from .plant import HeatingEntry, Plant


@dataclass(frozen=True, kw_only=True)
class PlantSensorDescription(SensorEntityDescription):
    """Beschreibt einen Sensor und woher sein Wert kommt."""

    value: Callable[[Plant], float | str | datetime | None]
    water_only: bool = False


SENSORS = (
    PlantSensorDescription(
        key="lead",
        # Ohne device_class, damit Home Assistant die Einheit nicht umrechnet.
        # Modul 2 erwartet Minuten.
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value=lambda plant: plant.lead,
    ),
    PlantSensorDescription(
        key="status",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "disabled",
            "no_window",
            "unknown_demand",
            "idle",
            "comfort",
            "legionella",
        ],
        value=lambda plant: plant.status,
    ),
    PlantSensorDescription(
        key="measured_rate",
        native_unit_of_measurement="K/h",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda plant: plant.measured_rate,
    ),
    PlantSensorDescription(
        key="last_run",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda plant: plant.last_run,
        water_only=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Legt die Sensoren an."""
    for plant in entry.runtime_data.values():
        async_add_entities(
            [
                PlantSensor(plant, description)
                for description in SENSORS
                if plant.is_water or not description.water_only
            ],
            config_subentry_id=plant.id,
        )


class PlantSensor(PlantEntity, SensorEntity):
    """Ein Wert der Anlage."""

    entity_description: PlantSensorDescription

    def __init__(self, plant: Plant, description: PlantSensorDescription) -> None:
        super().__init__(plant, description.key)
        self.entity_description = description

    async def async_added_to_hass(self) -> None:
        """Nennt der Anlage ihre Vorlauf-Entität."""
        await super().async_added_to_hass()
        if self.entity_description.key == "lead":
            self.plant.lead_entity = self.entity_id

    @property
    def native_value(self) -> float | str | datetime | None:
        """Aktueller Wert."""
        return self.entity_description.value(self.plant)
