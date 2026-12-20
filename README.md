# Intelbras AMT-8000 Home Assistant Integration

Complete Home Assistant integration for the **Intelbras AMT-8000** alarm system via the iSec2 (ISECNet v2) protocol.

## Features

- **Alarm Control Panel** — Main panel with Arm Away, Arm Home (Stay), Arm Night, Disarm, and Panic/Trigger
- **Per-Partition Control** — Individual alarm panels for each enabled partition
- **Zone Sensors** — Binary sensors for every enabled zone (live motion/open), with alarm memory as an attribute
- **Zone Diagnostics** — Tamper and low battery binary sensors per zone
- **System Sensors** — Siren active, system tamper, zones firing
- **Battery Monitoring** — Battery level percentage and status sensors
- **Device Info** — Model name and firmware version
- **Fully Async** — All communication is non-blocking via `asyncio`
- **Reliable polling** — Every reply is length- and checksum-checked; a failed session is retried once, and a single failed poll doesn't make entities unavailable
- **Verified commands** — Arm and disarm check the panel's reply; a refused command raises an error in Home Assistant instead of failing silently
- **HACS Compatible** — Install via HACS custom repository
- **Portuguese-BR Translations** — Localized UI for Brazilian users

## Requirements

- Intelbras AMT-8000 alarm system with Ethernet module
- The alarm must be reachable via TCP on your network (default port: **9009**)
- Remote configuration password (4 or 6 digits)
- Home Assistant 2024.11.0 or newer

## Installation

### Via HACS (Recommended)

1. Open HACS in Home Assistant
2. Go to **Integrations** → **⋮ (menu)** → **Custom repositories**
3. Add this repository URL and select category **Integration**
4. Search for "Intelbras AMT-8000" and install
5. Restart Home Assistant

### Manual Installation

1. Copy the `custom_components/amt8000` folder to your Home Assistant `config/custom_components/` directory
2. Restart Home Assistant

## Configuration

1. Go to **Settings** → **Devices & Services** → **Add Integration**
2. Search for **"Intelbras AMT-8000"**
3. Enter:
   - **Host**: IP address of your AMT-8000
   - **Port**: TCP port (default: 9009)
   - **Password**: Remote configuration password (4 or 6 digits)
   - **Number of zones**: How many zones to monitor (default: 48)
   - **Number of partitions**: How many partition panels to create (default: 4)
   - **Away partitions**: Comma-separated partition numbers for Away mode (`0` = all)
   - **Stay/Home partitions**: Comma-separated partition numbers for Home mode (leave empty to disable)
   - **Night partitions**: Comma-separated partition numbers for Night mode (leave empty to disable)

Everything except host, port and password can be changed later under **Configure** on the integration.

Partitions are numbered 1-16, the same as on the keypad and in the Intelbras apps.

### Partition Configuration Examples

**Simple setup (arm everything):**
- Away: `0`
- Stay: _(empty)_
- Night: _(empty)_

**3-partition setup:**
- Away: `0` (all)
- Stay: `2` (outside sensors only)
- Night: `2,3` (outside sensors + access points)

## Entities Created

| Entity Type | Name | Description |
|---|---|---|
| `alarm_control_panel` | Alarm | Main alarm panel (arm/disarm/trigger) |
| `alarm_control_panel` | Partition N | Per-partition arm/disarm |
| `binary_sensor` | Zone N | On while the zone detects motion or is open. Attribute `alarm_memory` is on after the zone triggered, until its partition is disarmed |
| `binary_sensor` | Zone N Tamper | On while the zone's tamper switch is open |
| `binary_sensor` | Zone N Battery | On when the wireless sensor's battery is low |
| `binary_sensor` | Siren | Siren active status |
| `binary_sensor` | System Tamper | System tamper status |
| `binary_sensor` | Zones Firing | Any zones currently firing |
| `sensor` | Battery Level | System battery percentage |
| `sensor` | Battery Status | Battery status text |
| `sensor` | Model | Alarm model name |
| `sensor` | Firmware Version | Firmware version |

## Protocol Details

This integration communicates with the AMT-8000 via the **iSec2 / ISECNet v2** protocol over TCP. It's the same protocol used by the Intelbras mobile app and monitoring software.

The integration polls the alarm every 15 seconds and opens a fresh TCP connection for each poll or command, one at a time, so it never holds the panel's connection slot. If a session fails it is retried once; entities only become unavailable after three polls in a row fail.

## Upgrading from 1.0.0

1.0.0 read the partitions one position off: its "Partition 1" showed a status byte that isn't a partition, and its "Partition 2" was really partition 1. 1.1.0 migrates the entity registry on first start: the old "Partition 2" entity becomes partition 1, keeping any name or entity ID you gave it; the old "Partition 1" entity is removed, and a new partition 2 entity appears.

1.0.0 also reported every zone battery as low, and kept a zone on for as long as the panel remembered an alarm it triggered.

## Development

```bash
pip install -r requirements_test.txt
ruff format --check . && ruff check . && pytest
```

The tests run the real client against a fake panel that replays status frames captured from an AMT-8000 on firmware 3.2.51.

## Acknowledgments

- [merencia/amt8000-hass-integration](https://github.com/merencia/amt8000-hass-integration) — Original integration
- [caarlos0/homekit-amt8000](https://github.com/caarlos0/homekit-amt8000) — Go HomeKit bridge (protocol reference)
- [elvis-epx/alarme-intelbras](https://github.com/elvis-epx/alarme-intelbras) — Protocol documentation

## Brand images

`custom_components/amt8000/brand/` holds the integration's icon and logo, made from the Intelbras logo ([Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Logotipo_da_Intelbras.svg)). Intelbras is a trademark of Intelbras S.A.; this is a community integration, not affiliated with or endorsed by Intelbras.

## License

MIT License
