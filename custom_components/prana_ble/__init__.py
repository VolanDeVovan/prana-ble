"""Prana recuperators over Bluetooth LE."""

from __future__ import annotations

from homeassistant.components import bluetooth
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant

from .const import PLATFORMS
from .coordinator import PranaConfigEntry, PranaCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: PranaConfigEntry) -> bool:
    """Set up one Prana unit.

    Setup never waits for the unit: on a weak link it may take minutes to
    reach, and the entities should exist (unavailable) in the meantime.
    """
    coordinator = PranaCoordinator(hass, entry)
    entry.runtime_data = coordinator

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            coordinator.async_handle_advertisement,
            bluetooth.BluetoothCallbackMatcher(address=coordinator.address, connectable=True),
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
    )
    if info := bluetooth.async_last_service_info(hass, coordinator.address, connectable=True):
        coordinator.rssi = info.rssi

    async def _stop(_event: Event) -> None:
        # Leave the unit free (and advertising) when Home Assistant goes down.
        await coordinator.client.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), f"prana_ble first refresh {coordinator.address}"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PranaConfigEntry) -> bool:
    """Unload a config entry and release the unit."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.client.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: PranaConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
