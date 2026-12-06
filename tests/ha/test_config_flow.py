"""Config and options flow."""

from __future__ import annotations

from unittest.mock import patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.prana_ble.const import (
    CONF_IDLE_DISCONNECT,
    CONF_PIN,
    CONF_POLL_INTERVAL,
    CONF_SPEED_COUNT,
    DOMAIN,
    display_name,
    normalize_address,
)

from .conftest import ADDRESS

OTHER = "00:A0:50:00:00:02"


def service_info(address: str, name: str) -> BluetoothServiceInfoBleak:
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=-77,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        source="local",
        device=BLEDevice(address, name, {}),
        advertisement=AdvertisementData(name, {}, {}, [], None, -77, ()),
        connectable=True,
        time=0,
        tx_power=None,
    )


@pytest.fixture(autouse=True)
def no_setup():
    with patch("custom_components.prana_ble.async_setup_entry", return_value=True) as mock:
        yield mock


@pytest.mark.parametrize(
    ("advertised", "expected"),
    [
        ("PRNAQaqKITCHEN", "Prana Kitchen"),
        ("PRNAQaqUPPER FLOOR", "Prana Upper Floor"),
        ("PRNBYavMy unit", "Prana My unit"),
        ("PRNAQaq", "Prana 0001"),
        (None, "Prana 0001"),
        ("SomethingElse", "Prana 0001"),
    ],
)
def test_display_name(advertised: str | None, expected: str) -> None:
    assert display_name(advertised, ADDRESS) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("00:a0:50:00:00:01", ADDRESS),
        (" 00-A0-50-00-00-01 ", ADDRESS),
        ("00a050000001", ADDRESS),
        ("00:A0:50:00:00", None),
        ("zz:A0:50:00:00:01", None),
        ("", None),
    ],
)
def test_normalize_address(raw: str, expected: str | None) -> None:
    assert normalize_address(raw) == expected


async def test_bluetooth_discovery(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(ADDRESS, "PRNAQaqKITCHEN")
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"address": ADDRESS}

    # The advertised name is only a suggestion; the user's choice wins.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "Office", CONF_PIN: "0000"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Office"
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PIN: "0000"}
    assert result["result"].unique_id == ADDRESS


async def test_bluetooth_discovery_of_configured_unit_aborts(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(ADDRESS, "PRNAQaqKITCHEN")
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_invalid_pin_is_rejected(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(ADDRESS, "PRNAQaqKITCHEN")
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "Prana Kitchen", CONF_PIN: "12ab"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PIN: "invalid_pin"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "Prana Kitchen", CONF_PIN: "1234"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PIN] == "1234"


async def test_user_picks_discovered_unit(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    discovered = [
        service_info(ADDRESS, "PRNAQaqKITCHEN"),  # already configured
        service_info(OTHER, "PRNAQaqATTIC"),
        service_info("AA:BB:CC:DD:EE:FF", "Some Speaker"),
    ]
    with patch(
        "custom_components.prana_ble.config_flow.async_discovered_service_info",
        return_value=discovered,
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
    choices = result["data_schema"].schema[CONF_ADDRESS].container
    assert set(choices) == {OTHER, "manual"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: OTHER}
    )
    assert result["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "Prana Attic", CONF_PIN: "0000"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ADDRESS] == OTHER


async def test_user_manual_entry(hass: HomeAssistant) -> None:
    # Nothing discovered: straight to manual entry.
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "manual"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: "not a mac"}
    )
    assert result["errors"] == {CONF_ADDRESS: "invalid_address"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: "00-a0-50-00-00-02"}
    )
    assert result["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "  ", CONF_PIN: "0000"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Prana 0002"
    assert result["data"][CONF_ADDRESS] == OTHER


async def test_manual_entry_of_configured_unit_aborts(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: ADDRESS}
    )
    assert result["type"] is FlowResultType.ABORT


async def test_options_flow(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    user_input = {
        CONF_POLL_INTERVAL: 30,
        CONF_IDLE_DISCONNECT: 20,
        "unavailable_after": 600,
        "command_attempts": 5,
        CONF_SPEED_COUNT: 5,
        CONF_PIN: "0000",
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == user_input
