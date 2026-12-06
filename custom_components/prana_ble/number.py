"""Separate supply/exhaust speeds and screen brightness."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core import MAX_BRIGHTNESS, MIN_BRIGHTNESS, Flow, Goal, PranaState, goals

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PranaNumberDescription(NumberEntityDescription):
    """A level on the unit and the goal that changes it."""

    value_fn: Callable[[PranaState], int]
    goal_fn: Callable[[int], Goal]
    # True for fan speeds, whose upper bound is the configured speed count.
    is_speed: bool = False


NUMBERS: tuple[PranaNumberDescription, ...] = (
    PranaNumberDescription(
        key="supply_speed",
        translation_key="supply_speed",
        native_min_value=1,
        native_step=1,
        mode=NumberMode.SLIDER,
        is_speed=True,
        value_fn=lambda state: state.supply_speed,
        goal_fn=lambda level: goals.set_flow_speed(Flow.SUPPLY, level),
    ),
    PranaNumberDescription(
        key="exhaust_speed",
        translation_key="exhaust_speed",
        native_min_value=1,
        native_step=1,
        mode=NumberMode.SLIDER,
        is_speed=True,
        value_fn=lambda state: state.exhaust_speed,
        goal_fn=lambda level: goals.set_flow_speed(Flow.EXHAUST, level),
    ),
    PranaNumberDescription(
        key="brightness",
        translation_key="brightness",
        entity_category=EntityCategory.CONFIG,
        native_min_value=MIN_BRIGHTNESS,
        native_max_value=MAX_BRIGHTNESS,
        native_step=1,
        mode=NumberMode.SLIDER,
        value_fn=lambda state: state.brightness,
        goal_fn=goals.set_brightness,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers."""
    async_add_entities(PranaNumber(entry.runtime_data, description) for description in NUMBERS)


class PranaNumber(PranaEntity, NumberEntity):
    """A level on the unit."""

    entity_description: PranaNumberDescription

    def __init__(self, coordinator: PranaCoordinator, description: PranaNumberDescription) -> None:
        """Initialise the number."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        if description.is_speed:
            self._attr_native_max_value = coordinator.speed_count

    @property
    def native_value(self) -> int:
        """Return the unit's value."""
        return self.entity_description.value_fn(self.unit)

    async def async_set_native_value(self, value: float) -> None:
        """Change the unit's value."""
        await self.coordinator.async_execute(self.entity_description.goal_fn(round(value)))
