"""Prana BLE wire protocol: frame building, state parsing, reassembly.

Pure Python, no I/O and no Home Assistant imports. Every constant here is
documented with its sources in PROTOCOL.md at the repository root.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum, StrEnum

SERVICE_UUID = "0000baba-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC_UUID = "0000cccc-0000-1000-8000-00805f9b34fb"

MAGIC = b"\xbe\xef"
OP_COMMAND = 0x04
OP_QUERY = 0x05
OP_CLOCK = 0x0C

STATE_REQUEST = bytes((0xBE, 0xEF, OP_QUERY, 0x01, 0x00, 0x00, 0x00, 0x00, 0x5A))

# The highest offset we read is 99 (display mode), so anything shorter is
# not a complete state packet.
STATE_MIN_LENGTH = 100

MAX_SPEED = 10
MIN_BRIGHTNESS = 1
MAX_BRIGHTNESS = 6


class Command(IntEnum):
    """Single-byte commands, sent as ``BE EF 04 <command>``."""

    # Prana Online sends 0x01 for both "on" and "off", but on our units it
    # only switches off (checked on hardware).
    POWER_OFF = 0x01
    BRIGHTNESS_CYCLE = 0x02
    HEATING_TOGGLE = 0x05
    NIGHT = 0x06
    BOOST = 0x07
    FLOW_LOCK_TOGGLE = 0x09
    # Prana Online uses 0x0A for "both flows, speed 0"; on our units it
    # switches a unit that is off back on (checked on hardware).
    POWER_ON = 0x0A
    SPEED_DOWN = 0x0B
    SPEED_UP = 0x0C
    SUPPLY_TOGGLE = 0x0D
    SUPPLY_SPEED_UP = 0x0E
    SUPPLY_SPEED_DOWN = 0x0F
    EXHAUST_TOGGLE = 0x10
    EXHAUST_SPEED_UP = 0x11
    EXHAUST_SPEED_DOWN = 0x12
    WINTER_TOGGLE = 0x16
    AUTO_CYCLE = 0x18
    DISPLAY_LEFT = 0x19
    DISPLAY_RIGHT = 0x1A
    # Direct ("absolute") commands, newer firmware only.
    AUTO = 0x43
    AUTO_PLUS = 0x44


# First code of each direct-speed block; speed N (1..10) is ``base + N - 1``.
_DIRECT_SUPPLY_SPEED_BASE = 0x1F
_DIRECT_EXHAUST_SPEED_BASE = 0x29
_DIRECT_BOTH_SPEED_BASE = 0x33
# Direct brightness: level N is ``base + N``.
_DIRECT_BRIGHTNESS_BASE = 0x6E


class Flow(StrEnum):
    """Which air flow a speed command addresses."""

    BOTH = "both"
    SUPPLY = "supply"
    EXHAUST = "exhaust"


class AutoMode(IntEnum):
    """Value of the automatic-mode byte (offset 20)."""

    MANUAL = 0
    AUTO = 1
    AUTO_PLUS = 2


class DisplayMode(IntEnum):
    """What the unit's own screen shows (offset 99)."""

    FAN = 0
    TEMPERATURE_INDOOR = 1
    TEMPERATURE_OUTDOOR = 2
    CO2 = 3
    VOC = 4
    HUMIDITY = 5
    EFFICIENCY = 6
    PRESSURE = 7
    # 8 is skipped by the unit when cycling.
    DATE = 9
    TIME = 10


DISPLAY_POSITIONS = 11
_DISPLAY_UNUSED = 8

_DIRECT_DISPLAY: dict[DisplayMode, int] = {
    DisplayMode.TEMPERATURE_INDOOR: 0x5B,
    DisplayMode.TEMPERATURE_OUTDOOR: 0x5C,
    DisplayMode.CO2: 0x5D,
    DisplayMode.VOC: 0x5E,
    DisplayMode.HUMIDITY: 0x5F,
    # Efficiency has no direct code in Prana Online (no 0x60): stepping only.
    DisplayMode.PRESSURE: 0x61,
    DisplayMode.FAN: 0x5A,
    DisplayMode.DATE: 0x63,
    DisplayMode.TIME: 0x64,
}


class ProtocolError(ValueError):
    """A packet could not be parsed."""


def command_frame(command: int) -> bytes:
    """Build the 4-byte frame for a single-byte command."""
    if not 0 <= command <= 0xFF:
        raise ValueError(f"command out of range: {command}")
    return bytes((MAGIC[0], MAGIC[1], OP_COMMAND, command))


def clock_frame(now: datetime) -> bytes:
    """Build the frame that sets the unit's clock (layout from Prana Online)."""
    return bytes(
        (
            MAGIC[0],
            MAGIC[1],
            OP_CLOCK,
            now.second,
            now.minute,
            now.hour,
            now.isoweekday(),
            now.day,
            now.month,
            now.year - 2000,
        )
    )


