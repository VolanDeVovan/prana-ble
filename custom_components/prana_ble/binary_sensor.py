"""Read-only flags of the unit."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core import PranaState

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PranaBinarySensorDescription(BinarySensorEntityDescription):
    """A boolean of the unit's state."""

    value_fn: Callable[[PranaState], bool]


BINARY_SENSORS: tuple[PranaBinarySensorDescription, ...] = (
    PranaBinarySensorDescription(
        key="defrosting",
        translation_key="defrosting",
        value_fn=lambda state: state.defrosting,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        PranaBinarySensor(coordinator, description) for description in BINARY_SENSORS
    )


class PranaBinarySensor(PranaEntity, BinarySensorEntity):
    """A read-only flag of the unit."""

    entity_description: PranaBinarySensorDescription

    def __init__(
        self, coordinator: PranaCoordinator, description: PranaBinarySensorDescription
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        """Return the unit's value."""
        return self.entity_description.value_fn(self.unit)
