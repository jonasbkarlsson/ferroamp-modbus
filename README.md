# Ferroamp Modbus — Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/release/danielolsson100/ferroamp-modbus.svg)](https://github.com/danielolsson100/ferroamp-modbus/releases)
[![License](https://img.shields.io/github/license/danielolsson100/ferroamp-modbus.svg)](LICENSE)

A Home Assistant custom integration for the **Ferroamp Energy Hub** using Modbus TCP. Provides real-time monitoring of solar production, battery state, grid power, and control of battery mode and grid import/export limits.

> **Prerequisite:** Modbus TCP must be enabled on your Ferroamp Energy Hub. If it is not, contact [Ferroamp support](https://support.ferroamp.com/sv-SE/support/tickets/new) to have it activated.
>
> **Prerequisite:** The system's Operation Settings in portal.ferroamp.com must be set to "PEAK SHAVING".
>
> **Security note:** Modbus TCP communicates without authentication, so do not expose the Ferroamp Energy Hub directly to the Internet without a proper firewall in place.

> **Disclaimer:** This integration can affect your energy system and network. Only use it if you understand what you are doing; if you are unsure, do not continue and do not hold the author responsible for unintended consequences.

---

## Features

- **Sensors** — solar power, battery state of charge, grid power, inverter data, energy totals, and more
- **Binary sensors** — import/export limit active states
- **Switches** — enable/disable the grid import and export limits with a single toggle
- **Number controls** — set grid import and export thresholds (W) and a peak shaving target (W)
- **Mode select** — pick one of seven Energy Hub operating modes; the integration sets both thresholds for you
- **Two poll intervals** — fast (5 s) for control registers, standard (30 s) for all others
- **Config flow** — set up entirely from the Home Assistant UI, no YAML required

---

## Installation

### Via HACS (recommended)

1. Open **HACS** in Home Assistant
2. Go to **Integrations** → click the three-dot menu → **Custom repositories**
3. Add `danielolsson100/ferroamp-modbus` with category **Integration**
4. Search for **Ferroamp Modbus** and click **Download**
5. Restart Home Assistant

### Manual

1. Copy the `custom_components/ferroamp_modbus/` folder into your HA `config/custom_components/` directory
2. Restart Home Assistant

---

## Configuration

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **Ferroamp Modbus**
3. Enter the **IP address** and **port** (default: `502`) of your Ferroamp Energy Hub
4. Click **Submit**

---

## Entities

### Sensors

| Entity | Unit | Description |
|--------|------|-------------|
| Solar Power | kW | Total DC solar input power |
| Energy Produced | kWh | Lifetime solar energy produced |
| Battery Power | kW | Battery charge (+) / discharge (−) power |
| State of Charge | % | Battery state of charge |
| State of Health | % | Battery state of health |
| Rated Capacity | kWh | Battery rated energy capacity |
| Grid Active Power | kW | Grid import (+) / export (−) power |
| Inverter Active Power | kW | Inverter AC output power |
| Grid Voltage L1/L2/L3 | V | Per-phase grid voltage |
| Grid Frequency | Hz | Grid frequency |
| Energy Imported From Grid | kWh | Lifetime grid import energy |
| Energy Exported To Grid | kWh | Lifetime grid export energy |
| Energy From Battery | kWh | Lifetime energy discharged from battery |
| Energy To Battery | kWh | Lifetime energy charged to battery |
| Battery Mode System Value | — | Active battery operating mode |
| Battery Power Reference | kW | Active battery power setpoint |
| Import Threshold System Value | W | Active grid import limit |
| Export Threshold System Value | W | Active grid export limit |
| Running / Idle / Faulty Batteries | — | Battery unit status counts |
| Running / Idle / Faulty SSOs | — | Solar string optimizer status counts |

### Binary Sensors

| Entity | Description |
|--------|-------------|
| Limit Import Active | Whether a grid import limit is currently enforced |
| Limit Export Active | Whether a grid export limit is currently enforced |

### Switches

| Entity | Description |
|--------|-------------|
| Limit Import | Allows Energy Hub to reduce power of controlled consumers in order to maintain Import Threshold |
| Limit Export | Allows Energy Hub to reduce power of controlled producers in order to maintain Export Threshold |

> **Tip:** Use the switches for quick on/off control of the limits. The Number controls above still let you set the exact threshold values independently.

### Number Controls

| Entity | Unit | Range | Description |
|--------|------|-------|-------------|
| Import Threshold | W | Configurable to match house fuse | Set the grid import power limit |
| Export Threshold | W | Configurable to match house fuse | Set the grid export power limit |
| Peak Shaving Target | W | `0` – Maximum grid limit (default: Maximum grid limit) | Caps the positive import/export thresholds used by the Mode select |
| Grid Power Setpoint | W | `-MIN` – `MAX` (default: `0`) | Signed grid power target used by the Grid Power Setpoint mode |

> **Import/Export Guardrail:** The **Import value must always be equal to or greater than the Export value**. This constraint is enforced in the configuration UI — if you enter an Import value lower than the Export value, the form will show an error and prevent saving. Ensure both thresholds are set consistently when using automations.

### Mode Select

The **Energy Hub Mode** select exposes the below modes, where `MAX` is the **Maximum grid limit** configured for the integration (default `12000 W`), capped by the **Peak Shaving Target** (so `MAX` effectively becomes `min(Maximum grid limit, Peak Shaving Target)`), and `MIN` is the absolute value of the **Minimum grid limit** (default `12000 W`):

| Mode | Export threshold | Import threshold | Behaviour |
|------|------------------|------------------|-----------|
| Zero Grid Exchange | `0` | `0` | *Aim for 0 W exchange* — preferred range is the single point 0 W: import is "too high" so the battery discharges to cover it, export is "too low" so the battery charges to absorb it. Best effort only — if the battery is power-limited, empty or full, grid exchange drifts outside the point. |
| Grid Power Setpoint | `SETPOINT` | `SETPOINT` | *Hold grid power at the setpoint* — preferred range is the signed **Grid Power Setpoint**: import above the setpoint discharges the battery, below it charges the battery. `SETPOINT = 0` behaves like Zero Grid Exchange. Best effort only. |
| Max Import | `MAX` | `MAX` | *Bring power in, charge the battery* — preferred range sits at the maximum allowed import `+MAX`: import below `+MAX` charges the battery from the grid, while import above `+MAX` is corrected by discharging the battery and, if Limit Import is active, by curtailing consumers. If the battery is full or the load is small, the preferred import is simply not reached. |
| Max Export | `-MIN` | `-MIN` | *Push power out, discharge the battery* — preferred range sits at the maximum allowed export `-MIN`: export short of `-MIN` discharges the battery to the grid, while export beyond `-MIN` is corrected by charging the battery and, if Limit Export is active, by curtailing producers. If the battery is empty or power-limited, the preferred export is not reached. |
| Wide Band | `-MIN` | `MAX` | *Stay idle until the fuse is threatened* — preferred range is the widest possible band `[-MIN .. +MAX]`: the battery stays idle while grid exchange stays inside it; above `+MAX` it discharges (then consumers are curtailed if Limit Import is active), below `-MIN` it charges (then producers are curtailed if Limit Export is active). If the battery has power and headroom it can correct the excursion; if it cannot, the active limit is the next line of defence. |
| Avoid Export | `0` | `MAX` | *Keep surplus local, import still allowed* — preferred range is `[0 .. +MAX]`: export falls below the range so the battery charges to absorb it, and if it cannot and Limit Export is active, controlled producers are curtailed. Import up to `+MAX` sits inside the range and needs no action. Export is minimised, not forbidden. |
| Avoid Import | `-MIN` | `0` | *Run on stored/solar power, export still allowed* — preferred range is `[-MIN .. 0]`: import rises above the range so the battery discharges to cover it, and if it cannot and Limit Import is active, controlled consumers are curtailed. Export up to `-MIN` sits inside the range. Import is minimised, not forbidden. |

> **Best effort only.** Every mode describes the *preferred* grid-import range. The
> achievable range is limited by battery power and by state of charge — a full battery
> cannot charge, an empty one cannot discharge — and an active Limit Import / Limit
> Export may itself lack the margin to bring grid exchange back inside the range. In
> those cases grid exchange can leave the preferred range; selecting a mode does not
> guarantee it.

Selecting a mode updates **both** the Import Threshold and the Export Threshold.

> The **Peak Shaving Target** only caps *positive* thresholds — negative thresholds (`-MIN`) and the standalone Import/Export Threshold number entities are unaffected. Changing the target while a mode is active immediately re-writes the mode's thresholds using the new limit.

> The select's current option is **derived** from the live Import/Export Threshold System Value registers. If the thresholds do not match any of the modes (for example after setting a custom threshold with the number controls), the select shows *unknown* until a mode is selected.

The select is named **Mode** under the Ferroamp Energy Hub device
(`select.ferroamp_energy_hub_mode`). When calling `select.select_option` from an
automation, use the option keys:

```yaml
action: select.select_option
target:
  entity_id: select.ferroamp_energy_hub_mode
data:
  option: max_import  # zero_grid_exchange | grid_power_setpoint | max_import |
                      # max_export | wide_band | avoid_export | avoid_import
```

### Example Use Cases

1. Charging the EV while protecting the house fuse
   - Set Import = -11000 and Export = 11000
   - This forces the system to use battery energy for peak shaving and avoids blowing the house fuse.
2. Use PV energy or store excess in the battery
   - Set Import = 0 and Export = 0
   - This allows the system to use only local generation and battery storage without drawing or exporting power.
3. High electricity price while the sun is shining
   - Set thresholds to sell excess PV energy and use battery power before importing from the grid.
   - Example: Import = 0, Export = 11000.

### Automation Example

Use a Home Assistant automation to set import/export values with the number entities:

> **Control note:** Do not mix Modbus and MQTT for battery control — that is the way to the dark side. Prefer MQTT only for sensor data and use Modbus for battery control.

```yaml
alias: Set Ferroamp Import/Export Thresholds
description: Set import/export thresholds for battery and PV control
trigger:
  - platform: time
    at: '18:00:00'
condition: []
action:
  - action: number.set_value
    target:
      entity_id: number.ferroamp_energy_hub_import_threshold
    data:
      value: -11000
  - action: number.set_value
    target:
      entity_id: number.ferroamp_energy_hub_export_threshold
    data:
      value: 11000
mode: single
```

---

## Changelog

### 0.1.0
- Added **Limit Import** and **Limit Export** switches for easier one-tap control of import/export limiting
- Fixed a bug introduced in 0.0.5 where the import/export threshold controls failed on a clean Home Assistant installation (coordinators were missing their register-list initialisation — a classic "works on my computer" mistake)

---

## Requirements

- Home Assistant 2024.1 or newer
- Ferroamp Energy Hub with **Modbus TCP enabled**
- Network access from HA to the Energy Hub on TCP port 502

---

## Contributing

Issues and pull requests are welcome at [github.com/danielolsson100/ferroamp-modbus](https://github.com/danielolsson100/ferroamp-modbus/issues).
