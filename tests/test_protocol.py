"""Packet encoding and decoding."""

from __future__ import annotations

from datetime import datetime

import pytest

from prana_core import protocol as p

from .fakes import SAMPLE_STATE, build_state


def test_command_frame() -> None:
    assert p.command_frame(p.Command.POWER_ON) == bytes.fromhex("beef040a")
    assert p.command_frame(p.Command.POWER_OFF) == bytes.fromhex("beef0401")
    with pytest.raises(ValueError):
        p.command_frame(0x100)


def test_state_request_frame() -> None:
    assert p.STATE_REQUEST == bytes.fromhex("beef0501000000005a")


def test_clock_frame() -> None:
    frame = p.clock_frame(datetime(2026, 12, 6, 4, 53, 7))
    # sec, min, hour, ISO weekday (2026-12-06 is a Sunday = 7), day, month, year-2000
    assert frame == bytes((0xBE, 0xEF, 0x0C, 7, 53, 4, 7, 6, 12, 26))


@pytest.mark.parametrize(
    ("flow", "level", "expected"),
    [
        (p.Flow.SUPPLY, 1, 0x1F),
        (p.Flow.SUPPLY, 10, 0x28),
        (p.Flow.EXHAUST, 1, 0x29),
        (p.Flow.EXHAUST, 10, 0x32),
        (p.Flow.BOTH, 1, 0x33),
        (p.Flow.BOTH, 10, 0x3C),
    ],
)
def test_direct_speed(flow: p.Flow, level: int, expected: int) -> None:
    assert p.direct_speed_command(flow, level) == expected


@pytest.mark.parametrize("level", [0, 11])
def test_direct_speed_range(level: int) -> None:
    with pytest.raises(ValueError):
        p.direct_speed_command(p.Flow.BOTH, level)


def test_step_speed() -> None:
    assert p.step_speed_commands(p.Flow.BOTH, 3, 5) == [0x0C, 0x0C]
    assert p.step_speed_commands(p.Flow.BOTH, 5, 4) == [0x0B]
    assert p.step_speed_commands(p.Flow.SUPPLY, 1, 2) == [0x0E]
    assert p.step_speed_commands(p.Flow.SUPPLY, 2, 1) == [0x0F]
    assert p.step_speed_commands(p.Flow.EXHAUST, 1, 3) == [0x11, 0x11]
    assert p.step_speed_commands(p.Flow.EXHAUST, 3, 2) == [0x12]
    assert p.step_speed_commands(p.Flow.BOTH, 4, 4) == []


def test_brightness_commands() -> None:
    assert p.direct_brightness_command(1) == 0x6F
    assert p.direct_brightness_command(6) == 0x74
    with pytest.raises(ValueError):
        p.direct_brightness_command(0)
    assert p.step_brightness_commands(2, 5) == [0x02] * 3
    # The button only cycles upwards, so going down wraps around.
    assert p.step_brightness_commands(5, 2) == [0x02] * 3
    assert p.step_brightness_commands(6, 1) == [0x02]
    assert p.step_brightness_commands(0, 3) == []


def test_display_commands() -> None:
    assert p.direct_display_command(p.DisplayMode.FAN) == 0x5A
    assert p.direct_display_command(p.DisplayMode.EFFICIENCY) is None
    assert p.direct_display_command(p.DisplayMode.TEMPERATURE_INDOOR) == 0x5B
    assert p.direct_display_command(p.DisplayMode.TIME) == 0x64
    d = p.DisplayMode
    assert p.step_display_commands(d.FAN, d.CO2) == [0x1A] * 3
    assert p.step_display_commands(d.FAN, d.TIME) == [0x19]
    # Position 8 is skipped: 7 -> 9 is a single press either way round.
    assert p.step_display_commands(d.PRESSURE, d.DATE) == [0x1A]
    assert p.step_display_commands(d.DATE, d.PRESSURE) == [0x19]
    assert p.step_display_commands(d.FAN, d.FAN) == []


def test_auto_cycle() -> None:
    a = p.AutoMode
    assert p.auto_cycle_commands(a.MANUAL, a.AUTO) == [0x18]
    assert p.auto_cycle_commands(a.MANUAL, a.AUTO_PLUS) == [0x18, 0x18]
    assert p.auto_cycle_commands(a.AUTO, a.MANUAL) == [0x18, 0x18]
    assert p.auto_cycle_commands(a.AUTO_PLUS, a.MANUAL) == [0x18]
    assert p.auto_cycle_commands(a.AUTO, a.AUTO) == []


