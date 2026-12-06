"""Fixtures for tests that run inside the Home Assistant test harness."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.prana_ble.const import CONF_PIN, DOMAIN
from custom_components.prana_ble.prana_core import PranaClient

from ..fakes import FakeLink, FakeUnit

ADDRESS = "00:A0:50:00:00:01"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations: None, enable_bluetooth: None) -> None:
    """Load custom integrations and a mocked Bluetooth stack in every test."""


@pytest.fixture
def unit() -> FakeUnit:
    return FakeUnit(speed=3)


@pytest.fixture
def link(unit: FakeUnit) -> Iterator[FakeLink]:
    """Route the integration's BLE traffic to a fake unit."""
    fake = FakeLink(unit)

    def client(*args: Any, **kwargs: Any) -> PranaClient:
        return PranaClient(*args, connector=fake.connector, sleep=fake.sleep, **kwargs)

    with (
        patch(
            "custom_components.prana_ble.coordinator.bluetooth.async_ble_device_from_address",
            side_effect=lambda *_args, **_kwargs: fake.ble_device(),
        ),
        patch("custom_components.prana_ble.coordinator.PranaClient", side_effect=client),
    ):
        yield fake


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Prana Test",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_PIN: "0000"},
    )


@pytest.fixture
async def loaded(hass: HomeAssistant, link: FakeLink, entry: MockConfigEntry) -> MockConfigEntry:
    """Set the integration up against the fake unit and wait for the first poll."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry
