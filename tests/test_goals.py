"""Planning: which commands each goal produces from a given state."""

from __future__ import annotations

import pytest

from prana_core import goals as g
from prana_core.goals import PlanContext
from prana_core.protocol import AutoMode, DisplayMode, Flow, PranaState, parse_state

from .fakes import FakeUnit, build_state

DIRECT = PlanContext(round=0, direct=True)
STEP = PlanContext(round=0, direct=False)


def state(**fields: object) -> PranaState:
    return parse_state(build_state(**fields))


def converge(goal: g.Goal, unit: FakeUnit, ctx: PlanContext, rounds: int = 4) -> list[int]:
    """Apply the goal's plans to a fake unit until done; return what was sent."""
    sent: list[int] = []
    for index in range(rounds):
        current = parse_state(unit.packet())
        if goal.done(current):
            return sent
        commands = goal.plan(current, PlanContext(round=index, direct=ctx.direct))
        assert commands, f"nothing planned although not done: {current}"
        for command in commands:
            unit.handle(command)
        sent += commands
    assert goal.done(parse_state(unit.packet())), "goal did not converge"
    return sent


def test_power() -> None:
    assert g.set_power(True).plan(state(power=False), STEP) == [0x0A]
    assert g.set_power(False).plan(state(power=True), STEP) == [0x01]
    # Never "turn on" a unit that is on: 0x0A may be a toggle.
    assert g.set_power(True).plan(state(power=True), STEP) == []
    assert g.set_power(False).plan(state(power=False), STEP) == []


def test_speed_direct_locked() -> None:
    goal = g.set_speed(7)
    assert goal.plan(state(speed=3), DIRECT) == [0x39]
    assert goal.plan(state(speed=7), DIRECT) == []
    assert goal.done(state(speed=7))
    assert not goal.done(state(speed=7, power=False))


def test_speed_stepping_locked() -> None:
    goal = g.set_speed(5)
    assert goal.plan(state(speed=3), STEP) == [0x0C, 0x0C]
    assert goal.plan(state(speed=8), STEP) == [0x0B] * 3


def test_speed_powers_on_first() -> None:
    assert g.set_speed(4).plan(state(power=False, speed=2), DIRECT) == [0x0A, 0x36]


def test_speed_leaves_auto() -> None:
    goal = g.set_speed(4)
    auto = state(auto=1, speed=4)
    assert not goal.done(auto)
    # Direct: first hope the speed command leaves auto by itself...
    assert goal.plan(state(auto=1, speed=2), DIRECT) == [0x36]
    # ...and if a later round still sees auto, press the auto button.
    assert goal.plan(auto, PlanContext(round=1, direct=True)) == [0x18, 0x18]
    assert goal.plan(state(auto=2, speed=3), STEP) == [0x18, 0x0C]


def test_speed_unlocked_drives_running_flows() -> None:
    goal = g.set_speed(6)
    both = state(locked=False, supply_speed=2, exhaust_speed=6)
    assert goal.plan(both, DIRECT) == [0x24]
    assert goal.plan(state(locked=False, supply_speed=2, exhaust_speed=4), DIRECT) == [0x24, 0x2E]
    supply_only = state(locked=False, exhaust_on=False, supply_speed=5, exhaust_speed=1)
    assert goal.plan(supply_only, STEP) == [0x0E]
    assert goal.done(state(locked=False, exhaust_on=False, supply_speed=6, exhaust_speed=1))


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize(
    "start",
    [
        {"speed": 1},
        {"speed": 10},
        {"power": False, "speed": 2},
        {"auto": 1, "speed": 2},
        {"auto": 2, "speed": 9},
        {"locked": False, "supply_speed": 1, "exhaust_speed": 9},
    ],
)
def test_speed_converges(direct: bool, start: dict) -> None:
    unit = FakeUnit(direct=direct, **start)
    converge(g.set_speed(6), unit, PlanContext(round=0, direct=direct))
    assert parse_state(unit.packet()).effective_speed == 6


def test_flow_speed_unlocks_and_enables() -> None:
    goal = g.set_flow_speed(Flow.SUPPLY, 4)
    assert goal.plan(state(locked=True, supply_speed=3), DIRECT) == [0x09, 0x22]
    assert goal.plan(state(locked=False, supply_on=False, supply_speed=3), STEP) == [0x0D, 0x0E]
    assert goal.plan(state(locked=False, exhaust_speed=3), DIRECT) == [0x22]
    exhaust = g.set_flow_speed(Flow.EXHAUST, 2)
    assert exhaust.plan(state(locked=False, exhaust_speed=3), DIRECT) == [0x2A]
    assert exhaust.plan(state(locked=False, exhaust_speed=3), STEP) == [0x12]
    assert exhaust.key != goal.key
    with pytest.raises(ValueError):
        g.set_flow_speed(Flow.BOTH, 3)
    with pytest.raises(ValueError):
        g.set_flow_speed(Flow.SUPPLY, 0)


def test_airflow() -> None:
    assert g.airflow_of(state()) is g.Airflow.BOTH
    assert g.airflow_of(state(exhaust_on=False)) is g.Airflow.SUPPLY
    assert g.airflow_of(state(supply_on=False)) is g.Airflow.EXHAUST
    assert g.set_airflow(g.Airflow.SUPPLY).plan(state(), STEP) == [0x10]
    assert g.set_airflow(g.Airflow.EXHAUST).plan(state(), STEP) == [0x0D]
    assert g.set_airflow(g.Airflow.BOTH).plan(state(supply_on=False), STEP) == [0x0D]
    assert g.set_airflow(g.Airflow.BOTH).plan(state(), STEP) == []
    # Swapping sides enables the new flow before disabling the old one.
    swap = g.set_airflow(g.Airflow.EXHAUST).plan(state(exhaust_on=False), STEP)
    assert swap == [0x10, 0x0D]
    # Second round on a locked unit: try again in separate mode.
    retry = g.set_airflow(g.Airflow.SUPPLY).plan(state(), PlanContext(round=1, direct=False))
    assert retry == [0x09, 0x10]


