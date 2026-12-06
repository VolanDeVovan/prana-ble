"""The recuperator itself: power, overall speed and operating mode."""

from __future__ import annotations

import math
from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import percentage_to_ranged_value, ranged_value_to_percentage

from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core import Preset, goals, preset_of

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fan entity."""
    async_add_entities([PranaFan(entry.runtime_data)])


class PranaFan(PranaEntity, FanEntity):
    """Power, speed and mode of a Prana unit."""

    _attr_name = None
    _attr_translation_key = "recuperator"
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    _attr_preset_modes = [preset.value for preset in Preset]

    def __init__(self, coordinator: PranaCoordinator) -> None:
        """Initialise the fan."""
        super().__init__(coordinator, "fan")
        self._attr_speed_count = coordinator.speed_count
        self._range = (1, coordinator.speed_count)

    @property
    def is_on(self) -> bool:
        """Return whether the unit is running."""
        return self.unit.power

    @property
    def percentage(self) -> int:
        """Return the overall speed."""
        level = min(self.unit.effective_speed, self._range[1])
        return ranged_value_to_percentage(self._range, level) if level else 0

    @property
    def preset_mode(self) -> str:
        """Return the operating mode."""
        return preset_of(self.unit).value

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn on, optionally straight into a speed or mode."""
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
        elif percentage:
            await self.async_set_percentage(percentage)
        else:
            await self.coordinator.async_execute(goals.set_power(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the unit off."""
        await self.coordinator.async_execute(goals.set_power(False))

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the overall speed; this also leaves automatic mode."""
        if percentage <= 0:
            await self.async_turn_off()
            return
        level = math.ceil(percentage_to_ranged_value(self._range, percentage))
        level = max(1, min(self._range[1], level))
        await self.coordinator.async_execute(goals.set_speed(level))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Switch the operating mode."""
        await self.coordinator.async_execute(goals.set_preset(Preset(preset_mode)))
