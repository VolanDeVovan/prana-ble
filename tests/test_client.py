"""Connection, retry and reconciliation logic against a fake unit."""

from __future__ import annotations

import asyncio

import pytest

from prana_core import goals as g
from prana_core.client import ClientConfig, ConnectionStatus, PranaClient
from prana_core.errors import (
    PranaCommandError,
    PranaConnectionError,
    PranaDeviceNotFoundError,
    PranaDisabledError,
    PranaTimeoutError,
)
from prana_core.protocol import STATE_REQUEST, DisplayMode, Flow

from .fakes import FakeLink, FakeUnit

FAST = ClientConfig(response_timeout=0.05, backoff_initial=1.0, backoff_max=4.0)


def make(
    unit: FakeUnit | None = None, config: ClientConfig = FAST, **link_args: object
) -> tuple[PranaClient, FakeLink]:
    link = FakeLink(unit or FakeUnit(), **link_args)
    client = PranaClient(
        "00:A0:50:00:00:01",
        "Prana TEST",
        ble_device_callback=link.ble_device,
        connector=link.connector,
        config=config,
        sleep=link.sleep,
    )
    return client, link


def backoffs(link: FakeLink) -> list[float]:
    """Sleeps that were retry backoffs (the rest are inter-command pauses)."""
    return [delay for delay in link.sleeps if delay >= 0.7]


async def test_update_reads_state_and_keeps_link() -> None:
    client, link = make(FakeUnit(speed=4))
    seen = []
    client.add_state_listener(seen.append)

    state = await client.async_update()

    assert state.speed == 4
    assert client.state is state
    assert seen == [state]
    assert client.status is ConnectionStatus.CONNECTED
    assert link.all_writes == [STATE_REQUEST]

    await client.async_update()
    assert link.connect_calls == 1, "the link is reused, not re-established"


async def test_connect_retries_with_backoff() -> None:
    client, link = make(fail_connects=2)
    statuses = []
    client.add_status_listener(statuses.append)

    await client.async_update()

    assert link.connect_calls == 3
    waits = backoffs(link)
    assert len(waits) == 2
    assert 0.75 <= waits[0] <= 1.25
    assert 1.5 <= waits[1] <= 2.5
    assert ConnectionStatus.CONNECT_FAILED in statuses
    assert statuses[-1] is ConnectionStatus.CONNECTED
    assert client.stats.connect_failures == 2
    assert client.stats.retries == 2


async def test_connect_gives_up_after_configured_attempts() -> None:
    client, link = make(fail_connects=99)

    with pytest.raises(PranaConnectionError):
        await client.async_update()

    assert link.connect_calls == FAST.operation_attempts
    assert client.status is ConnectionStatus.CONNECT_FAILED
    assert client.state is None


async def test_backoff_is_capped() -> None:
    config = ClientConfig(
        response_timeout=0.05, operation_attempts=6, backoff_initial=1.0, backoff_max=4.0
    )
    client, link = make(config=config, fail_connects=99)
    with pytest.raises(PranaConnectionError):
        await client.async_update()
    assert max(backoffs(link)) <= 4.0 * 1.25


async def test_not_advertising_is_reported_as_such() -> None:
    client, link = make(advertising=False)

    with pytest.raises(PranaDeviceNotFoundError, match="phone app"):
        await client.async_update()

    assert link.connect_calls == 0
    assert client.status is ConnectionStatus.NOT_FOUND


async def test_remembers_device_when_advertisement_expires() -> None:
    """While we hold the link the unit stops advertising; reconnect anyway."""
    client, link = make()
    await client.async_update()
    link.advertising = False
    link.clients[-1].drop()
    await asyncio.sleep(0)

    await client.async_update()

    assert link.connect_calls == 2


async def test_subscribe_failure_is_retried_and_link_closed() -> None:
    client, link = make(fail_subscribe=1)

    await client.async_update()

    assert link.connect_calls == 2
    assert link.clients[0].is_connected is False
    assert client.is_connected


