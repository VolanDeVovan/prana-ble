"""Air flow direction and what the unit's screen shows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core import Airflow, DisplayMode, Goal, PranaState, airflow_of, goals

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PranaSelectDescription(SelectEntityDescription):
    """A choice on the unit and the goal that changes it."""

    value_fn: Callable[[PranaState], str | None]
    goal_fn: Callable[[str], Goal]


def _display_option(state: PranaState) -> str | None:
    return state.display.name.lower() if state.display is not None else None


SELECTS: tuple[PranaSelectDescription, ...] = (
    PranaSelectDescription(
        key="airflow",
        translation_key="airflow",
        options=[airflow.value for airflow in Airflow],
        value_fn=lambda state: airflow_of(state).value,
        goal_fn=lambda option: goals.set_airflow(Airflow(option)),
    ),
    PranaSelectDescription(
        key="display",
        translation_key="display",
        entity_category=EntityCategory.CONFIG,
        options=[mode.name.lower() for mode in DisplayMode],
        value_fn=_display_option,
        goal_fn=lambda option: goals.set_display(DisplayMode[option.upper()]),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selects."""
    async_add_entities(PranaSelect(entry.runtime_data, description) for description in SELECTS)


class PranaSelect(PranaEntity, SelectEntity):
    """A choice on the unit."""

    entity_description: PranaSelectDescription

    def __init__(self, coordinator: PranaCoordinator, description: PranaSelectDescription) -> None:
        """Initialise the select."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def current_option(self) -> str | None:
        """Return the unit's value."""
        return self.entity_description.value_fn(self.unit)

    async def async_select_option(self, option: str) -> None:
        """Change the unit's value."""
        await self.coordinator.async_execute(self.entity_description.goal_fn(option))
