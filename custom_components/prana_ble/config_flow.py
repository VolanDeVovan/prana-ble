"""Config and options flow for Prana BLE."""

from __future__ import annotations

from typing import Any

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector
import voluptuous as vol

from .const import (
    CONF_COMMAND_ATTEMPTS,
    CONF_IDLE_DISCONNECT,
    CONF_PIN,
    CONF_POLL_INTERVAL,
    CONF_SPEED_COUNT,
    CONF_UNAVAILABLE_AFTER,
    DEFAULT_COMMAND_ATTEMPTS,
    DEFAULT_IDLE_DISCONNECT,
    DEFAULT_PIN,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_SPEED_COUNT,
    DEFAULT_UNAVAILABLE_AFTER,
    DOMAIN,
    display_name,
    is_prana_name,
    is_valid_pin,
    normalize_address,
)
from .prana_core import MAX_SPEED, SERVICE_UUID

_MANUAL = "manual"


def _is_prana(info: BluetoothServiceInfoBleak) -> bool:
    return is_prana_name(info.name) or SERVICE_UUID in info.service_uuids


class PranaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a Prana unit, discovered over Bluetooth or by MAC address."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        self._discovered: dict[str, str] = {}
        self._address: str | None = None
        self._default_name: str = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> PranaOptionsFlow:
        """Return the options flow."""
        return PranaOptionsFlow()

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a unit found by Home Assistant's Bluetooth scanners."""
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address.upper()
        self._default_name = display_name(discovery_info.name, self._address)
        self.context["title_placeholders"] = {"name": self._default_name}
        return await self.async_step_confirm()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user pick a discovered unit or go to manual entry."""
        if user_input is not None:
            choice = user_input[CONF_ADDRESS]
            if choice == _MANUAL:
                return await self.async_step_manual()
            await self.async_set_unique_id(choice, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._address = choice
            self._default_name = self._discovered[choice]
            return await self.async_step_confirm()

        configured = self._async_current_ids()
        for info in async_discovered_service_info(self.hass, connectable=True):
            address = info.address.upper()
            if address not in configured and _is_prana(info):
                self._discovered[address] = display_name(info.name, address)
        if not self._discovered:
            return await self.async_step_manual()

        choices = {address: f"{name} ({address})" for address, name in self._discovered.items()}
        choices[_MANUAL] = "Enter MAC address manually"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(choices)}),
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a MAC address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = normalize_address(user_input[CONF_ADDRESS])
            if address is None:
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                self._address = address
                info = async_last_service_info(self.hass, address, connectable=True)
                self._default_name = display_name(info.name if info else None, address)
                return await self.async_step_confirm()
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_ADDRESS): str}), user_input or {}
            ),
            errors=errors,
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Name the unit and enter its PIN.

        No connection is attempted here on purpose: with a weak signal the
        test would fail more often than the integration itself, which keeps
        retrying in the background.
        """
        assert self._address is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip() or self._default_name
            pin = user_input[CONF_PIN].strip()
            if not is_valid_pin(pin):
                errors[CONF_PIN] = "invalid_pin"
            else:
                return self.async_create_entry(
                    title=name, data={CONF_ADDRESS: self._address, CONF_PIN: pin}
                )
        return self.async_show_form(
            step_id="confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_NAME): str, vol.Required(CONF_PIN): str}),
                user_input or {CONF_NAME: self._default_name, CONF_PIN: DEFAULT_PIN},
            ),
            description_placeholders={"address": self._address},
            errors=errors,
        )


def _number(minimum: int, maximum: int, unit: str | None = None) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=selector.NumberSelectorMode.BOX
    )
    if unit is not None:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


class PranaOptionsFlow(OptionsFlow):
    """Tune polling and connection behaviour."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not is_valid_pin(str(user_input[CONF_PIN]).strip()):
                errors[CONF_PIN] = "invalid_pin"
            else:
                data = {
                    key: int(value) if key != CONF_PIN else str(value).strip()
                    for key, value in user_input.items()
                }
                return self.async_create_entry(data=data)

        entry = self.config_entry
        current = {
            CONF_POLL_INTERVAL: DEFAULT_POLL_INTERVAL,
            CONF_IDLE_DISCONNECT: DEFAULT_IDLE_DISCONNECT,
            CONF_UNAVAILABLE_AFTER: DEFAULT_UNAVAILABLE_AFTER,
            CONF_COMMAND_ATTEMPTS: DEFAULT_COMMAND_ATTEMPTS,
            CONF_SPEED_COUNT: DEFAULT_SPEED_COUNT,
            CONF_PIN: entry.data.get(CONF_PIN, DEFAULT_PIN),
            **entry.options,
            **(user_input or {}),
        }
        schema = vol.Schema(
            {
                vol.Required(CONF_POLL_INTERVAL): _number(10, 3600, "s"),
                vol.Required(CONF_IDLE_DISCONNECT): _number(0, 3600, "s"),
                vol.Required(CONF_UNAVAILABLE_AFTER): _number(0, 86400, "s"),
                vol.Required(CONF_COMMAND_ATTEMPTS): _number(1, 10),
                vol.Required(CONF_SPEED_COUNT): _number(1, MAX_SPEED),
                vol.Required(CONF_PIN): str,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            errors=errors,
        )
