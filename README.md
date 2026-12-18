# 🚌 Trias Integration for Home Assistant

[![Marketplace](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)
[![Version](https://img.shields.io/github/v/release/JonasJoKuJonas/homeassistant-trias?style=flat&label=Latest%20Version)](https://github.com/JonasJoKuJonas/homeassistant-trias/releases)
[![Downloads](https://img.shields.io/github/downloads/JonasJoKuJonas/homeassistant-trias/total?style=flat&label=Total%20Downloads)](https://tooomm.github.io/github-release-stats/?username=JonasJoKuJonas&repository=HomeAssistant-trias)
[![Latest Release Date](https://img.shields.io/github/release-date/JonasJoKuJonas/homeassistant-trias?style=flat&label=Latest%20Release)](https://github.com/JonasJoKuJonas/homeassistant-trias/releases)
[![Open Issues](https://img.shields.io/github/issues/JonasJoKuJonas/homeassistant-trias?style=flat&label=Open%20Issues)](https://github.com/JonasJoKuJonas/homeassistant-trias/issues)

---

## ⚡ Key Features

* **Real-time Departure Board:** Live departure times, line details, and delays in minutes
* **Journey & Route Planning:** Query connection details between start and destination stops
* **Dashboard Ready:** Designed to work seamlessly with [Departure Card](https://github.com/BagelBeef/ha-departureCard)

---

## 🗺️ Supported Transit Providers & Regions

This integration works with any public transport authority implementing the **TRIAS (VDV 431)** standard

> **Note on API Keys:** While most providers offer public access, some require a free registration or an API key request via email

| Country / Region | Provider / Authority | Short Code | Status & Registration / Access Link |
| :--- | :--- | :---: | :--- |
| 🇩🇪 **Baden-Württemberg** | NVBW / MobiData BW (Statewide) | **NVBW** | ✅ [MobiData BW TRIAS Dataset](https://mobidata-bw.de/dataset/trias) (via Email) |
| 🇩🇪 **Stuttgart & Region** | Verkehrs- und Tarifverbund Stuttgart | **VVS** | ✅ [VVS TRIAS API Dataset](https://www.opendata-oepnv.de/ht/de/organisation/verkehrsverbuende/vvs/startseite?tx_vrrkit_view%5Baction%5D=details&tx_vrrkit_view%5Bcontroller%5D=View&tx_vrrkit_view%5Bdataset_name%5D=trias-api-vvs) (via Email) |
| 🇩🇪 **Karlsruhe & Region** | Karlsruher Verkehrsverbund | **KVV** | ✅ [KVV Open Data Portal](https://www.kvv.de/fahrplan/fahrplaene/open-data.html) (via Email & Form) |
| 🇩🇪 **Rhein-Neckar** | Verkehrsverbund Rhein-Neckar | **VRN** | ✅ [VRN Open Service TRIAS](https://opendata.vrn.de/datasets/open-service-trias-schnittstelle) (via Email) |
| 🇩🇪 **Rhine-Ruhr / NRW** | Verkehrsverbund Rhein-Ruhr | **VRR** | ✅ [VRR / OpenData NRW Portal](https://www.opendata-oepnv.de/) (via Email) |
| 🇩🇪 **Bremen & Lower Saxony**| Verkehrsverbund Bremen/Niedersachsen | **VBN** | ✅ [VBN Developer Info](https://www.vbn.de/service/entwicklerinfos/open-data-und-open-service) (via Email) |
| 🇩🇪 **Munich & Upper Bavaria**| Münchner Verkehrs- und Tarifverbund | **MVV** | ⏳ [MVV Developer Portal](https://www.mvv-muenchen.de/service-hilfe/mvv-content-fuer-entwickler/) (Coming soon) |
---

## 📥 Installation

For Home Assistant **2026.11 or newer**, install Trias from the built-in [Marketplace](https://www.home-assistant.io/integrations/marketplace/):

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=JonasJoKuJonas&repository=homeassistant-trias&category=integration)

1. Open **Settings → Marketplace** and search for **TRIAS Public Transport**, or use the button above.
2. Open the repository and select **Install**.
3. If setup does not open automatically, go to **Settings → Devices & services → Add integration** and search for **Trias**.
4. Enter a name, the provider's endpoint URL, and its API key if required.

---

## ⚙️ Configuration

Add the integration through the Home Assistant UI:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=trias)

Enter a **name**, the provider's **endpoint URL**, and its **API key** (if required).
Then open **Settings → Devices & services → Trias → Configure** to add and manage sensors.

---

## 🧭 Sensors

| Sensor | What it shows | Configuration |
| :--- | :--- | :--- |
| **Stop** | Next departure as the sensor state; upcoming departures, times, line, destination, platform, and delay as attributes. | Search for and add a stop. Set a global maximum number of departures, or override it for each stop. |
| **Trip** | Next connection's departure time as the sensor state; connections, arrival time, line, interchanges, duration, and delay as attributes. | Search for a start and destination stop. Set global or per-trip limits for interchanges and results. |

### Sensor options

Use **Configure** on the integration to add, edit, or delete stop and trip sensors.

| Option | Applies to | Description |
| :--- | :--- | :--- |
| Maximum results | Stops | Number of departures to fetch. Configure a global default or override it per stop. |
| Maximum interchanges | Trips | Excludes connections with more interchanges. Configure a global default or override it per trip; leave empty to disable the filter. |
| Results to display | Trips | Maximum number of connections included in the sensor attributes. |
| Results to fetch | Trips | Number of connections requested from the API when filtering by interchanges. Must be at least the display limit. Without an interchange filter, the integration fetches the display limit. |

Per-trip result limits inherit the global trip limits unless overridden.

## 🛠️ Actions

### `trias.get_connections`

Fetch departures for one stop sensor or connections for one trip sensor. Returns the requested time window and a `connections` list. Trip connections include `journey_ref` and `operating_day_ref`, which can be used with `trias.get_journey_info`.

| Field | Required | Description |
| :--- | :---: | :--- |
| Target | Yes | Select exactly one Trias stop or trip sensor. |
| `duration` | Yes | Length of the search window, for example `{hours: 1}`. |
| `start_time` | No | Start of the window; defaults to now. |
| `max_results` | No | Maximum results to return; defaults to the sensor's configured limit. |

```yaml
action: trias.get_connections
target:
  entity_id: sensor.<stop_or_trip_sensor>
data:
  duration:
    hours: 1
response_variable: connections
```

### `trias.get_journey_info`

Fetch live details for a trip sensor's first connection, including planned and estimated times, delay, line, progress, and previous/next stops.

| Field | Required | Description |
| :--- | :---: | :--- |
| `trip_sensor` | Yes | Trias trip sensor. Stop sensors are not supported. |
| `journey_ref` and `operating_day_ref` | No | Provide both to query a different journey; otherwise uses the sensor's first connection. |
| `start_stop_point_refs` | No | Template or list of stop references to match alternate start platforms. Defaults to the trip's start stop. |
| `destination_stop_point_refs` | No | Template or list of stop references to match alternate destination platforms. Defaults to the trip's destination stop. |
| `include_stops` | No | Include all previous and onward calls in the response. Defaults to `false`. |
| `use_estimated_time_for_current_stops` | No | Determine previous and next stops from estimated times instead of TRIAS categories. Defaults to `false`. |

The service returns the arrival delay in `delay`, `delay_seconds`, and `delay_minutes`. Delay is `null` if planned or estimated arrival time is unavailable.

```yaml
action: trias.get_journey_info
data:
  trip_sensor: sensor.<trip_sensor>
  include_stops: false
  use_estimated_time_for_current_stops: false
response_variable: journey
```

### Departure card

The optional [Departure Card](https://github.com/BagelBeef/ha-departureCard) can display a stop sensor's `departures` attribute:

```yaml
type: custom:departure-card
entity: sensor.<stop_sensor>
connections_attribute: departures
fontSize: xl
convertTimeHHMM: true
train: LineName
delay: DelayMinutes
platform: PlannedBay
departure: StartTime
title: "Departures"
```
