"""High-level operations expressed as goals.

Most Prana commands are relative ("press the button once"), so a command
that is lost, or sent from a stale idea of the state, leaves the unit in the
wrong place. A goal therefore carries three things:

* ``plan(state, ctx)``: the commands that should move the unit from the
  state it *just reported* towards the target. Called again each round.
* ``done(state)``: whether a freshly read state shows the target reached.
* ``optimistic(state)``: what the state will look like if all goes well, so
  the UI can update before the unit confirms.

The client runs read -> plan -> write -> read -> check in a loop, which makes
every operation safe to retry after a dropped connection.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from .protocol import (
    MAX_BRIGHTNESS,
    MAX_SPEED,
    MIN_BRIGHTNESS,
    AutoMode,
    Command,
    DisplayMode,
    Flow,
    PranaState,
    auto_cycle_commands,
    direct_brightness_command,
    direct_display_command,
    direct_speed_command,
    step_brightness_commands,
    step_display_commands,
    step_speed_commands,
)


class Preset(StrEnum):
    """Operating mode as shown on the app's Mode tab."""

    MANUAL = "manual"
    AUTO = "auto"
    AUTO_PLUS = "auto_plus"
    NIGHT = "night"
    BOOST = "boost"


class Airflow(StrEnum):
    """Which flows are running (the app's direction button)."""

    BOTH = "both"
    SUPPLY = "supply"
    EXHAUST = "exhaust"


@dataclass(frozen=True, slots=True)
class PlanContext:
    """What the planner may rely on in this round."""

    round: int
    direct: bool


@dataclass(frozen=True, slots=True)
class Goal:
    """One user-visible operation. See the module docstring."""

    key: str
    description: str
    plan: Callable[[PranaState, PlanContext], list[int]]
    done: Callable[[PranaState], bool]
    optimistic: Callable[[PranaState], PranaState]
    # Name of the direct-command family this goal can use, if any. The client
    # remembers per family whether the firmware honours direct commands.
    direct_family: str | None = None
    # A strict goal is retried until ``done`` holds and fails loudly if it
    # never does. Non-strict goals are sent once: they rely on a command or a
    # state byte that only one implementation documents, so repeating a
    # possibly-toggling command on an unconfirmed reading could undo it.
    strict: bool = True


def preset_of(state: PranaState) -> Preset:
    """Return the mode the unit is in."""
    if state.auto_mode is AutoMode.AUTO:
        return Preset.AUTO
    if state.auto_mode is AutoMode.AUTO_PLUS:
        return Preset.AUTO_PLUS
    if state.boost:
        return Preset.BOOST
    if state.night:
        return Preset.NIGHT
    return Preset.MANUAL


def airflow_of(state: PranaState) -> Airflow:
    """Return which flows are enabled."""
    if state.supply_on and not state.exhaust_on:
        return Airflow.SUPPLY
    if state.exhaust_on and not state.supply_on:
        return Airflow.EXHAUST
    return Airflow.BOTH


def _power_on_if_off(state: PranaState) -> list[int]:
    # POWER_ON is only ever sent to a unit that reports itself off: in Prana
    # Online 0x0A means "both speeds 0", so it must not reach a running unit.
    return [] if state.power else [int(Command.POWER_ON)]


def _speed_commands(flow: Flow, current: int, target: int, direct: bool) -> list[int]:
    if current == target:
        return []
    if direct:
        return [direct_speed_command(flow, target)]
    return step_speed_commands(flow, current, target)


def set_power(on: bool) -> Goal:
    """Turn the unit on or off."""

    def plan(state: PranaState, _ctx: PlanContext) -> list[int]:
        if state.power == on:
            return []
        return [int(Command.POWER_ON if on else Command.POWER_OFF)]

    return Goal(
        key="power",
        description=f"power {'on' if on else 'off'}",
        plan=plan,
        done=lambda state: state.power == on,
        optimistic=lambda state: replace(state, power=on),
    )


def _active_flows(state: PranaState) -> list[tuple[Flow, int]]:
    """Return (flow, current speed) for what the main speed control drives."""
    if state.flows_locked:
        return [(Flow.BOTH, state.speed)]
    flows = []
    if state.supply_on or not state.exhaust_on:
        flows.append((Flow.SUPPLY, state.supply_speed))
    if state.exhaust_on or not state.supply_on:
        flows.append((Flow.EXHAUST, state.exhaust_speed))
    return flows


