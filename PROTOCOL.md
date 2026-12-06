# Prana BLE protocol

What this integration knows about the protocol, and where each fact comes
from. Nothing here was captured from a device by this project: every byte is
taken from one or more existing open-source implementations, read at the
commits listed below. "Sources" counts independent implementations that
agree; a fact with one source should be treated as likely but unproven, and
anything marked **inferred** is this project's own guess.

The code that implements this file is
`custom_components/prana_ble/prana_core/protocol.py`.

## Sources

| Tag | Repository | Commit | Licence | Files |
|---|---|---|---|---|
| CDM | [catdogmaus/Prana](https://github.com/catdogmaus/Prana) | `01cea30` | Apache-2.0 | `custom_components/prana/api.py`, `const.py` |
| VOED | [voed/esphome_prana_ble](https://github.com/voed/esphome_prana_ble) | `05d90e1` | none stated | `esphome/components/prana_ble/prana_ble_const.h`, `prana_ble_hub.cpp`, `sensor/prana_ble_sensors.cpp` |
| ALEX | [alextud/ha-prana](https://github.com/alextud/ha-prana) | `b48b2db` | none stated | `custom_components/prana/prana.py` |
| IOS | [alextud/prana-ios-app](https://github.com/alextud/prana-ios-app) | `07b4349` | none stated | `prana-bluetooth/Model/Prana.swift` |
| RC | [corvis/prana_rc](https://github.com/corvis/prana_rc) | `eab572e` | GPL-3.0 | `src/prana_rc/service.py` |
| DMA | [dmamelin/ha_prana_ble](https://github.com/dmamelin/ha_prana_ble) | `46e47d2` | Apache-2.0 | `protocol.py`, `const.py` |

No code was copied from any of them; the protocol facts were re-implemented
from scratch. ALEX and IOS share an author and are counted as one source.

## Transport

| Fact | Value | Sources |
|---|---|---|
| GATT service | `0000baba-0000-1000-8000-00805f9b34fb` | CDM `const.py:10`, ALEX `prana.py:19`, RC `service.py:126` |
| Characteristic (write + notify) | `0000cccc-0000-1000-8000-00805f9b34fb` | CDM `const.py:11`, ALEX `prana.py:18`, RC `service.py:127`, DMA `protocol.py:12` |
| Writes are "with response" | | CDM `api.py:236`, VOED `prana_ble_hub.cpp:380`, DMA `coordinator.py:201`, IOS `Prana.swift:44` |
| Advertised local name | `PRNAQaq<name>`, also `PRNBYav<name>`, `PRANA…` | RC `service.py:34`, DMA `const.py:17`, CDM `manifest.json` |
| Advertised service UUID `000000ee-…` | not used here for discovery (too generic) | DMA `const.py:16` only |
| One BLE client at a time | the unit stops advertising while connected | observed by the user of this project with the official app; DMA `README.md` ("no other app is paired") |

### Authentication: none known

**No implementation sends a PIN or performs any login.** CDM stores a
password and defines `PRANA_CMD_AUTH` (`const.py:26`) but never uses either.
All six talk to the unit immediately after subscribing to notifications. The
integration therefore stores the PIN from the config flow but does not send
it. If a firmware turns out to require it, the place to add it is
`PranaClient._start_session`, which runs after every (re)connect.

## Frames

All frames start with the magic `BE EF`.

| Frame | Bytes | Sources |
|---|---|---|
| Command | `BE EF 04 <cmd>` | CDM `api.py:28`, VOED `prana_ble_const.h:30-42`, ALEX `prana.py:23-39`, RC `service.py:132-151`, DMA `protocol.py:65-71` |
| State request | `BE EF 05 01 00 00 00 00 5A` | CDM `api.py:25`, VOED `prana_ble_const.h:12`, ALEX `prana.py:21`, RC `service.py:149`, DMA `protocol.py:62` |
| Set clock | `BE EF 0C 01 <sec> <yy> <mon> <day> <hour> <min>` | CDM `api.py:30-43` **only** |
| Device details request | `BE EF 05 02 00 00 00 00 5A` | ALEX `prana.py:22`, RC `service.py:150`; nobody parses the answer, not used here |

The state arrives as notifications on the same characteristic. With the
default MTU it is split into 20-byte chunks; CDM (`api.py:104-119`) and DMA
(`coordinator.py:132-157`) both reassemble by starting at a chunk that begins
with the magic. This project does the same and treats the packet as complete
at 100 bytes, the highest offset it reads being 99 (DMA `coordinator.py:30`
uses the same threshold). The one real packet available (VOED
`prana_ble_hub.cpp:536`) is 137 bytes long; it is the fixture
`tests/fakes.py:SAMPLE_STATE`.

## Commands

### Relative ("button press") commands

| Cmd | Meaning | Sources |
|---|---|---|
| `01` | power off | CDM `const.py:16`, VOED `prana_ble_const.h:72`, ALEX `prana.py:23`, RC `service.py:148` |
| `02` | brightness: next level, cycling 1→6→1 | CDM `const.py:18` + `api.py:445-448`, VOED `:73` + `prana_ble_hub.cpp:268-271`, ALEX `prana.py:24`, RC `service.py:151,285-291` |
| `05` | toggle heating | CDM `const.py:19`, VOED `:74`, ALEX `prana.py:25`, RC `service.py:135`, DMA `protocol.py:109` |
| `06` | night mode | VOED `:75`, ALEX `prana.py:26`, RC `service.py:133`, DMA `protocol.py:114` |
| `07` | boost / maximum speed | VOED `:76`, ALEX `prana.py:27`, RC `service.py:132`, DMA `protocol.py:115` |
| `09` | toggle flow lock (supply and exhaust synchronised) | CDM `const.py:20`, VOED `:77`, ALEX `prana.py:29`, RC `service.py:134`, DMA `protocol.py:107` |
| `0A` | power on (see note) | CDM `const.py:17`, VOED `:83`, ALEX `prana.py:30` |
| `0B` / `0C` | both flows: speed down / up | CDM `api.py:325`, VOED `:84-85`, ALEX `prana.py:31-32`, RC `service.py:138-139` |
| `0D` | toggle supply flow on/off | VOED `:88`, ALEX `prana.py:33`, RC `service.py:145`, DMA `protocol.py:100` |
| `0E` / `0F` | supply: speed up / down | CDM `api.py:319`, VOED `:86-87`, ALEX `prana.py:34-35`, RC `service.py:140-141` |
| `10` | toggle exhaust flow on/off | VOED `:78`, ALEX `prana.py:28`, RC `service.py:146`, DMA `protocol.py:101` |
| `11` / `12` | exhaust: speed up / down | CDM `api.py:322`, VOED `:79-80`, ALEX `prana.py:36-37`, RC `service.py:142-143` |
| `16` | toggle winter mode | CDM `const.py:21`, VOED `:81`, ALEX `prana.py:38`, RC `service.py:136`, DMA `protocol.py:108` |
| `18` | auto button: manual → auto → auto+ → manual | CDM `const.py:22` + `api.py:253-257,370-375`, VOED `:82` + `prana_ble_hub.cpp:143-158`, ALEX `prana.py:39` |
| `19` / `1A` | screen: previous / next item | CDM `const.py:23-24`, VOED `:89-90` + `prana_ble_hub.cpp:282-320` |

Notes:

- **`0A`**: three sources call it "power on"; DMA `protocol.py:96` uses it as
  a *toggle* ("`TOGGLE = PranaSetCommand(0x0A)  # 1?`"). The integration only
  sends `0A` to a unit that reports itself off, which is correct under both
  readings.
- **`06`, `07`**: whether a second press leaves night/boost is **inferred**.
  The integration sends each at most once per request and never repeats it
  on an unconfirmed reading.
- The screen carousel has 11 positions and skips position 8 (VOED
  `prana_ble_const.h:56-69`, `prana_ble_hub.cpp:295-312`; CDM
  `api.py:273-283`).

### Direct ("absolute") commands

Newer firmware only (VOED `prana_ble_const.h:14`: "Only new devices"). DMA
tested them on a Prana 150 with firmware 3.2.18.

| Cmd | Meaning | Sources |
|---|---|---|
| `1F`…`28` | supply speed 1…10 | VOED `prana_ble_const.h:16-18`, DMA `protocol.py:103` |
| `29`…`32` | exhaust speed 1…10 | VOED `:21-23`, DMA `protocol.py:104` |
| `33`…`3C` | both flows speed 1…10 | VOED `:26-28`, DMA `protocol.py:105` |
| `43` / `44` | auto / auto+ | DMA `protocol.py:112-113` **only** |
| `5B`…`61` | screen: indoor temp, outdoor temp, CO₂, VOC, humidity, efficiency, pressure | DMA `protocol.py:85-91` **only** |
| `62` / `63` / `64` | screen: fan / date / time | DMA `protocol.py:84,92-93` **only** |
| `6F`…`74` | brightness 1…6 (`6E` + level) | DMA `protocol.py:81` **only** |

Because several of these have a single source, the integration verifies
every one against the next state read and falls back to the relative
commands when the state does not follow (see `PranaClient._rounds_for`).

## State packet

Offsets into the reassembled packet. Booleans are `0`/`1`.

| Offset | Field | Encoding | Sources |
|---|---|---|---|
| 0–1 | magic | `BE EF` | all |
| 2 | opcode echo | `05` | CDM `api.py:117-118` |
| 10 | power | bool | CDM `api.py:125`, VOED `prana_ble_const.h:138`, ALEX `prana.py:78`, RC `service.py:338`, DMA `protocol.py:15` |
| 12 | brightness | one-hot: `01 02 04 08 10 20` = 1…6 | CDM `api.py:127-130`, VOED `:140` + `prana_ble_hub.cpp:260`, RC `service.py:331`, DMA `protocol.py:19,180-181` |
| 14 | heating | bool | CDM `api.py:134`, VOED `:142`, ALEX `prana.py:79`, RC `service.py:339`, DMA `protocol.py:20` |
| 16 | night mode | bool | VOED `:144`, ALEX `prana.py:76`, RC `service.py:336`, DMA `protocol.py:22` |
| 18 | boost | bool | DMA `protocol.py:23` **only** |
| 20 | auto mode | `0` manual, `1` auto, `2` auto+ | CDM `api.py:136-144`, VOED `:147` + `:50-54`, DMA `protocol.py:24,158-161`; ALEX `prana.py:75` and RC `service.py:335` read it as a bool |
| 22 | flows locked | bool | CDM `api.py:146`, VOED `:149`, ALEX `prana.py:77`, RC `service.py:337`, DMA `protocol.py:26` |
| 26 | locked speed | level × 10 | CDM `api.py:147`, VOED `:151`, ALEX `prana.py:72`, RC `service.py:332`, DMA `protocol.py:27` |
| 28 | supply flow enabled | bool | VOED `:153`, ALEX `prana.py:81`, RC `service.py:341`, DMA `protocol.py:16` |
| 30 | supply speed | level × 10 | CDM `api.py:148`, VOED `:155`, ALEX `prana.py:73`, RC `service.py:333`, DMA `protocol.py:28` |
| 32 | exhaust flow enabled | bool | VOED `:157`, ALEX `prana.py:82`, RC `service.py:342`, DMA `protocol.py:17` |
| 34 | exhaust speed | level × 10 | CDM `api.py:149`, VOED `:159`, ALEX `prana.py:74`, RC `service.py:334`, DMA `protocol.py:29` |
| 42 | winter mode | bool | CDM `api.py:150`, VOED `:162`, ALEX `prana.py:80`, RC `service.py:340`, DMA `protocol.py:31` |
| 48–49 | supply air temperature | BE u16 `& 0x3FFF`, ÷10 °C | CDM `api.py:156`, VOED `:164`, DMA `protocol.py:33` |
| 51–52 | outdoor temperature | same | CDM `api.py:157`, VOED `:166`, RC `service.py:352`, DMA `protocol.py:34` |
| 54–55 | indoor temperature | same | CDM `api.py:158`, VOED `:169`, RC `service.py:353`, DMA `protocol.py:35` |
| 57–58 | exhaust air temperature | same | CDM `api.py:159`, VOED `:172` |
| 60 | humidity | byte − 128, % | CDM `api.py:161`, VOED `prana_ble_sensors.cpp:78`, RC `service.py:345`, DMA `protocol.py:36,186` |
| 61–62 | CO₂ | BE u16 `& 0x3FFF`, ppm | CDM `api.py:164`, VOED `:175` + `prana_ble_sensors.cpp:91`, ALEX `prana.py:66`, RC `service.py:348`, DMA `protocol.py:37` |
| 63–64 | VOC | BE u16 `& 0x3FFF` | ALEX `prana.py:65`, RC `service.py:349`, DMA `protocol.py:38`; CDM `api.py:165` and VOED `prana_ble_sensors.cpp:88` mask with `0x7FFF` |
| 77–78 | pressure | BE u16 `& 0x3FFF` | DMA `protocol.py:39,187`; CDM `api.py:166`, VOED `prana_ble_sensors.cpp:85` and RC `service.py:346` compute `512 + byte[78]`, which is the same number whenever byte 77 is `82` |
| 99 | screen item | 0 fan, 1 indoor temp, 2 outdoor temp, 3 CO₂, 4 VOC, 5 humidity, 6 efficiency, 7 pressure, 9 date, 10 time | VOED `prana_ble_const.h:56-69,185`, DMA `protocol.py:40,83-94`, CDM `api.py:168` + `const.py:38-49` |

Open points and **inferred** behaviour:

- **Which temperature is which.** The sources disagree on names: RC calls 51
  "in" and 54 "out", DMA calls 48 "in" and 54 "out", CDM swapped 48 and 54 in
  a later fix. This project follows the two most recently maintained ones
  (CDM, VOED): 48 supply, 51 outdoor, 54 indoor, 57 exhaust.
- **Screen item 6** is "air quality" in VOED and "efficiency" in CDM and DMA.
- **Sensor presence (inferred).** In the sample packet every sensor word has
  bit 15 set (`80 90`, `82 A9`…) and the one absent sensor (exhaust
  temperature) is `00 00`. The integration treats an all-zero word, or a
  humidity byte ≤ 128, as "no sensor" and only creates a sensor entity once a
  value has been seen. How a unit without a sensor board fills these bytes
  has not been observed.
- **Negative temperatures.** All sources mask with `0x3FFF` and none handles
  a sign. How sub-zero values are encoded is unknown; expect wrong outdoor
  readings below 0 °C until someone captures one.
- **Units (inferred).** VOC is published as ppb and pressure as mmHg (the
  sample decodes to 762, which only makes sense in mmHg).
- **Offset 99 reliability.** CDM (`api.py:168-171`) only trusts it when
  non-zero and otherwise tracks the screen item itself, which suggests that
  some firmware reports 0 there regardless.
- **Unsolicited state.** No source documents the unit pushing state without a
  request. The client accepts such packets if they arrive.
- VOED also reads mains voltage (96) and frequency (97)
  (`prana_ble_const.h:182-183`); single source, not exposed.

## Not known

- **Sleep timer.** Present in the official app; no implementation has the
  command or the state field.
- **Filter timer, scenarios, statistics.** Likewise.
- **PIN / login.** See above.
