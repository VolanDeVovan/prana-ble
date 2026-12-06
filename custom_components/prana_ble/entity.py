"""Base entity for the Prana BLE integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import PranaCoordinator
from .prana_core import PranaState


class PranaEntity(CoordinatorEntity[PranaCoordinator]):
    """An entity that mirrors part of a Prana unit's state."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: PranaCoordinator, key: str) -> None:
        """Bind the entity to its unit."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            name=coordinator.config_entry.title,
            manufacturer=MANUFACTURER,
            model="Recuperator",
        )

    @property
    def available(self) -> bool:
        """Available while we hold a state that is not too old."""
        return super().available and self.coordinator.state is not None

    @property
    def unit(self) -> PranaState:
        """The unit's state; only valid while the entity is available."""
        state = self.coordinator.state
        assert state is not None
        return state
