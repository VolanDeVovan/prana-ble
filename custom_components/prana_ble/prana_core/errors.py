"""Exceptions raised by the Prana client."""

from __future__ import annotations


class PranaError(Exception):
    """Base class for everything this library raises."""


class PranaConnectionError(PranaError):
    """The BLE link could not be established or was lost."""


class PranaDeviceNotFoundError(PranaConnectionError):
    """No Bluetooth adapter or proxy currently hears the unit advertising.

    A Prana stops advertising while a client is connected to it, so this
    means either "out of range" or "another client holds the connection".
    """


class PranaTimeoutError(PranaError):
    """The unit did not answer a state request in time."""


class PranaCommandError(PranaError):
    """Commands were delivered but the unit's state never showed the result."""


class PranaDisabledError(PranaError):
    """The connection has been switched off by the user."""