def direct_speed_command(flow: Flow, level: int) -> int:
    """Return the command byte that sets ``flow`` to ``level`` (1..10) directly."""
    if not 1 <= level <= MAX_SPEED:
        raise ValueError(f"speed out of range: {level}")
    base = {
        Flow.SUPPLY: _DIRECT_SUPPLY_SPEED_BASE,
        Flow.EXHAUST: _DIRECT_EXHAUST_SPEED_BASE,
        Flow.BOTH: _DIRECT_BOTH_SPEED_BASE,
    }[flow]
    return base + level - 1


def step_speed_commands(flow: Flow, current: int, target: int) -> list[int]:
    """Return the up/down presses that move ``flow`` from ``current`` to ``target``."""
    up, down = {
        Flow.SUPPLY: (Command.SUPPLY_SPEED_UP, Command.SUPPLY_SPEED_DOWN),
        Flow.EXHAUST: (Command.EXHAUST_SPEED_UP, Command.EXHAUST_SPEED_DOWN),
        Flow.BOTH: (Command.SPEED_UP, Command.SPEED_DOWN),
    }[flow]
    diff = target - current
    return [int(up if diff > 0 else down)] * abs(diff)


def direct_brightness_command(level: int) -> int:
    """Return the command byte that sets brightness ``level`` (1..6) directly."""
    if not MIN_BRIGHTNESS <= level <= MAX_BRIGHTNESS:
        raise ValueError(f"brightness out of range: {level}")
    return _DIRECT_BRIGHTNESS_BASE + level


def step_brightness_commands(current: int, target: int) -> list[int]:
    """Return the presses of the brightness button (it cycles 1..6 upwards)."""
    if not MIN_BRIGHTNESS <= current <= MAX_BRIGHTNESS:
        return []
    return [int(Command.BRIGHTNESS_CYCLE)] * ((target - current) % MAX_BRIGHTNESS)


def direct_display_command(mode: DisplayMode) -> int | None:
    """Return the command byte that selects ``mode`` directly, if there is one."""
    return _DIRECT_DISPLAY.get(mode)


def step_display_commands(current: DisplayMode, target: DisplayMode) -> list[int]:
    """Return the shortest run of left/right presses from ``current`` to ``target``.

    The carousel has 11 positions, of which position 8 is skipped by the unit.
    """

    def presses(step: int) -> int:
        count, position = 0, int(current)
        while position != int(target):
            position = (position + step) % DISPLAY_POSITIONS
            if position == _DISPLAY_UNUSED:
                position = (position + step) % DISPLAY_POSITIONS
            count += 1
        return count

    right, left = presses(1), presses(-1)
    if right <= left:
        return [int(Command.DISPLAY_RIGHT)] * right
    return [int(Command.DISPLAY_LEFT)] * left


def auto_cycle_commands(current: AutoMode, target: AutoMode) -> list[int]:
    """Return the presses of the auto button (manual -> auto -> auto+ -> manual)."""
    return [int(Command.AUTO_CYCLE)] * ((int(target) - int(current)) % 3)


# --- state packet ---------------------------------------------------------

_OFF_POWER = 10
_OFF_BRIGHTNESS = 12
_OFF_HEATING = 14
_OFF_NIGHT = 16
_OFF_BOOST = 18
_OFF_AUTO = 20
_OFF_FLOWS_LOCKED = 22
_OFF_SPEED = 26
_OFF_SUPPLY_ON = 28
_OFF_SUPPLY_SPEED = 30
_OFF_EXHAUST_ON = 32
_OFF_EXHAUST_SPEED = 34
_OFF_WINTER = 42
_OFF_TEMP_SUPPLY = 48
_OFF_TEMP_OUTDOOR = 51
_OFF_TEMP_INDOOR = 54
_OFF_TEMP_EXHAUST = 57
_OFF_HUMIDITY = 60
_OFF_CO2 = 61
_OFF_VOC = 63
_OFF_PRESSURE = 77
_OFF_DISPLAY = 99

# Sensor words: bit 15 = sensor present. Temperatures: bit 14 = negative,
# value in bits 0..13. Other sensors: value in bits 0..14.
_PRESENT = 0x8000
_NEGATIVE = 0x4000
_TEMPERATURE_MASK = 0x3FFF
_VALUE_MASK = 0x7FFF


