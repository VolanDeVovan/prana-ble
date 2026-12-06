"""On/off features of the unit, and the Bluetooth hand-over switch."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import STATE_OFF, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core import Goal, PranaState, goals

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PranaSwitchDescription(SwitchEntityDescription):
    """A boolean of the unit's state and the goal that changes it."""

    value_fn: Callable[[PranaState], bool]
    goal_fn: Callable[[bool], Goal]


SWITCHES: tuple[PranaSwitchDescription, ...] = (
    PranaSwitchDescription(
        key="flows_locked",
        translation_key="flows_locked",
        value_fn=lambda state: state.flows_locked,
        goal_fn=goals.set_flows_locked,
    ),
    PranaSwitchDescription(
        key="heating",
        translation_key="heating",
        value_fn=lambda state: state.heating,
        goal_fn=goals.set_heating,
    ),
    PranaSwitchDescription(
        key="winter",
        translation_key="winter",
        value_fn=lambda state: state.winter,
        goal_fn=goals.set_winter,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(PranaSwitch(coordinator, description) for description in SWITCHES),
            PranaConnectionSwitch(coordinator),
        ]
    )


class PranaSwitch(PranaEntity, SwitchEntity):
    """A toggle on the unit."""

    entity_description: PranaSwitchDescription

    def __init__(self, coordinator: PranaCoordinator, description: PranaSwitchDescription) -> None:
        """Initialise the switch."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        """Return the unit's value."""
        return self.entity_description.value_fn(self.unit)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch on."""
        await self.coordinator.async_execute(self.entity_description.goal_fn(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch off."""
        await self.coordinator.async_execute(self.entity_description.goal_fn(False))


class PranaConnectionSwitch(PranaEntity, SwitchEntity, RestoreEntity):
    """Whether Home Assistant may hold the unit's only Bluetooth connection.

    A Prana talks to one client at a time. Switching this off disconnects
    and stops polling so that the phone app can connect.
    """

    _attr_translation_key = "connection"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: PranaCoordinator) -> None:
        """Initialise the switch."""
        super().__init__(coordinator, "connection")

    @property
    def available(self) -> bool:
        """Always available: it is how the unit is brought back."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether connecting is allowed."""
        return self.coordinator.client.enabled

    async def async_added_to_hass(self) -> None:
        """Restore a hand-over that was in effect before the restart."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_OFF:
            await self.coordinator.async_set_connection_enabled(False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Take the unit back."""
        await self.coordinator.async_set_connection_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Release the unit."""
        await self.coordinator.async_set_connection_enabled(False)
        self.async_write_ha_state()
