"""Connection manager for one Prana unit.

Owns the BLE link and serialises everything that goes over it. Written for a
marginal radio link: every operation reconnects and retries with backoff, and
relative commands are re-planned from a fresh state read after any failure.

No Home Assistant imports: the BLE device lookup and the connect function are
injected, which is also how the tests substitute a fake unit.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
import logging
import random
import time
from typing import Any, Protocol

from bleak.exc import BleakError

from .errors import (
    PranaCommandError,
    PranaConnectionError,
    PranaDeviceNotFoundError,
    PranaDisabledError,
    PranaError,
    PranaTimeoutError,
)
from .goals import Goal, PlanContext
from .protocol import (
    CHARACTERISTIC_UUID,
    STATE_REQUEST,
    PranaState,
    ProtocolError,
    StateAssembler,
    command_frame,
    parse_state,
)

_LOGGER = logging.getLogger(__name__)

# What a flaky link can throw at us from bleak, BlueZ/D-Bus or a proxy.
_BLE_ERRORS = (BleakError, TimeoutError, EOFError, OSError)
_TRANSIENT_ERRORS = (PranaConnectionError, PranaTimeoutError, *_BLE_ERRORS)

_DISCONNECT_TIMEOUT = 10.0


class ConnectionStatus(StrEnum):
    """Where the link to the unit stands, for diagnostics."""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    NOT_FOUND = "not_found"
    CONNECT_FAILED = "connect_failed"
    DISABLED = "disabled"


class BleClient(Protocol):
    """The slice of ``bleak.BleakClient`` this module uses."""

    @property
    def is_connected(self) -> bool: ...

    async def start_notify(self, char: str, callback: Callable[[Any, bytearray], Any]) -> None: ...

    async def write_gatt_char(self, char: str, data: bytes, response: bool = ...) -> None: ...

    async def disconnect(self) -> Any: ...


Connector = Callable[
    [Any, str, Callable[[Any], None], Callable[[], Any], int], Awaitable[BleClient]
]


async def bleak_connector(
    device: Any,
    name: str,
    disconnected_callback: Callable[[Any], None],
    ble_device_callback: Callable[[], Any],
    max_attempts: int,
) -> BleClient:
    """Connect through bleak-retry-connector (and so through HA's Bluetooth stack)."""
    from bleak_retry_connector import (
        BleakClientWithServiceCache,
        establish_connection,
    )

    return await establish_connection(
        BleakClientWithServiceCache,
        device,
        name,
        disconnected_callback,
        max_attempts=max_attempts,
        ble_device_callback=ble_device_callback,
        use_services_cache=True,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class ClientConfig:
    """Tunables. Times are in seconds."""

    # Attempts bleak-retry-connector makes inside one of our attempts.
    connect_attempts: int = 3
    # Times a whole operation (connect + work) is tried before giving up.
    operation_attempts: int = 3
    backoff_initial: float = 1.0
    backoff_max: float = 15.0
    response_timeout: float = 5.0
    # Pause between consecutive command writes.
    command_gap: float = 0.15
    # Pause between the last command and the confirming state read.
    settle_delay: float = 0.5
    # Drop the link after this long without traffic; 0 keeps it open.
    idle_disconnect: float = 0.0


@dataclass(slots=True)
class ClientStats:
    """Counters exposed through diagnostics."""

    connects: int = 0
    connect_failures: int = 0
    disconnects: int = 0
    timeouts: int = 0
    retries: int = 0
    unconfirmed: int = 0
    last_error: str | None = None
    direct_commands: dict[str, bool] = field(default_factory=dict)


class PranaClient:
    """Talk to one Prana unit."""

    def __init__(
        self,
        address: str,
        name: str,
        *,
        ble_device_callback: Callable[[], Any | None],
        connector: Connector = bleak_connector,
        config: ClientConfig | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.address = address
        self.name = name
        self.config = config or ClientConfig()
        self.stats = ClientStats()
        self._ble_device_callback = ble_device_callback
        self._connector = connector
        self._sleep = sleep

        self._client: BleClient | None = None
        self._last_device: Any | None = None
        self._lock = asyncio.Lock()
        self._assembler = StateAssembler()
        self._pending: asyncio.Future[bytes] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._idle_handle: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._latest: dict[str, object] = {}

        self._enabled = True
        self._state: PranaState | None = None
        self._state_time: float | None = None
        self._status = ConnectionStatus.DISCONNECTED
        self._state_listeners: list[Callable[[PranaState], None]] = []
        self._status_listeners: list[Callable[[ConnectionStatus], None]] = []

    # --- public surface ---------------------------------------------------

    @property
    def state(self) -> PranaState | None:
        """The last state the unit reported."""
        return self._state

    @property
    def state_age(self) -> float | None:
        """Seconds since the last state was received."""
        if self._state_time is None:
            return None
        return time.monotonic() - self._state_time

    @property
    def status(self) -> ConnectionStatus:
        """Where the link stands."""
        return self._status

    @property
    def enabled(self) -> bool:
        """Whether we are allowed to connect."""
        return self._enabled

    @property
    def is_connected(self) -> bool:
        """Whether a BLE link is currently up."""
        return self._client is not None and self._client.is_connected

    def add_state_listener(self, listener: Callable[[PranaState], None]) -> Callable[[], None]:
        """Call ``listener`` with every state the unit reports."""
        self._state_listeners.append(listener)
        return lambda: self._state_listeners.remove(listener)

    def add_status_listener(
        self, listener: Callable[[ConnectionStatus], None]
    ) -> Callable[[], None]:
        """Call ``listener`` whenever the connection status changes."""
        self._status_listeners.append(listener)
        return lambda: self._status_listeners.remove(listener)

    async def async_update(self, *, attempts: int | None = None) -> PranaState:
        """Read the unit's state.

        ``attempts`` overrides how often the whole operation is tried; a
        periodic poll passes 1, because the next poll is its retry and a
        long retry loop here would only hold up user commands.
        """
        state = await self._run("state read", self._request_state, attempts=attempts)
        assert state is not None
        return state

    async def async_execute(self, goal: Goal) -> PranaState | None:
        """Drive the unit to ``goal`` and return the confirming state.

        If a newer goal with the same key arrives while this one waits for
        the link, this one is dropped (a dragged slider only needs its last
        value sent) and the current state is returned.
        """
        token = object()
        self._latest[goal.key] = token

        def superseded() -> bool:
            return self._latest.get(goal.key) is not token

        try:
            return await self._run(goal.description, lambda: self._pursue(goal), skip=superseded)
        finally:
            if self._latest.get(goal.key) is token:
                del self._latest[goal.key]

    async def async_send_frame(self, frame: bytes) -> None:
        """Write one raw frame (for commands that have no observable state)."""

        async def send() -> None:
            await self._write(frame)

        await self._run("raw frame", send)

    async def async_set_enabled(self, enabled: bool) -> None:
        """Allow or forbid connecting; forbidding also drops the link.

        The unit accepts a single BLE client, so this is how the user hands
        it over to the phone app.
        """
        self._enabled = enabled
        if enabled:
            if self._status is ConnectionStatus.DISABLED:
                self._set_status(ConnectionStatus.DISCONNECTED)
            return
        async with self._lock:
            self._cancel_idle_timer()
            await self._drop_connection()
            self._set_status(ConnectionStatus.DISABLED)

    async def async_stop(self) -> None:
        """Disconnect and stop all background activity."""
        self._cancel_idle_timer()
        for task in list(self._tasks):
            task.cancel()
        async with self._lock:
            await self._drop_connection()
            if self._status is not ConnectionStatus.DISABLED:
                self._set_status(ConnectionStatus.DISCONNECTED)

    # --- operation runner ---------------------------------------------------

    async def _run[T](
        self,
        what: str,
        operation: Callable[[], Awaitable[T]],
        *,
        skip: Callable[[], bool] | None = None,
        attempts: int | None = None,
    ) -> T | None:
        """Run ``operation`` on a live link, reconnecting and retrying as needed."""
        if not self._enabled:
            raise PranaDisabledError("Bluetooth connection is switched off")
        async with self._lock:
            if not self._enabled:
                raise PranaDisabledError("Bluetooth connection is switched off")
            if skip is not None and skip():
                _LOGGER.debug("%s: %s superseded by a newer request", self.name, what)
                return None
            self._cancel_idle_timer()
            attempts = max(1, attempts or self.config.operation_attempts)
            last_error: BaseException | None = None
            try:
                for attempt in range(1, attempts + 1):
                    try:
                        await self._ensure_connected()
                        return await operation()
                    except _TRANSIENT_ERRORS as err:
                        last_error = err
                        self.stats.last_error = f"{what}: {err!r}"
                        _LOGGER.debug(
                            "%s: %s failed (attempt %d/%d): %r",
                            self.name,
                            what,
                            attempt,
                            attempts,
                            err,
                        )
                        await self._drop_connection()
                        if attempt < attempts:
                            self.stats.retries += 1
                            await self._sleep(self._backoff(attempt))
            finally:
                self._arm_idle_timer()
        if isinstance(last_error, PranaError):
            raise last_error
        raise PranaConnectionError(f"{what} failed: {last_error!r}") from last_error

    def _backoff(self, attempt: int) -> float:
        delay = min(self.config.backoff_initial * 2 ** (attempt - 1), self.config.backoff_max)
        # Jitter keeps two units behind one adapter from retrying in step.
        return delay * (0.75 + random.random() * 0.5)

    async def _pursue(self, goal: Goal) -> PranaState:
        """Read -> plan -> write -> read -> check, until the goal holds."""
        state = await self._request_state()
        rounds = self._rounds_for(goal)
        tried_direct = False
        for index, direct in enumerate(rounds):
            commands = goal.plan(state, PlanContext(round=index, direct=direct))
            if not commands:
                break
            tried_direct = tried_direct or direct
            _LOGGER.debug(
                "%s: %s round %d (%s): %s",
                self.name,
                goal.description,
                index + 1,
                "direct" if direct else "stepping",
                " ".join(f"{command:02x}" for command in commands),
            )
            for command in commands:
                await self._write(command_frame(command))
                await self._sleep(self.config.command_gap)
            await self._sleep(self.config.settle_delay)
            state = await self._request_state()
            if goal.done(state):
                if goal.direct_family is not None and (direct or tried_direct):
                    self._learn_direct(goal.direct_family, direct)
                return state
            if not goal.strict:
                self.stats.unconfirmed += 1
                _LOGGER.warning(
                    "%s: sent '%s' but the unit's state does not show it; "
                    "not retrying because this command is not fully understood",
                    self.name,
                    goal.description,
                )
                return state
        if goal.done(state):
            return state
        self.stats.unconfirmed += 1
        raise PranaCommandError(f"the unit did not apply '{goal.description}'")

    def _rounds_for(self, goal: Goal) -> list[bool]:
        """Return, per round, whether to use direct commands."""
        if not goal.strict:
            return [False]
        if goal.direct_family is None:
            return [False, False, False]
        known = self.stats.direct_commands.get(goal.direct_family)
        if known is False:
            return [False, False, False]
        return [True, True, False, False]

    def _learn_direct(self, family: str, works: bool) -> None:
        if self.stats.direct_commands.get(family) is not works:
            _LOGGER.info(
                "%s: direct '%s' commands %s on this firmware",
                self.name,
                family,
                "work" if works else "do not work, using button presses",
            )
        self.stats.direct_commands[family] = works

    # --- link management ----------------------------------------------------

    async def _ensure_connected(self) -> None:
        if self._client is not None and self._client.is_connected:
            return
        self._client = None
        self._loop = asyncio.get_running_loop()
        device = self._ble_device_callback() or self._last_device
        if device is None:
            self._set_status(ConnectionStatus.NOT_FOUND)
            raise PranaDeviceNotFoundError(
                f"{self.address} is not advertising: it is out of range or "
                "another Bluetooth client (the phone app?) is connected to it"
            )
        self._last_device = device
        self._set_status(ConnectionStatus.CONNECTING)
        try:
            client = await self._connector(
                device,
                self.name,
                self._disconnected_from_any_thread,
                lambda: self._ble_device_callback() or device,
                self.config.connect_attempts,
            )
        except _BLE_ERRORS as err:
            self.stats.connect_failures += 1
            self._set_status(ConnectionStatus.CONNECT_FAILED)
            raise PranaConnectionError(f"could not connect to {self.address}: {err!r}") from err
        try:
            await self._start_session(client)
        except _BLE_ERRORS as err:
            self.stats.connect_failures += 1
            await self._close(client)
            self._set_status(ConnectionStatus.CONNECT_FAILED)
            raise PranaConnectionError(
                f"connected to {self.address} but could not subscribe: {err!r}"
            ) from err
        self._client = client
        self.stats.connects += 1
        self._set_status(ConnectionStatus.CONNECTED)
        _LOGGER.debug("%s: connected", self.name)

    async def _start_session(self, client: BleClient) -> None:
        """Everything a fresh link needs before commands can flow.

        Runs after every (re)connect. The protocol as documented by prior
        art has no application-level login; if one is ever found, it goes
        here so that it is repeated on each reconnect.
        """
        self._assembler.reset()
        async with asyncio.timeout(self.config.response_timeout):
            await client.start_notify(CHARACTERISTIC_UUID, self._handle_notification)

    def _disconnected_from_any_thread(self, client: Any) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._handle_disconnect, client)

    def _handle_disconnect(self, client: Any) -> None:
        current = self._client
        if current is None:
            return
        # Some backends hand the callback a wrapper rather than the object we
        # hold, so identity alone cannot be trusted.
        if client is not current and current.is_connected:
            return
        self._client = None
        self.stats.disconnects += 1
        self._fail_pending(PranaConnectionError("the unit disconnected"))
        if self._status is ConnectionStatus.CONNECTED:
            self._set_status(ConnectionStatus.DISCONNECTED)
        _LOGGER.debug("%s: disconnected", self.name)

    async def _drop_connection(self) -> None:
        client, self._client = self._client, None
        self._fail_pending(PranaConnectionError("connection dropped"))
        if client is not None:
            await self._close(client)
        if self._status in (ConnectionStatus.CONNECTED, ConnectionStatus.CONNECTING):
            self._set_status(ConnectionStatus.DISCONNECTED)

    async def _close(self, client: BleClient) -> None:
        try:
            async with asyncio.timeout(_DISCONNECT_TIMEOUT):
                await client.disconnect()
        except _BLE_ERRORS as err:
            _LOGGER.debug("%s: error while disconnecting: %r", self.name, err)

    def _arm_idle_timer(self) -> None:
        idle = self.config.idle_disconnect
        if idle <= 0 or self._client is None or self._loop is None:
            return
        self._idle_handle = self._loop.call_later(idle, self._on_idle)

    def _cancel_idle_timer(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    def _on_idle(self) -> None:
        self._idle_handle = None
        if self._lock.locked() or self._loop is None:
            return
        task = self._loop.create_task(self._idle_disconnect())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _idle_disconnect(self) -> None:
        async with self._lock:
            if self._idle_handle is not None:
                return
            _LOGGER.debug("%s: idle, releasing the connection", self.name)
            await self._drop_connection()

    # --- I/O ----------------------------------------------------------------

    async def _write(self, frame: bytes) -> None:
        client = self._client
        if client is None:
            raise PranaConnectionError("not connected")
        async with asyncio.timeout(self.config.response_timeout):
            await client.write_gatt_char(CHARACTERISTIC_UUID, frame, response=True)

    async def _request_state(self) -> PranaState:
        """Ask for the state and wait for the notification that carries it."""
        assert self._loop is not None
        # One repeat on the same link: a lost notification is far cheaper to
        # recover from than a reconnect on a weak signal.
        for last in (False, True):
            future: asyncio.Future[bytes] = self._loop.create_future()
            self._pending = future
            self._assembler.reset()
            try:
                await self._write(STATE_REQUEST)
                async with asyncio.timeout(self.config.response_timeout):
                    packet = await future
                return self._accept(parse_state(packet))
            except (TimeoutError, ProtocolError) as err:
                self.stats.timeouts += 1
                if last:
                    raise PranaTimeoutError(f"no valid state from the unit: {err!r}") from err
            finally:
                self._pending = None
                if future.done() and not future.cancelled():
                    future.exception()  # mark as retrieved
        raise AssertionError("unreachable")

    def _handle_notification(self, _sender: Any, data: bytearray) -> None:
        packet = self._assembler.feed(data)
        if packet is None:
            return
        _LOGGER.debug("%s: state %s", self.name, packet.hex())
        pending = self._pending
        if pending is not None and not pending.done():
            pending.set_result(packet)
            return
        # Not asked for: take it anyway, it is newer than what we have.
        try:
            self._accept(parse_state(packet))
        except ProtocolError as err:
            _LOGGER.debug("%s: ignoring unsolicited packet: %s", self.name, err)

    def _fail_pending(self, error: Exception) -> None:
        pending = self._pending
        if pending is not None and not pending.done():
            pending.set_exception(error)

    def _accept(self, state: PranaState) -> PranaState:
        self._state = state
        self._state_time = time.monotonic()
        for listener in list(self._state_listeners):
            listener(state)
        return state

    def _set_status(self, status: ConnectionStatus) -> None:
        if status is self._status:
            return
        self._status = status
        for listener in list(self._status_listeners):
            listener(status)
