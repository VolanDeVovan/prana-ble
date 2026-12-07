"""A fake Prana unit and a fake BLE client for it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from bleak.exc import BleakError

from prana_core.protocol import CHARACTERISTIC_UUID, MAGIC, OP_COMMAND, OP_QUERY

# A real state packet, quoted in voed/esphome_prana_ble
# (esphome/components/prana_ble/prana_ble_hub.cpp:536, commit 05d90e1).
SAMPLE_STATE = bytes.fromhex(
    "beef0501671196bd5ac001c020c000c000c0000001c00040014032c001c014c0"
    "01c014000080000000c0000001000000809000807d0080c200000000bd82a983"
    "26009b0000000000000000000082fa0000000000000000000000000000ffc000"
    "0000000a13003be9fe67063f0800000000000000000000000000000000000000"
    "000000000000000000"
)


def build_state(**fields: Any) -> bytes:
    """Return a state packet with the given fields, all sensors absent."""
    unit = FakeUnit(**fields)
    return unit.packet()


@dataclass
class FakeUnit:
    """Behaves like a Prana as far as the documented protocol goes."""

    power: bool = True
    brightness: int = 6
    heating: bool = False
    night: bool = False
    boost: bool = False
    auto: int = 0
    locked: bool = True
    speed: int = 3
    supply_on: bool = True
    supply_speed: int = 3
    exhaust_on: bool = True
    exhaust_speed: int = 3
    winter: int = 0
    display: int = 0
    # Firmware capabilities.
    direct: bool = True
    log: list[int] = field(default_factory=list)

    def packet(self) -> bytes:
        data = bytearray(137)
        data[0:4] = bytes((MAGIC[0], MAGIC[1], OP_QUERY, 0x01))
        data[8] = 0x5A
        data[10] = self.power
        data[12] = 1 << (self.brightness - 1) if self.brightness else 0
        data[14] = self.heating
        data[16] = self.night
        data[18] = self.boost
        data[20] = self.auto
        data[22] = self.locked
        data[26] = self.speed * 10
        data[28] = self.supply_on
        data[30] = self.supply_speed * 10
        data[32] = self.exhaust_on
        data[34] = self.exhaust_speed * 10
        data[42] = self.winter
        data[99] = self.display
        return bytes(data)

    def handle(self, command: int) -> None:
        self.log.append(command)
        clamp = lambda value: max(1, min(10, value))  # noqa: E731
        if command == 0x01:
            self.power = not self.power
        elif command == 0x0A:
            self.power = True
        elif command == 0x02:
            self.brightness = self.brightness % 6 + 1
        elif command == 0x05:
            self.heating = not self.heating
        elif command == 0x06:
            self.night, self.boost = not self.night, False
        elif command == 0x07:
            self.boost, self.night = not self.boost, False
        elif command == 0x09:
            self.locked = not self.locked
        elif command == 0x0B:
            self.speed = clamp(self.speed - 1)
            self.night = self.boost = False
        elif command == 0x0C:
            self.speed = clamp(self.speed + 1)
            self.night = self.boost = False
        elif command == 0x0D:
            self.supply_on = not self.supply_on
        elif command == 0x0E:
            self.supply_speed = clamp(self.supply_speed + 1)
        elif command == 0x0F:
            self.supply_speed = clamp(self.supply_speed - 1)
        elif command == 0x10:
            self.exhaust_on = not self.exhaust_on
        elif command == 0x11:
            self.exhaust_speed = clamp(self.exhaust_speed + 1)
        elif command == 0x12:
            self.exhaust_speed = clamp(self.exhaust_speed - 1)
        elif command == 0x16:
            self.winter = 0 if self.winter else 1
        elif command == 0x18:
            self.auto = (self.auto + 1) % 3
        elif command == 0x19:
            self.display = (self.display - 1) % 11
            if self.display == 8:
                self.display = 7
        elif command == 0x1A:
            self.display = (self.display + 1) % 11
            if self.display == 8:
                self.display = 9
        elif not self.direct:
            return
        elif 0x1F <= command <= 0x28:
            self.supply_speed = command - 0x1F + 1
        elif 0x29 <= command <= 0x32:
            self.exhaust_speed = command - 0x29 + 1
        elif 0x33 <= command <= 0x3C:
            self.speed = command - 0x33 + 1
            self.auto = 0
            self.night = self.boost = False
        elif command in (0x43, 0x44):
            self.auto = command - 0x42
        elif command in (0x5A, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x61, 0x63, 0x64):
            self.display = command - 0x5A
        elif 0x6F <= command <= 0x74:
            self.brightness = command - 0x6E


class FakeBleClient:
    """Stands in for ``BleakClient``, delivering state in 20-byte notifications."""

    def __init__(self, unit: FakeUnit, link: FakeLink) -> None:
        self.unit = unit
        self.link = link
        self.is_connected = True
        self.notify: Callable[[Any, bytearray], Any] | None = None
        self.disconnected_callback: Callable[[Any], None] | None = None
        self.writes: list[bytes] = []

    async def start_notify(self, char: str, callback: Callable[[Any, bytearray], Any]) -> None:
        assert char == CHARACTERISTIC_UUID
        if self.link.fail_subscribe:
            self.link.fail_subscribe -= 1
            raise BleakError("subscribe failed")
        self.notify = callback

    async def write_gatt_char(self, char: str, data: bytes, response: bool = False) -> None:
        assert char == CHARACTERISTIC_UUID
        assert response is True
        if not self.is_connected:
            raise BleakError("not connected")
        if self.link.drop_on_write and len(self.link.all_writes) + 1 in self.link.drop_on_write:
            self.link.all_writes.append(bytes(data))
            self.drop()
            raise BleakError("link lost during write")
        self.writes.append(bytes(data))
        self.link.all_writes.append(bytes(data))
        if data[:3] == bytes((*MAGIC, OP_COMMAND)):
            self.unit.handle(data[3])
        elif data[:3] == bytes((*MAGIC, OP_QUERY)):
            if self.link.swallow_replies:
                self.link.swallow_replies -= 1
                return
            packet = self.unit.packet()
            assert self.notify is not None
            for start in range(0, len(packet), 20):
                self.notify(None, bytearray(packet[start : start + 20]))

    async def disconnect(self) -> None:
        self.is_connected = False

    def drop(self) -> None:
        """Simulate the radio link dying."""
        self.is_connected = False
        if self.disconnected_callback is not None:
            self.disconnected_callback(self)


@dataclass
class FakeLink:
    """The radio environment: scripted failures and a record of what happened."""

    unit: FakeUnit
    advertising: bool = True
    fail_connects: int = 0
    fail_subscribe: int = 0
    swallow_replies: int = 0
    # 1-based indexes (over all writes ever made) at which the link dies.
    drop_on_write: set[int] = field(default_factory=set)
    connect_calls: int = 0
    clients: list[FakeBleClient] = field(default_factory=list)
    all_writes: list[bytes] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)

    def ble_device(self) -> object | None:
        return "fake-device" if self.advertising else None

    async def connector(
        self,
        device: Any,
        name: str,
        disconnected_callback: Callable[[Any], None],
        ble_device_callback: Callable[[], Any],
        max_attempts: int,
    ) -> FakeBleClient:
        self.connect_calls += 1
        if self.fail_connects:
            self.fail_connects -= 1
            raise BleakError("connection failed")
        client = FakeBleClient(self.unit, self)
        client.disconnected_callback = disconnected_callback
        self.clients.append(client)
        return client

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        await asyncio.sleep(0)

    @property
    def commands(self) -> list[int]:
        """Command bytes written so far, in order."""
        return [w[3] for w in self.all_writes if w[2] == OP_COMMAND]