def set_speed(level: int) -> Goal:
    """Set the overall speed: the locked speed, or every running flow."""
    _check_speed(level)

    def plan(state: PranaState, ctx: PlanContext) -> list[int]:
        commands = _power_on_if_off(state)
        # A direct speed command may or may not leave auto mode by itself;
        # give it one round to do so before pressing the auto button.
        if state.auto_mode is not AutoMode.MANUAL and (ctx.round > 0 or not ctx.direct):
            commands += auto_cycle_commands(state.auto_mode, AutoMode.MANUAL)
        for flow, current in _active_flows(state):
            commands += _speed_commands(flow, current, level, ctx.direct)
        return commands

    def done(state: PranaState) -> bool:
        return (
            state.power
            and state.auto_mode is AutoMode.MANUAL
            and all(current == level for _, current in _active_flows(state))
        )

    def optimistic(state: PranaState) -> PranaState:
        changes: dict = {"power": True, "auto_mode": AutoMode.MANUAL}
        for flow, _ in _active_flows(state):
            changes[_SPEED_FIELD[flow]] = level
        return replace(state, **changes)

    return Goal(
        key="speed",
        description=f"speed {level}",
        plan=plan,
        done=done,
        optimistic=optimistic,
        direct_family="speed",
    )


_SPEED_FIELD = {
    Flow.BOTH: "speed",
    Flow.SUPPLY: "supply_speed",
    Flow.EXHAUST: "exhaust_speed",
}
_ENABLED_FIELD = {Flow.SUPPLY: "supply_on", Flow.EXHAUST: "exhaust_on"}
_TOGGLE = {Flow.SUPPLY: Command.SUPPLY_TOGGLE, Flow.EXHAUST: Command.EXHAUST_TOGGLE}


def set_flow_speed(flow: Flow, level: int) -> Goal:
    """Set one flow's speed; this unlocks the flows and enables that flow."""
    if flow is Flow.BOTH:
        raise ValueError("use set_speed for both flows")
    _check_speed(level)
    speed_field, enabled_field = _SPEED_FIELD[flow], _ENABLED_FIELD[flow]

    def plan(state: PranaState, ctx: PlanContext) -> list[int]:
        commands = _power_on_if_off(state)
        if state.flows_locked:
            commands.append(int(Command.FLOW_LOCK_TOGGLE))
        if not getattr(state, enabled_field):
            commands.append(int(_TOGGLE[flow]))
        commands += _speed_commands(flow, getattr(state, speed_field), level, ctx.direct)
        return commands

    def done(state: PranaState) -> bool:
        return (
            state.power
            and not state.flows_locked
            and getattr(state, enabled_field)
            and getattr(state, speed_field) == level
        )

    def optimistic(state: PranaState) -> PranaState:
        return replace(
            state,
            power=True,
            flows_locked=False,
            **{enabled_field: True, speed_field: level},
        )

    return Goal(
        key=f"{flow.value}_speed",
        description=f"{flow.value} speed {level}",
        plan=plan,
        done=done,
        optimistic=optimistic,
        direct_family="speed",
    )


def set_airflow(airflow: Airflow) -> Goal:
    """Choose which flows run: both, supply only or exhaust only."""
    want_supply = airflow is not Airflow.EXHAUST
    want_exhaust = airflow is not Airflow.SUPPLY

    def plan(state: PranaState, ctx: PlanContext) -> list[int]:
        commands: list[int] = []
        # If the plain toggles did not take while the flows are locked, the
        # unit probably only allows single-flow operation in separate mode.
        if ctx.round > 0 and state.flows_locked:
            commands.append(int(Command.FLOW_LOCK_TOGGLE))
        enable: list[int] = []
        disable: list[int] = []
        for flow, wanted in ((Flow.SUPPLY, want_supply), (Flow.EXHAUST, want_exhaust)):
            if getattr(state, _ENABLED_FIELD[flow]) != wanted:
                (enable if wanted else disable).append(int(_TOGGLE[flow]))
        # Enable before disabling so the unit never sees both flows off.
        return commands + enable + disable

    return Goal(
        key="airflow",
        description=f"airflow {airflow.value}",
        plan=plan,
        done=lambda state: state.supply_on == want_supply and state.exhaust_on == want_exhaust,
        optimistic=lambda state: replace(state, supply_on=want_supply, exhaust_on=want_exhaust),
    )