async def test_lost_reply_is_asked_for_again_on_same_link() -> None:
    client, link = make(swallow_replies=1)

    await client.async_update()

    assert link.connect_calls == 1
    assert link.all_writes == [STATE_REQUEST, STATE_REQUEST]
    assert client.stats.timeouts == 1


async def test_persistent_silence_reconnects_then_fails() -> None:
    client, link = make(swallow_replies=99)

    with pytest.raises(PranaTimeoutError):
        await client.async_update()

    assert link.connect_calls == FAST.operation_attempts
    assert not client.is_connected


async def test_drop_between_operations_reconnects_and_resubscribes() -> None:
    client, link = make()
    await client.async_update()
    link.clients[0].drop()
    await asyncio.sleep(0)
    assert client.status is ConnectionStatus.DISCONNECTED
    assert client.stats.disconnects == 1

    await client.async_update()

    assert link.connect_calls == 2
    assert link.clients[1].notify is not None, "notifications re-enabled on the new link"
    assert client.status is ConnectionStatus.CONNECTED


async def test_stale_disconnect_callback_is_ignored() -> None:
    client, link = make()
    await client.async_update()
    old = link.clients[0]
    old.drop()
    await asyncio.sleep(0)
    await client.async_update()

    client._handle_disconnect(old)

    assert client.is_connected
    assert client.status is ConnectionStatus.CONNECTED


async def test_goal_direct() -> None:
    unit = FakeUnit(speed=3)
    client, link = make(unit)

    state = await client.async_execute(g.set_speed(8))

    assert state is not None and state.speed == 8
    assert link.commands == [0x3A]
    # read, command, confirming read
    assert [w for w in link.all_writes if w == STATE_REQUEST] == [STATE_REQUEST] * 2
    assert client.stats.direct_commands == {"speed": True}


async def test_goal_already_satisfied_sends_nothing() -> None:
    client, link = make(FakeUnit(speed=5))
    await client.async_execute(g.set_speed(5))
    assert link.commands == []


async def test_goal_falls_back_to_stepping_on_old_firmware() -> None:
    unit = FakeUnit(speed=3, direct=False)
    client, link = make(unit)

    state = await client.async_execute(g.set_speed(6))

    assert state is not None and state.speed == 6
    # Two direct rounds were ignored by the unit, then three presses of "up".
    assert link.commands == [0x38, 0x38, 0x0C, 0x0C, 0x0C]
    assert client.stats.direct_commands == {"speed": False}

    link.all_writes.clear()
    await client.async_execute(g.set_speed(4))
    assert link.commands == [0x0B, 0x0B], "direct is not tried again"


async def test_goal_replanned_after_link_loss_mid_sequence() -> None:
    """Relative commands must be recomputed from a fresh read, not replayed."""
    unit = FakeUnit(speed=2, direct=False)
    client, link = make(unit)
    client.stats.direct_commands["speed"] = False
    # Writes: 1 state read, 2..6 five presses of "up". Kill the link at the
    # fourth write, i.e. after two presses went through.
    link.drop_on_write = {4}

    state = await client.async_execute(g.set_speed(7))

    assert state is not None and state.speed == 7
    assert unit.speed == 7
    assert link.connect_calls == 2
    assert link.commands.count(0x0C) == 6, "2 delivered + 1 lost + 3 after re-reading"
    assert len(backoffs(link)) == 1


async def test_goal_that_never_takes_raises_and_reports_real_state() -> None:
    class StuckHeater(FakeUnit):
        def handle(self, command: int) -> None:
            if command != 0x05:
                super().handle(command)
            else:
                self.log.append(command)

    client, link = make(StuckHeater())

    with pytest.raises(PranaCommandError, match="heating on"):
        await client.async_execute(g.set_heating(True))

    assert link.commands == [0x05] * 3
    assert client.state is not None and client.state.heating is False
    assert link.connect_calls == 1, "a refused command is not a link problem"


async def test_non_strict_goal_is_sent_exactly_once() -> None:
    class NoNightFlag(FakeUnit):
        def handle(self, command: int) -> None:
            self.log.append(command)

    client, link = make(NoNightFlag())

    state = await client.async_execute(g.set_preset(g.Preset.NIGHT))

    assert state is not None
    assert link.commands == [0x06]
    assert client.stats.unconfirmed == 1


