"""Constants for the Prana BLE integration."""

from __future__ import annotations

import re
from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "prana_ble"
MANUFACTURER: Final = "Prana"

PLATFORMS: Final = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.FAN,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONF_PIN: Final = "pin"
DEFAULT_PIN: Final = "0000"

CONF_POLL_INTERVAL: Final = "poll_interval"
CONF_IDLE_DISCONNECT: Final = "idle_disconnect"
CONF_UNAVAILABLE_AFTER: Final = "unavailable_after"
CONF_COMMAND_ATTEMPTS: Final = "command_attempts"
CONF_SPEED_COUNT: Final = "speed_count"

DEFAULT_POLL_INTERVAL: Final = 60
# 0 keeps the link open, which is what a weak signal wants: establishing a
# connection is the step that fails, a standing one mostly survives.
DEFAULT_IDLE_DISCONNECT: Final = 0
DEFAULT_UNAVAILABLE_AFTER: Final = 300
DEFAULT_COMMAND_ATTEMPTS: Final = 3
DEFAULT_SPEED_COUNT: Final = 10

# Advertised local names look like "PRNAQaqKITCHEN": a model prefix followed
# by the name the owner gave the unit in the app.
_NAME_PREFIXES: Final = ("PRNAQaq", "PRNBYav", "PRNA", "PRNB", "PRANA")
_ADDRESS_RE: Final = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
_PIN_RE: Final = re.compile(r"^\d{1,8}$")


def is_prana_name(local_name: str | None) -> bool:
    """Return whether an advertised name belongs to a Prana unit."""
    return bool(local_name) and local_name.startswith(("PRNA", "PRNB", "PRANA"))


def display_name(local_name: str | None, address: str) -> str:
    """Turn an advertised name into a friendly device name."""
    name = (local_name or "").strip()
    for prefix in _NAME_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix) :].strip()
            break
    else:
        name = ""
    if not name:
        return f"Prana {address[-5:].replace(':', '')}"
    if name.isupper():
        name = name.title()
    return f"Prana {name}"


def normalize_address(value: str) -> str | None:
    """Return a canonical MAC address, or None if ``value`` is not one."""
    candidate = value.strip().upper().replace("-", ":")
    if re.fullmatch(r"[0-9A-F]{12}", candidate):
        candidate = ":".join(candidate[i : i + 2] for i in range(0, 12, 2))
    return candidate if _ADDRESS_RE.match(candidate) else None


def is_valid_pin(value: str) -> bool:
    """Return whether ``value`` looks like a Prana PIN."""
    return bool(_PIN_RE.match(value))