def test_parse_real_packet() -> None:
    state = p.parse_state(SAMPLE_STATE)
    assert state.power is True
    assert state.brightness == 6
    assert state.heating is False
    assert state.night is False
    assert state.boost is False
    assert state.auto_mode is p.AutoMode.AUTO
    assert state.flows_locked is False
    assert state.speed == 5
    assert (state.supply_on, state.supply_speed) == (True, 2)
    assert (state.exhaust_on, state.exhaust_speed) == (True, 2)
    assert state.winter is False
    assert state.display is p.DisplayMode.TIME
    assert state.temperature_supply == 14.4
    assert state.temperature_outdoor == 12.5
    assert state.temperature_indoor == 19.4
    assert state.temperature_exhaust is None
    assert state.humidity == 61
    assert state.co2 == 681
    assert state.voc == 806
    assert state.pressure == 762
    assert state.effective_speed == 2
    assert state.raw == SAMPLE_STATE


def test_parse_unit_without_sensors() -> None:
    state = p.parse_state(build_state(speed=4, locked=True))
    assert state.speed == 4
    assert state.effective_speed == 4
    for name in (
        "temperature_supply",
        "temperature_outdoor",
        "temperature_indoor",
        "temperature_exhaust",
        "humidity",
        "co2",
        "voc",
        "pressure",
    ):
        assert getattr(state, name) is None, name


def test_effective_speed() -> None:
    assert p.parse_state(build_state(power=False)).effective_speed == 0
    unlocked = build_state(locked=False, supply_speed=2, exhaust_speed=7, exhaust_on=False)
    assert p.parse_state(unlocked).effective_speed == 2


@pytest.mark.parametrize(
    ("raw", "level"), [(0, 0), (1, 1), (2, 2), (4, 3), (8, 4), (16, 5), (32, 6)]
)
def test_brightness_decoding(raw: int, level: int) -> None:
    data = bytearray(build_state())
    data[12] = raw
    assert p.parse_state(data).brightness == level


def test_parse_rejects_garbage() -> None:
    with pytest.raises(p.ProtocolError, match="too short"):
        p.parse_state(SAMPLE_STATE[:99])
    with pytest.raises(p.ProtocolError, match="magic"):
        p.parse_state(b"\x00" * 120)
    with pytest.raises(p.ProtocolError, match="opcode"):
        p.parse_state(bytes.fromhex("beef0401") + b"\x00" * 120)


def test_unknown_enum_values_do_not_crash() -> None:
    data = bytearray(build_state())
    data[20] = 7
    data[99] = 8
    state = p.parse_state(data)
    assert state.auto_mode is p.AutoMode.AUTO
    assert state.display is None


def test_assembler_reassembles_chunks() -> None:
    assembler = p.StateAssembler()
    chunks = [SAMPLE_STATE[i : i + 20] for i in range(0, len(SAMPLE_STATE), 20)]
    results = [assembler.feed(chunk) for chunk in chunks]
    packets = [r for r in results if r is not None]
    assert len(packets) == 1
    assert p.parse_state(packets[0]) == p.parse_state(SAMPLE_STATE[: len(packets[0])])
    # Trailing chunks of the same packet were ignored, not glued to the next.
    assert assembler.feed(b"\x01\x02\x03") is None


def test_assembler_single_notification() -> None:
    assert p.StateAssembler().feed(SAMPLE_STATE) == SAMPLE_STATE


def test_assembler_restarts_on_new_header() -> None:
    assembler = p.StateAssembler()
    assert assembler.feed(SAMPLE_STATE[:40]) is None
    # The rest was lost; a new packet starts.
    assert assembler.feed(SAMPLE_STATE[:60]) is None
    assert assembler.feed(SAMPLE_STATE[60:]) == SAMPLE_STATE


def test_assembler_ignores_stray_data() -> None:
    assembler = p.StateAssembler()
    assert assembler.feed(b"") is None
    assert assembler.feed(b"\x00\x01\x02") is None
    assembler.feed(SAMPLE_STATE[:20])
    assembler.reset()
    assert assembler.feed(SAMPLE_STATE[20:]) is None


def _with_words(**words: int) -> bytes:
    data = bytearray(build_state())
    offsets = {"outdoor": 51, "indoor": 54, "co2": 61}
    for name, word in words.items():
        data[offsets[name] : offsets[name] + 2] = word.to_bytes(2, "big")
    return bytes(data)


def test_temperature_sign_and_presence() -> None:
    # Bit 15 = present, bit 14 = negative (Prana Online insideTemperature & co).
    state = p.parse_state(_with_words(outdoor=0xC032, indoor=0x80C8))
    assert state.temperature_outdoor == -5.0
    assert state.temperature_indoor == 20.0
    # A non-zero word without the "present" bit is no sensor.
    assert p.parse_state(_with_words(outdoor=0x00C8)).temperature_outdoor is None


def test_sensor_presence_bit() -> None:
    assert p.parse_state(_with_words(co2=0x8000 | 1200)).co2 == 1200
    assert p.parse_state(_with_words(co2=0x04B0)).co2 is None


def test_winter_and_defrosting() -> None:
    for raw, expected in ((0, (False, False)), (1, (True, False)), (2, (True, True))):
        state = p.parse_state(build_state(winter=raw))
        assert (state.winter, state.defrosting) == expected
