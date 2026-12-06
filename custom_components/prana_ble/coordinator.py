"""Coordinator: bridges the Prana client and Home Assistant entities."""

from __future__ import annotations

from datetime import timedelta
import logging
import time

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_COMMAND_ATTEMPTS,
    CONF_IDLE_DISCONNECT,
    CONF_POLL_INTERVAL,
    CONF_SPEED_COUNT,
    CONF_UNAVAILABLE_AFTER,
    DEFAULT_COMMAND_ATTEMPTS,
    DEFAULT_IDLE_DISCONNECT,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_SPEED_COUNT,
    DEFAULT_UNAVAILABLE_AFTER,
    DOMAIN,
)
from .prana_core import (
    ClientConfig,
    ConnectionStatus,
    Goal,
    PranaClient,
    PranaCommandError,
    PranaDeviceNotFoundError,
    PranaDisabledError,
    PranaError,
    PranaState,
    PranaTimeoutError,
)

_LOGGER = logging.getLogger(__name__)

_WAKEUP_INTERVAL = 30.0

type PranaConfigEntry = ConfigEntry[PranaCoordinator]


class PranaCoordinator(DataUpdateCoordinator[PranaState | None]):
    """Poll one Prana unit and run commands against it."""

    config_entry: PranaConfigEntry

    def __init__(self, hass: HomeAssistant, entry: PranaConfigEntry) -> None:
        """Set up the client for the unit described by ``entry``."""
        options = entry.options
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(
                seconds=options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
            ),
            always_update=False,
        )
        self.address: str = entry.data[CONF_ADDRESS]
        self.speed_count: int = int(options.get(CONF_SPEED_COUNT, DEFAULT_SPEED_COUNT))
        self.rssi: int | None = None
        self._unavailable_after = float(
            options.get(CONF_UNAVAILABLE_AFTER, DEFAULT_UNAVAILABLE_AFTER)
        )
        self._pending: dict[object, Goal] = {}
        self._busy = 0
        self._last_wakeup = 0.0
        self.client = PranaClient(
            self.address,
            entry.title,
            # Asking HA every time is what lets the unit roam between the
            # local adapter and ESPHome Bluetooth proxies.
            ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                hass, self.address, connectable=True
            ),
            config=ClientConfig(
                operation_attempts=int(
                    options.get(CONF_COMMAND_ATTEMPTS, DEFAULT_COMMAND_ATTEMPTS)
                ),
                idle_disconnect=float(options.get(CONF_IDLE_DISCONNECT, DEFAULT_IDLE_DISCONNECT)),
            ),
        )
        self.client.add_state_listener(self._on_unit_state)
        self.client.add_status_listener(self._on_status)

    @property
    def state(self) -> PranaState | None:
        """The state to show: last report plus commands still in flight."""
        state = self.data
        if state is None:
            return None
        for goal in self._pending.values():
            state = goal.optimistic(state)
        return state

    async def _async_update_data(self) -> PranaState | None:
        if not self.client.enabled:
            raise UpdateFailed("Bluetooth connection is switched off")
        self._busy += 1
        try:
            # One attempt: the next poll is the retry. Commands, which the
            # user is waiting for, get the full retry budget instead.
            return await self.client.async_update(attempts=1)
        except PranaError as err:
            age = self.client.state_age
            if self.data is not None and age is not None and age < self._unavailable_after:
                # A missed poll on a weak link is normal; do not flap.
                _LOGGER.debug(
                    "%s: poll failed, keeping the state from %.0f s ago: %s",
                    self.config_entry.title,
                    age,
                    err,
                )
                return self.data
            raise UpdateFailed(str(err)) from err
        finally:
            self._busy -= 1

    async def async_execute(self, goal: Goal) -> None:
        """Run a command, showing its expected result until the unit confirms."""
        token = object()
        self._pending[token] = goal
        self._busy += 1
        self.async_update_listeners()
        confirmed: PranaState | None = None
        try:
            confirmed = await self.client.async_execute(goal)
        except PranaCommandError as err:
            # The link worked and the unit answered: what it reported is true.
            confirmed = self.client.state
            raise _translated("command_rejected", err) from err
        except PranaDisabledError as err:
            raise _translated("disabled", err) from err
        except PranaDeviceNotFoundError as err:
            raise _translated("not_found", err) from err
        except PranaTimeoutError as err:
            raise _translated("timeout", err) from err
        except PranaError as err:
            raise _translated("connection_failed", err) from err
        finally:
            self._busy -= 1
            del self._pending[token]
            if confirmed is not None:
                self.async_set_updated_data(confirmed)
            else:
                # Failed or superseded: fall back to the last real state.
                self.async_update_listeners()

    async def async_send_frame(self, frame: bytes) -> None:
        """Write a raw frame, translating failures for the UI."""
        try:
            await self.client.async_send_frame(frame)
        except PranaDisabledError as err:
            raise _translated("disabled", err) from err
        except PranaError as err:
            raise _translated("connection_failed", err) from err

    async def async_set_connection_enabled(self, enabled: bool) -> None:
        """Hand the unit over to the phone app, or take it back."""
        await self.client.async_set_enabled(enabled)
        if enabled:
            await self.async_request_refresh()
        else:
            self.async_set_update_error(UpdateFailed("Bluetooth connection is switched off"))

    @callback
    def async_handle_advertisement(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        _change: bluetooth.BluetoothChange,
    ) -> None:
        """Track signal strength; wake up if the unit reappears."""
        self.rssi = service_info.rssi
        if self.last_update_success or not self.client.enabled:
            return
        # The unit is back in the air: do not wait for the next poll. Rate
        # limited, because "advertising but too weak to connect" would
        # otherwise keep the adapter busy with back-to-back attempts.
        now = time.monotonic()
        if now - self._last_wakeup >= _WAKEUP_INTERVAL:
            self._last_wakeup = now
            self.hass.async_create_task(self.async_request_refresh())

    @callback
    def _on_unit_state(self, state: PranaState) -> None:
        # Polls and commands deliver their own result; this is for packets
        # the unit sends without being asked.
        if not self._busy:
            self.async_set_updated_data(state)

    @callback
    def _on_status(self, _status: ConnectionStatus) -> None:
        self.async_update_listeners()


def _translated(key: str, err: Exception) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"error": str(err)},
    )