@dataclass(frozen=True, slots=True, kw_only=True)
class PranaState:
    """Decoded state packet. Sensor fields are ``None`` when not reported."""

    power: bool
    brightness: int
    heating: bool
    night: bool
    boost: bool
    auto_mode: AutoMode
    flows_locked: bool
    speed: int
    supply_on: bool
    supply_speed: int
    exhaust_on: bool
    exhaust_speed: int
    winter: bool
    defrosting: bool = False
    display: DisplayMode | None = None
    temperature_supply: float | None = None
    temperature_outdoor: float | None = None
    temperature_indoor: float | None = None
    temperature_exhaust: float | None = None
    humidity: int | None = None
    co2: int | None = None
    voc: int | None = None
    pressure: int | None = None
    raw: bytes = b""

    @property
    def effective_speed(self) -> int:
        """The speed a user would call "the" fan speed right now (0 when off)."""
        if not self.power:
            return 0
        if self.flows_locked and self.auto_mode is AutoMode.MANUAL:
            return self.speed
        speeds = [
            speed
            for enabled, speed in (
                (self.supply_on, self.supply_speed),
                (self.exhaust_on, self.exhaust_speed),
            )
            if enabled
        ]
        return max(speeds, default=0)


def _word(data: bytes, offset: int) -> int:
    return (data[offset] << 8) | data[offset + 1]


def _value(data: bytes, offset: int) -> int | None:
    """Read a sensor word; ``None`` unless the "present" bit is set."""
    word = _word(data, offset)
    return (word & _VALUE_MASK) if word & _PRESENT else None


def _temperature(data: bytes, offset: int) -> float | None:
    word = _word(data, offset)
    if not word & _PRESENT:
        return None
    value = (word & _TEMPERATURE_MASK) / 10.0
    return -value if word & _NEGATIVE else value


def _brightness(raw: int) -> int:
    # The byte is a one-hot bit: 1, 2, 4, 8, 16, 32 -> levels 1..6.
    return raw.bit_length() if raw else 0


def parse_state(data: bytes | bytearray) -> PranaState:
    """Decode a (reassembled) state packet."""
    data = bytes(data)
    if len(data) < STATE_MIN_LENGTH:
        raise ProtocolError(f"state packet too short: {len(data)} bytes")
    if data[:2] != MAGIC:
        raise ProtocolError(f"bad magic: {data[:2].hex()}")
    if data[2] != OP_QUERY:
        raise ProtocolError(f"not a state packet: opcode 0x{data[2]:02x}")

    auto_raw = data[_OFF_AUTO]
    try:
        auto_mode = AutoMode(auto_raw)
    except ValueError:
        auto_mode = AutoMode.AUTO if auto_raw else AutoMode.MANUAL

    try:
        display: DisplayMode | None = DisplayMode(data[_OFF_DISPLAY])
    except ValueError:
        display = None

    humidity_raw = data[_OFF_HUMIDITY]
    humidity = humidity_raw - 128 if 128 < humidity_raw <= 228 else None

    co2 = _value(data, _OFF_CO2)
    voc = _value(data, _OFF_VOC)
    pressure = _value(data, _OFF_PRESSURE)

    return PranaState(
        power=bool(data[_OFF_POWER]),
        brightness=_brightness(data[_OFF_BRIGHTNESS]),
        heating=bool(data[_OFF_HEATING]),
        night=bool(data[_OFF_NIGHT]),
        boost=bool(data[_OFF_BOOST]),
        auto_mode=auto_mode,
        flows_locked=bool(data[_OFF_FLOWS_LOCKED]),
        speed=data[_OFF_SPEED] // 10,
        supply_on=bool(data[_OFF_SUPPLY_ON]),
        supply_speed=data[_OFF_SUPPLY_SPEED] // 10,
        exhaust_on=bool(data[_OFF_EXHAUST_ON]),
        exhaust_speed=data[_OFF_EXHAUST_SPEED] // 10,
        # 1 = winter mode, >1 = winter mode and currently defrosting.
        winter=bool(data[_OFF_WINTER]),
        defrosting=data[_OFF_WINTER] > 1,
        display=display,
        temperature_supply=_temperature(data, _OFF_TEMP_SUPPLY),
        temperature_outdoor=_temperature(data, _OFF_TEMP_OUTDOOR),
        temperature_indoor=_temperature(data, _OFF_TEMP_INDOOR),
        temperature_exhaust=_temperature(data, _OFF_TEMP_EXHAUST),
        humidity=humidity,
        co2=co2 if co2 else None,
        voc=voc if voc else None,
        pressure=pressure if pressure else None,
        raw=data,
    )


class StateAssembler:
    """Reassemble a state packet from GATT notification chunks.

    With the default ATT MTU the unit delivers its state as several 20-byte
    notifications. A packet starts at a chunk beginning with the magic and is
    complete once it holds every offset we read; trailing chunks are ignored.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def reset(self) -> None:
        """Drop any partial packet."""
        self._buffer.clear()

    def feed(self, chunk: bytes | bytearray) -> bytes | None:
        """Add a chunk; return the packet once enough of it has arrived."""
        if not chunk:
            return None
        if bytes(chunk[:2]) == MAGIC:
            self._buffer = bytearray(chunk)
        elif self._buffer:
            self._buffer.extend(chunk)
        else:
            return None
        if len(self._buffer) < STATE_MIN_LENGTH:
            return None
        packet = bytes(self._buffer)
        self._buffer.clear()
        return packet
