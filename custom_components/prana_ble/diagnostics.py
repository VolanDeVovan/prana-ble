"""Diagnostics download for a Prana unit."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_PIN
from .coordinator import PranaConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PranaConfigEntry
) -> dict[str, Any]:
    """Return what is needed to debug the link and the protocol."""
    coordinator = entry.runtime_data
    client = coordinator.client
    state = client.state
    decoded: dict[str, Any] | None = None
    if state is not None:
        decoded = {name: getattr(state, name) for name in state.__slots__ if name != "raw"}
        decoded["auto_mode"] = state.auto_mode.name
        decoded["display"] = state.display.name if state.display is not None else None
    return {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), {CONF_PIN}),
            "options": async_redact_data(dict(entry.options), {CONF_PIN}),
        },
        "connection": {
            "status": client.status.value,
            "enabled": client.enabled,
            "connected": client.is_connected,
            "rssi": coordinator.rssi,
            "state_age_seconds": client.state_age,
            "last_poll_ok": coordinator.last_update_success,
        },
        "stats": asdict(client.stats),
        "state": decoded,
        # The undecoded packet: most of it is still unexplained, so this is
        # what to attach when a value looks wrong.
        "raw_state": state.raw.hex() if state is not None else None,
    }
