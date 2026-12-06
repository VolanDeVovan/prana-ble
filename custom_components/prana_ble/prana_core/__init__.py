"""Prana BLE protocol and client, independent of Home Assistant."""

from . import goals
from .client import ClientConfig, ClientStats, ConnectionStatus, PranaClient
from .errors import (
    PranaCommandError,
    PranaConnectionError,
    PranaDeviceNotFoundError,
    PranaDisabledError,
    PranaError,
    PranaTimeoutError,
)
from .goals import Airflow, Goal, Preset, airflow_of, preset_of
from .protocol import (
    CHARACTERISTIC_UUID,
    MAX_BRIGHTNESS,
    MAX_SPEED,
    MIN_BRIGHTNESS,
    SERVICE_UUID,
    AutoMode,
    DisplayMode,
    Flow,
    PranaState,
    ProtocolError,
    parse_state,
)

__all__ = [
    "CHARACTERISTIC_UUID",
    "MAX_BRIGHTNESS",
    "MAX_SPEED",
    "MIN_BRIGHTNESS",
    "SERVICE_UUID",
    "Airflow",
    "AutoMode",
    "ClientConfig",
    "ClientStats",
    "ConnectionStatus",
    "DisplayMode",
    "Flow",
    "Goal",
    "PranaClient",
    "PranaCommandError",
    "PranaConnectionError",
    "PranaDeviceNotFoundError",
    "PranaDisabledError",
    "PranaError",
    "PranaState",
    "PranaTimeoutError",
    "Preset",
    "ProtocolError",
    "airflow_of",
    "goals",
    "parse_state",
    "preset_of",
]