def set_preset(preset: Preset) -> Goal:
    """Switch the operating mode."""
    if preset in (Preset.AUTO, Preset.AUTO_PLUS):
        target = AutoMode.AUTO if preset is Preset.AUTO else AutoMode.AUTO_PLUS

        def plan_auto(state: PranaState, ctx: PlanContext) -> list[int]:
            commands = _power_on_if_off(state)
            if state.auto_mode is target:
                return commands
            if ctx.direct:
                return [
                    *commands,
                    int(Command.AUTO if target is AutoMode.AUTO else Command.AUTO_PLUS),
                ]
            return commands + auto_cycle_commands(state.auto_mode, target)

        return Goal(
            key="preset",
            description=f"preset {preset.value}",
            plan=plan_auto,
            done=lambda state: state.power and state.auto_mode is target,
            optimistic=lambda state: replace(
                state, power=True, auto_mode=target, night=False, boost=False
            ),
            direct_family="auto",
        )

    if preset is Preset.MANUAL:

        def plan_manual(state: PranaState, ctx: PlanContext) -> list[int]:
            commands = auto_cycle_commands(state.auto_mode, AutoMode.MANUAL)
            # Pressing Boost or Night again does not leave them (checked on
            # hardware; Prana Online does not send it either). Prana Online
            # leaves them by changing the speed, so step one level away from
            # the mode's own speed: Boost runs at max, Night at min.
            if state.boost or state.night:
                target = MAX_SPEED - 1 if state.boost else 2
                for flow, current in _active_flows(state):
                    commands += _speed_commands(flow, current, target, ctx.direct)
            return commands

        return Goal(
            key="preset",
            description="preset manual",
            plan=plan_manual,
            done=lambda state: preset_of(state) is Preset.MANUAL,
            optimistic=lambda state: replace(
                state, auto_mode=AutoMode.MANUAL, night=False, boost=False
            ),
            strict=False,
        )

    command, field = (
        (Command.NIGHT, "night") if preset is Preset.NIGHT else (Command.BOOST, "boost")
    )

    def plan_mode(state: PranaState, _ctx: PlanContext) -> list[int]:
        commands = _power_on_if_off(state)
        if not getattr(state, field):
            commands.append(int(command))
        return commands

    return Goal(
        key="preset",
        description=f"preset {preset.value}",
        plan=plan_mode,
        done=lambda state: state.power and getattr(state, field),
        optimistic=lambda state: replace(
            state,
            power=True,
            auto_mode=AutoMode.MANUAL,
            night=preset is Preset.NIGHT,
            boost=preset is Preset.BOOST,
        ),
        strict=False,
    )


def _toggle_goal(key: str, field: str, command: Command, on: bool) -> Goal:
    def plan(state: PranaState, _ctx: PlanContext) -> list[int]:
        return [] if getattr(state, field) == on else [int(command)]

    return Goal(
        key=key,
        description=f"{key} {'on' if on else 'off'}",
        plan=plan,
        done=lambda state: getattr(state, field) == on,
        optimistic=lambda state: replace(state, **{field: on}),
    )


def set_flows_locked(on: bool) -> Goal:
    """Lock (synchronise) or unlock the supply and exhaust speeds."""
    return _toggle_goal("flows_locked", "flows_locked", Command.FLOW_LOCK_TOGGLE, on)


def set_heating(on: bool) -> Goal:
    """Switch the mini heater."""
    return _toggle_goal("heating", "heating", Command.HEATING_TOGGLE, on)


def set_winter(on: bool) -> Goal:
    """Switch winter (anti-freeze) mode."""
    return _toggle_goal("winter", "winter", Command.WINTER_TOGGLE, on)


def set_brightness(level: int) -> Goal:
    """Set the screen brightness, 1..6."""
    if not MIN_BRIGHTNESS <= level <= MAX_BRIGHTNESS:
        raise ValueError(f"brightness out of range: {level}")

    def plan(state: PranaState, ctx: PlanContext) -> list[int]:
        if state.brightness == level:
            return []
        if ctx.direct:
            return [direct_brightness_command(level)]
        return step_brightness_commands(state.brightness, level)

    return Goal(
        key="brightness",
        description=f"brightness {level}",
        plan=plan,
        done=lambda state: state.brightness == level,
        optimistic=lambda state: replace(state, brightness=level),
        direct_family="brightness",
    )


def set_display(mode: DisplayMode) -> Goal:
    """Choose what the unit's screen shows."""

    def plan(state: PranaState, ctx: PlanContext) -> list[int]:
        if state.display is mode:
            return []
        direct = direct_display_command(mode)
        if direct is not None and (ctx.direct or state.display is None):
            return [direct]
        if state.display is None:
            return []
        return step_display_commands(state.display, mode)

    return Goal(
        key="display",
        description=f"display {mode.name.lower()}",
        plan=plan,
        done=lambda state: state.display is mode,
        optimistic=lambda state: replace(state, display=mode),
        direct_family="display",
    )


def _check_speed(level: int) -> None:
    if not 1 <= level <= MAX_SPEED:
        raise ValueError(f"speed out of range: {level}")
