# Prana BLE for Home Assistant

Control [Prana](https://prana.ua) recuperators (decentralised heat-recovery
ventilators: 150, 200G, 200C and relatives) from Home Assistant over
Bluetooth Low Energy. No cloud, no Wi-Fi module needed, and built for units
that sit at the edge of Bluetooth range.

> **Status: 0.1, untested on hardware by the author at release time.** The
> protocol layer is re-implemented from six existing open-source projects and
> is covered by tests against a simulated unit, but this code had not yet
> talked to a real Prana when it was tagged. See
> [what is verified](#how-sure-is-the-protocol) and please open an issue with
> a diagnostics download if something does not match your unit.

## What you get

One device per unit, with everything the official app's *Control* tab offers
that the protocol is known to support:

| Entity | Type | What it does |
|---|---|---|
| *(device name)* | `fan` | Power, overall speed, and the operating mode as presets: **Manual**, **Auto**, **Auto+**, **Night**, **Boost** |
| Air flow | `select` | Which flows run: supply and exhaust, supply only, exhaust only (the app's direction button) |
| Synchronise air flows | `switch` | The app's lock: on = one speed for both flows, off = separate control |
| Supply speed / Exhaust speed | `number` | Separate speeds. Setting one switches synchronisation off and enables that flow |
| Heating | `switch` | Mini heater |
| Winter mode | `switch` | Anti-freeze mode |
| Defrosting | `binary_sensor` | On while the unit is defrosting its heat exchanger in winter mode |
| Display | `select` | What the unit's own screen shows (fan speed, temperatures, CO₂, VOC, humidity, efficiency, pressure, date, time) |
| Display brightness | `number` | 1–6 |
| Bluetooth connection | `switch` | Off = Home Assistant lets go of the unit so the phone app can connect |
| Connection status | `sensor` (diagnostic) | Connected / Disconnected / Connecting / Not advertising / Connection failed / Released |
| Bluetooth signal | `sensor` (diagnostic) | RSSI of the unit's last advertisement |
| Synchronise clock | `button` (disabled by default) | Sets the unit's clock from Home Assistant |
| Temperatures, humidity, CO₂, VOC, pressure | `sensor` | Created **only if your unit reports them**. Units without a sensor board get none |

How the fan entity behaves:

- Setting a speed leaves Auto/Auto+ and sets the synchronised speed, or, in
  separate mode, the speed of every flow that is running.
- In Auto modes and in separate mode the fan shows the faster running flow.
- Choosing **Manual** leaves whichever mode is active.

Not available: the **sleep timer**. Nobody has documented its command yet; an
automation that turns the fan off after a delay does the same job.

## Install

### HACS

1. HACS → ⋮ → *Custom repositories* → add
   `https://github.com/VolanDeVovan/prana-ble`, type *Integration*.
2. Install **Prana BLE**, restart Home Assistant.

### NixOS

The integration has no Python dependencies beyond what Home Assistant's own
Bluetooth integration brings, so it builds with `buildHomeAssistantComponent`
as is:

```nix
services.home-assistant = {
  extraComponents = [ "bluetooth" ];
  customComponents = [
    (pkgs.buildHomeAssistantComponent rec {
      owner = "VolanDeVovan";
      domain = "prana_ble";
      version = "0.1.0";
      src = pkgs.fetchFromGitHub {
        inherit owner;
        repo = "prana-ble";
        tag = "v${version}";
        hash = lib.fakeHash; # replace with the hash Nix reports
      };
    })
  ];
};
```

or, with this repository as a flake input, `(pkgs.callPackage
"${inputs.prana-ble}/package.nix" { })`.

### Manual

Copy `custom_components/prana_ble` into your configuration's
`custom_components` directory and restart.

> The domain is `prana_ble`. It can be installed next to
> [catdogmaus/Prana](https://github.com/catdogmaus/Prana) (`prana`), but not
> next to [dmamelin/ha_prana_ble](https://github.com/dmamelin/ha_prana_ble),
> which uses the same domain. Either way, only one integration can hold a
> unit's Bluetooth connection at a time.

## Set up

Close the Prana phone app first: a unit that is connected to a phone does not
advertise and cannot be found.

Units in range show up under *Settings → Devices & services* as discovered.
Otherwise use *Add integration → Prana BLE* and pick the unit or type its MAC
address. The name defaults to the one the unit advertises and can be changed
in the dialog. The PIN field takes the unit's Bluetooth PIN (`0000` unless
changed); see [the note on the PIN](#how-sure-is-the-protocol).

Setup does not wait for a connection. The entities appear at once and become
available when the first state has been read.

### Options

| Option | Default | Meaning |
|---|---|---|
| Poll interval | 60 s | How often the state is read |
| Disconnect when idle for | 0 (never) | 0 keeps the connection open. Anything else releases the unit after that many idle seconds, so the phone app can get in between polls |
| Mark unavailable after | 300 s | How long the last state stays valid while polls fail |
| Attempts per command | 3 | Reconnect-and-retry budget for a command before an error is shown |
| Number of fan speeds | 10 | Highest speed your model has |

## Weak signal

This integration was written for a unit at about −77 dBm, where connections
fail to establish and drop while open. What it does about that:

- **Home Assistant's Bluetooth stack end to end.** The device is looked up
  with `bluetooth.async_ble_device_from_address` before every connection and
  connected with `bleak-retry-connector`, so whichever adapter or
  **ESPHome Bluetooth proxy** hears the unit best is used, automatically and
  with no configuration here. Adding a proxy near a far-away unit is the
  single most effective fix.
- **A standing connection by default.** Establishing the link is the step
  that fails at long range; an open one mostly survives. The price is that
  the phone app is locked out until you flip *Bluetooth connection* off or
  set an idle timeout.
- **Every operation retries.** Connect (three tries inside
  `bleak-retry-connector`), then the whole operation up to three times with
  exponential backoff and jitter. A lost state notification is re-requested
  on the same link before a reconnect is considered.
- **Commands are goals, not button presses.** Most Prana commands are
  relative ("speed up"). A command is planned from a state read on the
  current connection, sent, and checked against a second read; after a drop
  it is re-planned from scratch, never blindly replayed. Where the firmware
  has absolute commands they are preferred, because they are safe to repeat.
- **One thing at a time.** All traffic to a unit goes through one queue.
  Dragging a slider sends only the last value.
- **Optimistic UI.** Entities show the requested value immediately and settle
  on what the unit reports. If the command fails you get an error and the
  real state back.
- **Availability does not flap.** A missed poll keeps the last state;
  entities only turn unavailable after *Mark unavailable after* seconds
  without any successful read. The *Connection status* sensor stays available
  throughout and says what is wrong.
- **Nothing blocks.** Setup returns before the first connection, polls make a
  single attempt so they never hold up a command for long, and all I/O is
  async.

## Troubleshooting

**"Not advertising" / entities unavailable.** The unit is out of range *or
another Bluetooth client is connected to it*. A Prana accepts one client and
goes silent while it has one, so from Home Assistant the two cases look the
same. Close the Prana app on every phone (swipe it away; a backgrounded app
can keep the link), then wait a minute.

**The phone app cannot connect.** Home Assistant holds the connection. Turn
off the unit's *Bluetooth connection* switch, use the app, close the app,
turn the switch back on. To have this happen by itself, set *Disconnect when
idle for* to something like 20 s.

**"Connection failed" over and over.** The unit advertises but the link will
not come up: classic weak signal. Check *Bluetooth signal*; below about
−80 dBm expect trouble. Move the adapter, or put an ESPHome Bluetooth proxy
closer to the unit.

**"The command reached the Prana unit, but its state did not change."** The
link is fine; the unit ignored or misunderstood the command. That is a
protocol gap for your firmware: please open an issue with a diagnostics
download.

**Logs.**

```yaml
logger:
  logs:
    custom_components.prana_ble: debug
```

Every state packet is logged as hex, along with each command round and each
retry. *Device page → ⋮ → Download diagnostics* gives the same raw packet
plus connection counters.

## How sure is the protocol

[PROTOCOL.md](PROTOCOL.md) lists every byte this integration uses with file
and line references to the implementations it was learned from, and marks
what is inferred. In short:

- **Well established** (three to five independent implementations): framing,
  state request, power, speed up/down for both flows and each flow, flow
  on/off, flow lock, heating, winter mode, the auto button, brightness
  cycling, and the corresponding state bytes.
- **Two implementations:** direct speed commands, the screen left/right
  commands, the screen-item state byte.
- **One implementation:** direct Auto/Auto+, direct brightness, direct screen
  selection, the boost state byte, the clock frame. All of these are checked
  against the unit's next state report and, where an older equivalent exists,
  replaced by it automatically when the unit does not follow.
- **From the official app (decompiled Prana Online 4.0.12):** power toggle,
  leaving Night/Boost by a speed change, the clock frame, sensor presence and
  sign bits, defrost state, screen codes. See `PROTOCOL.md`.
- **Inferred:** units of VOC and pressure.
- **Unknown:** sleep timer.
- **Auto needs sensors.** Units without a CO₂/VOC sensor board ignore
  Auto/Auto+ (observed on two units); the presets are still offered.
- **The PIN is not sent.** The official app does not send it either: it is
  encoded in the advertised name and only checked in the app's UI.

## Credits

The protocol knowledge comes entirely from these projects. No code was copied
from them; their licences are noted for reference.

- [catdogmaus/Prana](https://github.com/catdogmaus/Prana) (Apache-2.0)
- [dmamelin/ha_prana_ble](https://github.com/dmamelin/ha_prana_ble) (Apache-2.0)
- [voed/esphome_prana_ble](https://github.com/voed/esphome_prana_ble)
- [corvis/prana_rc](https://github.com/corvis/prana_rc) and
  [corvis/homeassistant_prana](https://github.com/corvis/homeassistant_prana) (GPL-3.0)
- [alextud/ha-prana](https://github.com/alextud/ha-prana) and
  [alextud/prana-ios-app](https://github.com/alextud/prana-ios-app)

Not affiliated with Prana.

## Design choices

- **Custom integration, config flow, one device per unit**: the shape Home
  Assistant expects, installable through HACS and Nix alike.
- **Protocol separated from Home Assistant.**
  `custom_components/prana_ble/prana_core/` imports nothing from Home
  Assistant: packet encoding/decoding, the goal planner and the connection
  manager are plain asyncio and are tested against a simulated unit.
- **No third-party dependencies.** `bleak`, `bleak-retry-connector` and
  `habluetooth` ship with Home Assistant's Bluetooth integration; the
  manifest's `requirements` is empty.
- **Polling coordinator** rather than push: the unit only reports state when
  asked.

## Development

```sh
nix develop -c pytest        # protocol, client and Home Assistant tests
nix develop -c ruff check .
nix build                    # the buildHomeAssistantComponent package
```

See [AGENTS.md](AGENTS.md) for the layout and how to add a command.

## Licence

MIT