def test_preset_auto() -> None:
    assert g.set_preset(g.Preset.AUTO).plan(state(), DIRECT) == [0x43]
    assert g.set_preset(g.Preset.AUTO_PLUS).plan(state(), DIRECT) == [0x44]
    assert g.set_preset(g.Preset.AUTO).plan(state(), STEP) == [0x18]
    assert g.set_preset(g.Preset.AUTO_PLUS).plan(state(), STEP) == [0x18, 0x18]
    assert g.set_preset(g.Preset.AUTO).plan(state(auto=2), STEP) == [0x18, 0x18]
    assert g.set_preset(g.Preset.AUTO).plan(state(auto=1), DIRECT) == []
    assert g.set_preset(g.Preset.AUTO).plan(state(power=False), STEP) == [0x0A, 0x18]
    assert g.set_preset(g.Preset.AUTO).strict


def test_preset_night_and_boost_are_sent_once() -> None:
    night = g.set_preset(g.Preset.NIGHT)
    assert night.plan(state(), STEP) == [0x06]
    assert night.plan(state(night=True), STEP) == []
    assert not night.strict
    boost = g.set_preset(g.Preset.BOOST)
    assert boost.plan(state(), STEP) == [0x07]
    assert boost.plan(state(boost=True), STEP) == []
    assert not boost.strict


def test_preset_manual() -> None:
    manual = g.set_preset(g.Preset.MANUAL)
    assert manual.plan(state(auto=1), STEP) == [0x18, 0x18]
    assert manual.plan(state(auto=2), STEP) == [0x18]
    # Leaving Night/Boost = one speed step away from the mode's own speed.
    assert manual.plan(state(night=True, speed=1), STEP) == [0x0C]
    assert manual.plan(state(night=True, speed=1), DIRECT) == [0x34]
    assert manual.plan(state(boost=True, speed=10), STEP) == [0x0B]
    assert manual.plan(state(boost=True, speed=10), DIRECT) == [0x3B]
    assert manual.plan(state(), STEP) == []
    assert manual.done(state())


def test_preset_of() -> None:
    assert g.preset_of(state()) is g.Preset.MANUAL
    assert g.preset_of(state(auto=1)) is g.Preset.AUTO
    assert g.preset_of(state(auto=2)) is g.Preset.AUTO_PLUS
    assert g.preset_of(state(night=True)) is g.Preset.NIGHT
    assert g.preset_of(state(boost=True)) is g.Preset.BOOST


@pytest.mark.parametrize(
    ("factory", "field", "command"),
    [
        (g.set_flows_locked, "locked", 0x09),
        (g.set_heating, "heating", 0x05),
        (g.set_winter, "winter", 0x16),
    ],
)
def test_toggles_only_fire_when_needed(factory, field: str, command: int) -> None:
    assert factory(True).plan(state(**{field: False}), STEP) == [command]
    assert factory(True).plan(state(**{field: True}), STEP) == []
    assert factory(False).plan(state(**{field: True}), STEP) == [command]
    assert factory(False).plan(state(**{field: False}), STEP) == []
    assert factory(True).done(state(**{field: True}))


def test_brightness() -> None:
    assert g.set_brightness(3).plan(state(brightness=6), DIRECT) == [0x71]
    assert g.set_brightness(3).plan(state(brightness=6), STEP) == [0x02] * 3
    assert g.set_brightness(3).plan(state(brightness=3), DIRECT) == []
    with pytest.raises(ValueError):
        g.set_brightness(0)
    with pytest.raises(ValueError):
        g.set_brightness(7)


def test_display() -> None:
    goal = g.set_display(DisplayMode.TIME)
    assert goal.plan(state(display=0), DIRECT) == [0x64]
    assert goal.plan(state(display=0), STEP) == [0x19]
    assert goal.plan(state(display=10), STEP) == []


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("target", list(DisplayMode))
@pytest.mark.parametrize("start", [0, 7, 9, 10])
def test_display_converges(direct: bool, target: DisplayMode, start: int) -> None:
    unit = FakeUnit(direct=direct, display=start)
    converge(g.set_display(target), unit, PlanContext(round=0, direct=direct))
    assert unit.display == int(target)


def test_optimistic_state_satisfies_goal() -> None:
    base = state(power=False, auto=1, locked=True, brightness=2)
    goals = [
        g.set_power(True),
        g.set_speed(8),
        g.set_flow_speed(Flow.SUPPLY, 2),
        g.set_flow_speed(Flow.EXHAUST, 9),
        g.set_airflow(g.Airflow.SUPPLY),
        g.set_airflow(g.Airflow.EXHAUST),
        *(g.set_preset(preset) for preset in g.Preset),
        g.set_flows_locked(False),
        g.set_heating(True),
        g.set_winter(True),
        g.set_brightness(5),
        g.set_display(DisplayMode.CO2),
    ]
    for goal in goals:
        assert goal.done(goal.optimistic(base)), goal.description
    assert g.set_speed(8).optimistic(base).auto_mode is AutoMode.MANUAL
