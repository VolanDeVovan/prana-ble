"""The integration end to end, inside Home Assistant, against a fake unit."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.prana_ble.const import CONF_SPEED_COUNT, CONF_UNAVAILABLE_AFTER
from custom_components.prana_ble.diagnostics import async_get_config_entry_diagnostics

from ..fakes import SAMPLE_STATE, FakeLink, FakeUnit

FAN = "fan.prana_test"


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)
    await hass.async_block_till_done()


async def poll(hass: HomeAssistant, freezer, seconds: int = 61) -> None:
    """Let ``seconds`` pass on both the wall clock and the monotonic one."""
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_entities(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    fan = hass.states.get(FAN)
    assert fan.state == STATE_ON
    assert fan.attributes["percentage"] == 30
    assert fan.attributes["preset_mode"] == "manual"
    assert fan.attributes["preset_modes"] == ["manual", "auto", "auto_plus", "night", "boost"]

    assert hass.states.get("switch.prana_test_synchronise_air_flows").state == STATE_ON
    assert hass.states.get("switch.prana_test_heating").state == STATE_OFF
    assert hass.states.get("switch.prana_test_winter_mode").state == STATE_OFF
    assert hass.states.get("switch.prana_test_bluetooth_connection").state == STATE_ON
    assert hass.states.get("select.prana_test_air_flow").state == "both"
    assert hass.states.get("select.prana_test_display").state == "fan"
    assert hass.states.get("number.prana_test_supply_speed").state == "3"
    assert hass.states.get("number.prana_test_exhaust_speed").state == "3"
    assert hass.states.get("number.prana_test_display_brightness").state == "6"
    assert hass.states.get("sensor.prana_test_connection_status").state == "connected"

    # A unit without a sensor board gets no measurement entities at all.
    registry = er.async_get(hass)
    sensors = [
        entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, loaded.entry_id)
        if entity.domain == "sensor"
    ]
    assert sorted(sensors) == [
        "sensor.prana_test_bluetooth_signal",
        "sensor.prana_test_connection_status",
    ]
    # The single-source clock command is opt-in.
    assert registry.async_get("button.prana_test_synchronise_clock").disabled


async def test_fan_services(hass: HomeAssistant, loaded: MockConfigEntry, unit: FakeUnit) -> None:
    await call(hass, "fan", "set_percentage", FAN, percentage=80)
    assert unit.speed == 8
    assert hass.states.get(FAN).attributes["percentage"] == 80

    await call(hass, "fan", "turn_off", FAN)
    assert unit.power is False
    assert hass.states.get(FAN).state == STATE_OFF

    await call(hass, "fan", "turn_on", FAN)
    assert unit.power is True

    await call(hass, "fan", "set_preset_mode", FAN, preset_mode="auto_plus")
    assert unit.auto == 2
    assert hass.states.get(FAN).attributes["preset_mode"] == "auto_plus"

    await call(hass, "fan", "set_preset_mode", FAN, preset_mode="night")
    assert unit.night is True

    await call(hass, "fan", "set_preset_mode", FAN, preset_mode="manual")
    assert (unit.auto, unit.night, unit.boost) == (0, False, False)

    await call(hass, "fan", "turn_off", FAN)
    await call(hass, "fan", "turn_on", FAN, percentage=50)
    assert (unit.power, unit.speed) == (True, 5)

    await call(hass, "fan", "set_percentage", FAN, percentage=0)
    assert unit.power is False


async def test_other_controls(hass: HomeAssistant, loaded: MockConfigEntry, unit: FakeUnit) -> None:
    await call(hass, "switch", "turn_on", "switch.prana_test_winter_mode")
    assert unit.winter is True
    await call(hass, "switch", "turn_on", "switch.prana_test_heating")
    assert unit.heating is True
    await call(hass, "switch", "turn_off", "switch.prana_test_heating")
    assert unit.heating is False

    await call(hass, "number", "set_value", "number.prana_test_supply_speed", value=7)
    assert (unit.locked, unit.supply_speed, unit.exhaust_speed) == (False, 7, 3)
    assert hass.states.get("switch.prana_test_synchronise_air_flows").state == STATE_OFF
    # Unlocked: the fan shows the faster of the running flows.
    assert hass.states.get(FAN).attributes["percentage"] == 70

    await call(hass, "select", "select_option", "select.prana_test_air_flow", option="exhaust")
    assert (unit.supply_on, unit.exhaust_on) == (False, True)
    assert hass.states.get(FAN).attributes["percentage"] == 30

    await call(hass, "switch", "turn_on", "switch.prana_test_synchronise_air_flows")
    assert unit.locked is True

    await call(hass, "number", "set_value", "number.prana_test_display_brightness", value=2)
    assert unit.brightness == 2
    await call(hass, "select", "select_option", "select.prana_test_display", option="time")
    assert unit.display == 10


@pytest.mark.parametrize("unit", [FakeUnit(speed=3)])
async def test_speed_count_option(
    hass: HomeAssistant, link: FakeLink, entry: MockConfigEntry, unit: FakeUnit
) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_SPEED_COUNT: 5})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(FAN).attributes["percentage"] == 60
    assert hass.states.get("number.prana_test_supply_speed").attributes["max"] == 5
    await call(hass, "fan", "set_percentage", FAN, percentage=100)
    assert unit.speed == 5


async def test_failed_command_raises_and_shows_real_state(
    hass: HomeAssistant, loaded: MockConfigEntry, link: FakeLink, unit: FakeUnit
) -> None:
    link.advertising = False
    link.fail_connects = 99
    link.clients[-1].drop()
    await hass.async_block_till_done()

    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "fan", "set_percentage", FAN, percentage=90)

    assert err.value.translation_key == "connection_failed"
    assert unit.speed == 3
    # The optimistic 90 % is rolled back; the last real state stays.
    assert hass.states.get(FAN).attributes["percentage"] == 30
    assert hass.states.get("sensor.prana_test_connection_status").state == "connect_failed"


async def test_missed_polls_do_not_flap_availability(
    hass: HomeAssistant, freezer, loaded: MockConfigEntry, link: FakeLink
) -> None:
    link.fail_connects = 99
    link.clients[-1].drop()
    await hass.async_block_till_done()

    for _ in range(3):
        await poll(hass, freezer)
        assert hass.states.get(FAN).state == STATE_ON, "still within the grace period"

    await poll(hass, freezer, 400)
    assert hass.states.get(FAN).state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.prana_test_connection_status").state == "connect_failed"

    link.fail_connects = 0
    await poll(hass, freezer)
    assert hass.states.get(FAN).state == STATE_ON


async def test_grace_period_can_be_disabled(
    hass: HomeAssistant, freezer, link: FakeLink, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_UNAVAILABLE_AFTER: 0})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    link.fail_connects = 99
    link.clients[-1].drop()
    await poll(hass, freezer)
    assert hass.states.get(FAN).state == STATE_UNAVAILABLE


async def test_setup_succeeds_while_unit_is_unreachable(
    hass: HomeAssistant, freezer, link: FakeLink, entry: MockConfigEntry
) -> None:
    link.advertising = False
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(FAN).state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.prana_test_connection_status").state == "not_found"

    link.advertising = True
    await poll(hass, freezer)
    assert hass.states.get(FAN).state == STATE_ON


async def test_connection_switch_hands_the_unit_over(
    hass: HomeAssistant, freezer, loaded: MockConfigEntry, link: FakeLink
) -> None:
    switch = "switch.prana_test_bluetooth_connection"
    await call(hass, "switch", "turn_off", switch)

    assert link.clients[-1].is_connected is False
    assert hass.states.get(switch).state == STATE_OFF
    assert hass.states.get(FAN).state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.prana_test_connection_status").state == "disabled"
    connects = link.connect_calls
    await poll(hass, freezer)
    assert link.connect_calls == connects, "no polling while released"

    await call(hass, "switch", "turn_on", switch)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(FAN).state == STATE_ON


async def test_connection_switch_restores_released_state(
    hass: HomeAssistant, link: FakeLink, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    with patch(
        "custom_components.prana_ble.switch.PranaConnectionSwitch.async_get_last_state",
        return_value=State("switch.prana_test_bluetooth_connection", STATE_OFF),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get("switch.prana_test_bluetooth_connection").state == STATE_OFF
    assert not any(client.is_connected for client in link.clients)


async def test_measurements_appear_when_reported(
    hass: HomeAssistant, freezer, loaded: MockConfigEntry, unit: FakeUnit
) -> None:
    assert hass.states.get("sensor.prana_test_carbon_dioxide") is None

    unit.packet = lambda: SAMPLE_STATE  # a unit with a sensor board
    await poll(hass, freezer)

    assert hass.states.get("sensor.prana_test_carbon_dioxide").state == "681"
    assert hass.states.get("sensor.prana_test_humidity").state == "61"
    assert hass.states.get("sensor.prana_test_indoor_temperature").state == "19.4"
    assert hass.states.get("sensor.prana_test_outdoor_temperature").state == "12.5"
    assert hass.states.get("sensor.prana_test_supply_air_temperature").state == "14.4"
    assert hass.states.get("sensor.prana_test_exhaust_air_temperature") is None
    assert hass.states.get(FAN).attributes["preset_mode"] == "auto"


async def test_unload_disconnects(
    hass: HomeAssistant, loaded: MockConfigEntry, link: FakeLink
) -> None:
    assert link.clients[-1].is_connected
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert link.clients[-1].is_connected is False


async def test_diagnostics(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    data = await async_get_config_entry_diagnostics(hass, loaded)
    assert data["entry"]["data"]["pin"] == "**REDACTED**"
    assert data["connection"]["status"] == "connected"
    assert data["state"]["speed"] == 3
    assert data["raw_state"].startswith("beef0501")
    assert data["stats"]["connects"] == 1
