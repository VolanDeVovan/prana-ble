# prana-ble

Home Assistant custom integration (domain `prana_ble`) for Prana recuperators
over Bluetooth LE. Read `README.md` for what it does and `PROTOCOL.md` for
the wire protocol and its provenance.

## Layout

```
custom_components/prana_ble/
  prana_core/          pure Python, NO homeassistant imports
    protocol.py        frames, command bytes, state parsing, chunk reassembly
    goals.py           user operations as plan/done/optimistic triples
    client.py          BLE link owner: connect, retry, queue, verify
    errors.py          exception hierarchy
  coordinator.py       DataUpdateCoordinator: polling, availability grace,
                       optimistic overlay, error translation
  config_flow.py       Bluetooth discovery, manual MAC, options
  entity.py            base entity (device info, availability)
  fan.py switch.py select.py number.py sensor.py button.py
  diagnostics.py
  translations/        en.json, uk.json (keep both in sync)
  manifest.json icons.json
tests/
  fakes.py             FakeUnit (simulated Prana), FakeBleClient, FakeLink
  test_protocol.py test_goals.py test_client.py     no Home Assistant needed
  ha/                  config flow and end-to-end tests in the HA test harness
package.nix flake.nix  Nix package (buildHomeAssistantComponent) and dev shell
PROTOCOL.md            every byte, with sources; update it with the code
```

## Rules that hold the design together

1. **`prana_core` never imports `homeassistant`.** It gets the BLE device
   through a callback and the connect function as a parameter. This is what
   keeps it unit-testable and what the tests' fake unit plugs into.
2. **No new runtime dependencies.** `manifest.json` `requirements` stays
   empty; only `bleak` and `bleak-retry-connector` (shipped with Home
   Assistant's Bluetooth integration) may be imported. The Nix build must
   keep working with no extra packages.
3. **All BLE access goes through Home Assistant's Bluetooth stack**:
   `bluetooth.async_ble_device_from_address(..., connectable=True)` on every
   connect and `bleak_retry_connector.establish_connection`. Never construct
   a `BleakClient` or scanner directly: that would bypass ESPHome Bluetooth
   proxies.
4. **Every protocol fact has a source.** A new command byte or state offset
   needs a row in `PROTOCOL.md` citing repository, commit, file and line, or
   an explicit "inferred" / "captured from device (how)" note.
5. **Never replay relative commands.** Anything sent to the unit is planned
   from a state read on the current connection (see `PranaClient._pursue`).
   Do not add code paths that write commands computed from cached state.
6. **Do not send a possibly-toggling command twice on an unconfirmed
   reading.** If the state byte that confirms a command has fewer than two
   sources, make the goal `strict=False`.
7. **No hard-coded device or room names.** The advertised name is only the
   default entry title.
8. User-facing strings live in `translations/`; exceptions shown in the UI
   use `HomeAssistantError(translation_domain=..., translation_key=...)`.

## How to add a command

Example: the sleep timer, once its bytes are known.

1. `PROTOCOL.md`: add the command and any state offset, with the source.
2. `prana_core/protocol.py`: add the byte to `Command` (or a frame builder),
   add the field to `PranaState` and decode it in `parse_state`.
3. `prana_core/goals.py`: add a `set_…()` factory returning a `Goal`:
   - `plan(state, ctx)` returns the command bytes for *this* round, computed
     from `state`; return `[]` when nothing is needed. `ctx.direct` says
     whether to use an absolute command, `ctx.round` counts retries.
   - `done(state)` says whether a fresh state shows the target.
   - `optimistic(state)` returns the expected state (`dataclasses.replace`).
   - set `direct_family` if it has an absolute variant with a relative
     fallback, and `strict=False` per rule 6.
4. `tests/fakes.py`: teach `FakeUnit.handle` the command and `packet()` the
   field.
5. Tests: planning in `tests/test_goals.py` (include a `converge` case),
   decoding in `tests/test_protocol.py`.
6. Expose it: add a description to the matching platform file (`switch.py`,
   `number.py`, `select.py`) or a preset in `fan.py`; add names to **both**
   translation files and an icon to `icons.json`.
7. Add an assertion to `tests/ha/test_integration.py`.

A command with no readable effect (like the clock) is sent with
`coordinator.async_send_frame` instead of a goal; see `button.py`.

## Tests and checks

```sh
nix develop -c pytest                 # everything
nix develop -c pytest tests/test_client.py   # no Home Assistant involved
nix develop -c ruff check . && nix develop -c ruff format --check .
nix build                              # buildHomeAssistantComponent package
```

The dev shell is the Python environment of nixpkgs' `home-assistant`, so the
tests run against the same library versions Home Assistant uses. Do not
`pip install` anything.

Things the Home Assistant test harness will trip over:

- Lingering timers fail the test: call `client.async_stop()` in client tests
  that enable `idle_disconnect`.
- State age uses `time.monotonic()`; tests that advance time need the
  `freezer` fixture, requested **before** fixtures that read state.
- `prana_core` is importable two ways (`prana_core` via `tests/conftest.py`,
  and `custom_components.prana_ble.prana_core`). They are different module
  objects: in `tests/ha/` import through `custom_components…`.

Never test against a real unit from an agent session unless the user asks:
a unit accepts one BLE client, and connecting steals it from Home Assistant.

## Releasing

Bump `version` in `manifest.json` and `package.nix`, commit, tag `vX.Y.Z`,
push the tag. HACS picks up tags.
