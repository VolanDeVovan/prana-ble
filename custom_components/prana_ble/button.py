"""One-shot actions."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core.protocol import clock_frame

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    async_add_entities([PranaSyncClockButton(entry.runtime_data)])


class PranaSyncClockButton(PranaEntity, ButtonEntity):
    """Set the unit's clock from Home Assistant's.

    Disabled by default: the frame is documented by a single implementation
    and its effect cannot be read back.
    """

    _attr_translation_key = "sync_clock"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: PranaCoordinator) -> None:
        """Initialise the button."""
        super().__init__(coordinator, "sync_clock")

    async def async_press(self) -> None:
        """Send the current local time."""
        await self.coordinator.async_send_frame(clock_frame(dt_util.now()))