async def test_multi_step_goal() -> None:
    unit = FakeUnit(power=False, locked=True, supply_speed=1)
    client, link = make(unit)

    await client.async_execute(g.set_flow_speed(Flow.SUPPLY, 5))

    assert link.commands == [0x0A, 0x09, 0x23]
    assert (unit.power, unit.locked, unit.supply_speed) == (True, False, 5)


async def test_display_and_brightness_fall_back_independently() -> None:
    unit = FakeUnit(direct=False, display=0, brightness=6)
    client, link = make(unit)

    await client.async_execute(g.set_display(DisplayMode.CO2))
    await client.async_execute(g.set_brightness(2))

    assert unit.display == 3
    assert unit.brightness == 2
    assert client.stats.direct_commands == {"display": False, "brightness": False}


async def test_newer_goal_supersedes_queued_one() -> None:
    unit = FakeUnit(speed=1)
    client, link = make(unit)

    results = await asyncio.gather(
        client.async_execute(g.set_speed(3)),
        client.async_execute(g.set_speed(5)),
        client.async_execute(g.set_speed(9)),
        client.async_execute(g.set_heating(True)),
    )

    assert unit.speed == 9
    assert unit.heating is True
    assert results[1] is None, "the middle value was never sent"
    assert 0x37 not in link.commands


async def test_operations_do_not_interleave() -> None:
    unit = FakeUnit(direct=False, speed=1, brightness=1)
    client, link = make(unit)
    client.stats.direct_commands.update(speed=False, brightness=False)

    await asyncio.gather(
        client.async_execute(g.set_speed(4)),
        client.async_execute(g.set_brightness(4)),
        client.async_update(),
    )

    assert link.commands == [0x0C] * 3 + [0x02] * 3
    assert link.connect_calls == 1


async def test_disabled_client_refuses_and_disconnects() -> None:
    client, link = make()
    await client.async_update()

    await client.async_set_enabled(False)

    assert client.status is ConnectionStatus.DISABLED
    assert link.clients[0].is_connected is False
    with pytest.raises(PranaDisabledError):
        await client.async_update()
    with pytest.raises(PranaDisabledError):
        await client.async_execute(g.set_power(False))
    assert link.connect_calls == 1

    await client.async_set_enabled(True)
    assert client.status is ConnectionStatus.DISCONNECTED
    await client.async_update()
    assert link.connect_calls == 2


async def test_idle_disconnect_releases_link() -> None:
    config = ClientConfig(response_timeout=0.05, idle_disconnect=0.02)
    client, link = make(config=config)

    await client.async_update()
    assert client.is_connected
    await asyncio.sleep(0.08)

    assert not client.is_connected
    assert link.clients[0].is_connected is False
    assert client.status is ConnectionStatus.DISCONNECTED

    await client.async_update()
    assert link.connect_calls == 2
    await client.async_stop()


async def test_activity_postpones_idle_disconnect() -> None:
    config = ClientConfig(response_timeout=0.05, idle_disconnect=0.06)
    client, link = make(config=config)

    for _ in range(4):
        await client.async_update()
        await asyncio.sleep(0.03)

    assert link.connect_calls == 1
    await client.async_stop()


async def test_persistent_mode_never_disconnects_by_itself() -> None:
    client, link = make()
    await client.async_update()
    await asyncio.sleep(0.05)
    assert client.is_connected


async def test_unsolicited_state_is_accepted() -> None:
    unit = FakeUnit(speed=2)
    client, link = make(unit)
    await client.async_update()
    unit.speed = 9
    packet = unit.packet()

    for start in range(0, len(packet), 20):
        link.clients[0].notify(None, bytearray(packet[start : start + 20]))

    assert client.state is not None and client.state.speed == 9


async def test_raw_frame_and_stop() -> None:
    client, link = make()
    await client.async_send_frame(b"\xbe\xef\x0c\x01")
    assert link.all_writes == [b"\xbe\xef\x0c\x01"]

    await client.async_stop()
    assert not client.is_connected
    assert client.status is ConnectionStatus.DISCONNECTED
