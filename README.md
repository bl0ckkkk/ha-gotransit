```
 __  __       _              _  _            
|  \/  | ___ | |_  _ _  ___ | |(_) _ _  __ __
| |\/| |/ -_)|  _|| '_|/ _ \| || || ' \ \ \ /
|_|  |_|\___| \__||_|  \___/|_||_||_||_|/_\_\
```

# GO Transit — Home Assistant Integration

A HACS-compatible custom integration that brings live GO Transit data into Home Assistant via the [OpenMetrolinx API](https://api.openmetrolinx.com/OpenDataAPI/Help/Index/en). Monitor departures, delays, service alerts, and active train positions for any route — with smart adaptive polling to stay well within API limits.

---

## What it does

Once installed, the integration creates a **device per monitored route** in Home Assistant, each with 25 sensors, three binary sensors, a switch, a train selector, a platform event and a live train tracker.

| Sensor | What it shows |
|--------|--------------|
| **Skip Today** (switch) | Mute commute notifications for this route until midnight |
| **Today’s Train** (select) | Use a different departure for today only |
| **Advance Reminder** (binary) | On when the selected leave deadline is within the configured lead time, until the last minute |
| **Preferred Train** | Scheduled departure of your usual direct train on an active day |
| **Preferred Train Status** | Service status, with predicted departure, catchability and backup details in attributes |
| **Preferred Train Platform** | Actual boarding platform once GO posts it for that trip |
| **Preferred Leave By** | Latest safe time to leave while your usual train is reachable |
| **Preferred Backup Train** | Next reachable direct departure scheduled after your usual train |
| **Smart Commute** | When to leave, which train to board and when to expect arrival |
| **Leave By** | Timestamp for leaving for the recommended train |
| **Station Arrival Target** | When to reach the boarding station, before parking, walking and boarding |
| **Minutes Until Leave** | Countdown to the recommended leave time in whole minutes |
| **Next Catchable Train** | Departure timestamp of the first reachable direct train |
| **Fastest Arrival** | Earliest reachable station arrival, even with an arrival target |
| **Arrive By** | Optional deadline at your final destination, with the remaining margin in minutes |
| **Door-to-Door ETA** | Estimated final arrival including the walk or drive after the train |
| **Backup Train** | Next reachable departure with a later leave deadline than the recommended train |
| **Commute Confidence** | Whether the recommendation relies on live predictions, schedules or fallback data |
| **API Health** | Feed freshness and request failures for the route |
| **Leave Now** (binary) | On during the last minute before the leave deadline on eligible commute days |
| **Platform Update** (event) | Confirmation or reassignment of the next train's platform |
| **Next Departure** | The next train's departure as a timestamp — Home Assistant renders it as the clock time plus a relative "in X minutes" countdown |
| **Platform** | The boarding platform for your next train (actual track once posted, scheduled otherwise) |
| **Status** | Human-readable `On time` / `Delayed` / `Cancelled` for your next train |
| **Delay** | How many minutes late the next train is (0 = on time) |
| **Upcoming Departures** | A count of upcoming trips with the full schedule list in attributes |
| **Service Alerts** | Count of active alerts affecting your line, with full alert details in attributes |
| **Active Trains** | Number of trains currently running on your line, with position data in attributes |
| **Cars** | Number of cars on your next train (e.g. 10 or 12), with the full car lineup in attributes when available |
| **Service Guarantee** | Whether GO's delay refund guarantee applies to your trip |
| **Catchable** (binary) | `On` when you can still make the next train from your platform, given live travel time |
| **Train** (device_tracker) | Live position of your train on HA's map |

You can monitor **multiple routes simultaneously** — just add the integration again for each one. Each entry is fully independent.

---

## Preferred Commute in v1.3

Set a usual departure separately for each direction. For example, you can plan around the 07:42 from Burlington and the 16:47 from Union while Smart Commute continues to compare reachable trains.

1. Open **Settings → Devices & services → GO Transit** and select **Configure** for the morning route. Save a commute window that covers when you leave and when the train departs.
2. Choose **Preferred train** from the suggested direct departures or type the scheduled time in 24-hour format, such as `07:42`. Suggestions sample the saved route from the start of its commute window on an enabled weekday and weekend day where available. The list can be incomplete. You can enter a time even when GO is offline.
3. Select **Days for your preferred train**. These start with your existing commute days. Turn on **Use this train for Leave Now reminders** to have the existing Leave Now automation follow your usual train. This uses the preferred days, the commute window and the optional Workday sensor. On other days or when the train is unreachable, Leave Now stays off. Selecting **No preference** restores the usual Smart Commute reminders.
4. For phone alerts, turn on **Enable preferred train disruption alerts** and create an automation from [Preferred train disruption](blueprints/automation/go_transit/preferred_disruption.yaml). Choose **Preferred Train Status** and your Companion app phone. For local installation, copy the YAML to `config/blueprints/automation/go_transit/` and reload automations. Reminder settings are independent and default to off. See [Automation blueprints](#automation-blueprints) for direct imports.
5. Repeat for the return route with its own commute window, departure and days.

**Smart Commute**, **Leave By**, **Arrive By** and **Backup Train** keep their existing meanings. The **Leave Now** attributes describe the selected reminder and identify its `source` as `preferred`, `override` or `smart_commute`. A later predicted departure never extends your leave deadline. A change to your travel time can move it earlier.

### Change just one day

On the GO Transit device, switch on **Skip Today** to silence leave, advance, arrival target, disruption and platform notifications for that direction. Switch it off to resume. The live sensors continue updating. API Health notifications remain independent.

Working late? Choose a later departure in **Today’s Train**. The list uses upcoming direct trains in today's available results and excludes known cancellations and skipped stops. A deliberate selection takes priority for leave reminders even outside the usual hours, selected weekdays or Workday schedule. Service hours and **Skip Today** still apply. Choose **Usual schedule** to undo it. Both controls survive a restart and reset at local midnight.

### Get a head start

Set **Advance reminder before leaving** to 10, 15 or 30 minutes in route options. Import the Advance Reminder blueprint and choose the corresponding binary sensor and your phone. The automation uses the current leave deadline, including changes to traffic, parking, walking and boarding time. If traffic moves you inside the reminder window, the message shows the remaining minutes. The last minute belongs to Leave Now. The advance blueprint suppresses repeats for 30 minutes.

### What happens when plans change

Matching uses the scheduled local minute for that route and date. Trip numbers can change from one day to the next. Live updates use the matched trip number and date. A different train is never selected automatically.

- **Preferred Train Status** reports `scheduled`, `on_time`, `early`, `delayed`, `cancelled` (including skipped stops), `no_match` or `missed`. A missed departure means its time has passed. Home Assistant cannot determine whether you boarded. Check the `catchable` attribute to see whether you can still leave now.
- `disabled`, `off_day`, `pending` (outside the lookup window), `paused` and `unavailable` suppress preferred alerts. Service hours still apply. Overnight routes use the local weekday of the scheduled departure.
- If the scheduled departure disappears, **Preferred Train Status** exposes the nearest reachable direct train within 30 minutes on either side of your usual time, when available. Check `suggested_departure` and `suggested_leave_by`. A missing trip can be temporary. Choose the time marked **(suggested)** under **Preferred train** and save to make the change permanent, or use **Today’s Train** just once.
- The disruption blueprint reports timing changes, cancellations, a missing scheduled departure or a newly shortened deadline that you can no longer meet. It includes the next reachable backup when available. Simply reaching the usual leave deadline does not trigger a disruption warning.

## Smart Commute

> Leave by 7:09 AM. Reach the lot by 7:34 AM. Take the 7:42 AM train #1236 from Burlington. Arrive at Union at 8:04 AM. Save 10 min over the next train.

In this example, the 7:12 train arrives at 8:14. You can catch either train. **Next Catchable Train** gives you the 7:12 departure. **Smart Commute**, **Leave By**, **Minutes Until Leave** and **Fastest Arrival** all refer to the 7:42 train. Equal arrival times favour the earlier departure.

To get started, open **Settings → Devices & services → GO Transit → Configure** for each route. Choose a travel sensor reporting minutes or enter a fixed time. Set the time to park, walk and board separately. Existing routes start with zero parking, zero walking and two minutes to board. These settings also apply to the original Catchable sensor.

### Station Arrival Target

For the 7:42 AM example, set 2 minutes to park, 4 minutes to walk and a 2-minute boarding buffer on the route where you drive to the station. Set parking to zero on a route where you arrive on foot. A travel sensor should measure only the journey to the station so that parking and walking count once.

| Milestone | Time | How the planner calculates it |
|---|---|---|
| Leave home | 7:09 AM | Subtract the 25-minute drive from the station target |
| Reach the parking lot | 7:34 AM | Allow two minutes to park |
| Get out and start walking | 7:36 AM | Allow four minutes to walk |
| Reach the platform | 7:40 AM | Allow two minutes to board |
| Train departs | 7:42 AM | Use the earlier of the scheduled and predicted departure for planning |

A 30-minute drive moves Leave By to 7:04 AM. The station target stays at 7:34 AM for that train. Station Arrival Target follows the recommendation and changes when the planner switches trains. The timestamp attributes `station_arrival_target`, `walk_start` and `platform_by` are available for the recommended and backup trips. Fractional travel minutes round up. The planner uses the configured fallback if the travel reading is missing, non-numeric, negative or at least 24 hours.

### Arrive By and the last leg

For an 8:30 AM office arrival, enter **08:30** and **10 minutes** for the walk from Union. A train reaching Union at 8:14 gets you to the office at 8:24, six minutes early. For the return route you can select a separate travel sensor reporting the drive from the station to home. Its current reading is an estimate for the later drive.

With a target, the recommendation uses the latest safe leave time that meets the deadline among the returned direct trains. If none can make it, the fastest reachable option shows how late you would be. Fastest Arrival always measures station arrival. Door-to-Door ETA follows the recommendation. The optional target expires after its local time passes. Overnight commute windows support a target after midnight. Increase the departure limit if your target falls beyond the visible results. The integration does not search the full day.

Leave Now turns on from one minute before the deadline through the deadline. Reminders use your commute window, selected local weekdays and an optional [Workday binary sensor](https://www.home-assistant.io/integrations/workday/). All days are enabled by default. For holidays, configure Workday for your region and select it on the route. A configured Workday sensor must report `on`. Trains remain visible on days off. Platform Update tracks the next departure, which may differ from the recommended train. It establishes a baseline at startup and trip changes, then emits `confirmed` or `changed` for an actual platform posting.

### Automation blueprints

Advance Reminder and Preferred Train Status require v1.3 or later. The remaining four blueprints work with v1.2 and later. Select **Import**, review the automation, then choose the indicated route entity and a phone registered with the Home Assistant Companion app. Create one automation per route and phone. The links point to the tested YAML revision. You can also copy the linked entity's file URL into **Settings → Automations & scenes → Blueprints → Import Blueprint**.

| Route entity and YAML | Phone notification | Install |
|---|---|---|
| [Advance Reminder](https://github.com/bl0ckkkk/ha-gotransit/blob/cc33bb4bc3cc3c7fdf8464856d0d370f4e34ce59/blueprints/automation/go_transit/advance_reminder.yaml) | A heads-up before the leave deadline. Select a lead time in route options. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbl0ckkkk%2Fha-gotransit%2Fblob%2Fcc33bb4bc3cc3c7fdf8464856d0d370f4e34ce59%2Fblueprints%2Fautomation%2Fgo_transit%2Fadvance_reminder.yaml) |
| [Preferred Train Status](https://github.com/bl0ckkkk/ha-gotransit/blob/cc33bb4bc3cc3c7fdf8464856d0d370f4e34ce59/blueprints/automation/go_transit/preferred_disruption.yaml) | A disruption warning and an alternative when available. Enable preferred train disruption alerts in route options. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbl0ckkkk%2Fha-gotransit%2Fblob%2Fcc33bb4bc3cc3c7fdf8464856d0d370f4e34ce59%2Fblueprints%2Fautomation%2Fgo_transit%2Fpreferred_disruption.yaml) |
| [Leave Now](https://github.com/bl0ckkkk/ha-gotransit/blob/c7967e1427b4b81a6a4bd817aec113b4c87b5acc/blueprints/automation/go_transit/leave_now.yaml) | Reminds you in the last minute and includes the next backup when available. Waits two hours before another reminder. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbl0ckkkk%2Fha-gotransit%2Fblob%2Fc7967e1427b4b81a6a4bd817aec113b4c87b5acc%2Fblueprints%2Fautomation%2Fgo_transit%2Fleave_now.yaml) |
| [Smart Commute](https://github.com/bl0ckkkk/ha-gotransit/blob/c7967e1427b4b81a6a4bd817aec113b4c87b5acc/blueprints/automation/go_transit/arrive_by.yaml) | Warns when the target becomes unreachable in the current results. Waits one hour before another warning. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbl0ckkkk%2Fha-gotransit%2Fblob%2Fc7967e1427b4b81a6a4bd817aec113b4c87b5acc%2Fblueprints%2Fautomation%2Fgo_transit%2Farrive_by.yaml) |
| [Platform Update](https://github.com/bl0ckkkk/ha-gotransit/blob/c7967e1427b4b81a6a4bd817aec113b4c87b5acc/blueprints/automation/go_transit/platform_update.yaml) | Announces platform confirmation and changes for the next departure. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbl0ckkkk%2Fha-gotransit%2Fblob%2Fc7967e1427b4b81a6a4bd817aec113b4c87b5acc%2Fblueprints%2Fautomation%2Fgo_transit%2Fplatform_update.yaml) |
| [API Health](https://github.com/bl0ckkkk/ha-gotransit/blob/c7967e1427b4b81a6a4bd817aec113b4c87b5acc/blueprints/automation/go_transit/api_health.yaml) | Warns after five minutes in either stale or offline state. Scheduled pauses and optional feed failures stay quiet. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fbl0ckkkk%2Fha-gotransit%2Fblob%2Fc7967e1427b4b81a6a4bd817aec113b4c87b5acc%2Fblueprints%2Fautomation%2Fgo_transit%2Fapi_health.yaml) |

Leave Now puts your deadline first and skips station steps set to zero minutes. Both time-based reminders use local 12-hour times. A sample expanded notification looks like this when both a final walk and a backup train are available.

```text
🚆 GO Transit · Time to leave
Leave by 8:09 AM
🅿️ Reach the lot · 8:34 AM
🚶 Start walking · 8:36 AM
⏱️ On the platform · 8:40 AM
🚉 Burlington GO · 8:42 AM · #1710
🏙️ Union Station · 9:45 AM
🚶 Final arrival · 9:55 AM
↪️ Backup · 9:12 AM · #1012
```

If you imported an earlier preview, update the integration and re-import Leave Now and Smart Commute from the links above to pick up the new layouts.

Notifications can display travel details on the phone's lock screen. The blueprints do not detect whether you boarded. A deadline warning can therefore appear after a departure drops out of the upcoming feed. The leave, arrival and platform alerts use the route's active commute period. API health warnings run independently.

### Data quality

**Commute Confidence** reports `live` for a matching boarding prediction or `scheduled` when using timetable data. The travel source attributes distinguish fixed minutes from sensor readings. A missing configured reading yields `fallback`. Travel readings over 15 minutes old use fixed minutes, mark the plan `stale` and suppress Leave Now. Missing cancellation coverage can yield `limited`. Other states include `offline`, `paused` and `no_match`.

**API Health** reports `healthy`, `degraded`, `stale`, `offline` or `paused`. Its `feeds` attribute contains each feed's status, last successful request and request failure count since setup or reload. A restricted car-detail endpoint can degrade health while the timetable still works. A missing or stale timetable suppresses recommendations. No API keys, request URLs or raw error messages are included.

### How the recommendation works

- Compares direct rail trips within the configured line and upcoming departure limit. It excludes known cancellations and trips that skip either station. A connecting itinerary may still appear in Upcoming Departures.
- Matches boarding predictions by trip number and date. The earlier of the scheduled and predicted departure sets the leave deadline, rounded down to the minute. A delay can clear before you board.
- Adds a positive boarding delay to the scheduled arrival as a simple estimate. Without a positive delay, the arrival is scheduled. This is a planning aid. Confirm changes with GO before travelling.
- Recalculates on the clock, travel sensor changes and departure refreshes. It reuses the route's existing feeds. Set Home Assistant to the Toronto time zone for GO local times.
- The summary reports a missing schedule, paused service, or no reachable train in the current results. Trip-dependent time sensors become unavailable in those cases. Schedule data older than four minutes is discarded on the next calculation.

The summary's state works as a spoken notification. Its attributes include `status`, `trip_number`, `leave_by`, `departure`, `arrival`, `arrival_source`, `next_catchable`, `minutes_saved`, `travel_source`, `required_minutes` and the three buffers. When the exceptions feed is unavailable, `exceptions_checked` is false and a scheduled train could still be cancelled. Check that flag if your automation requires confirmation.

### Example notification

Replace the example entities and notification action with your route and phone. This example uses a countdown threshold so a traffic change can trigger it even if the countdown skips a minute.

```yaml
alias: GO commute reminder
triggers:
  - trigger: numeric_state
    entity_id: sensor.go_burlington_union_minutes_until_leave
    below: 6
conditions:
  - condition: state
    entity_id: sensor.go_burlington_union_smart_commute
    attribute: status
    state: ready
actions:
  - action: notify.mobile_app_your_phone
    data:
      message: "{{ states('sensor.go_burlington_union_smart_commute') }}"
```

## How polling works

The integration uses five independent coordinators, each with a different polling rate to minimise API calls:

| Data | Endpoint | Poll rate |
|------|----------|-----------|
| Next departure + schedule | `Stop/NextService` + `Schedule/Journey` + `ServiceUpdate/Exceptions` | Every **2 minutes** |
| Vehicle positions | `ServiceataGlance/Trains/All` | Every **30 seconds** during your commute window; every **5 minutes** outside it |
| Service alerts | `ServiceUpdate/ServiceAlert/All` | Every **15 minutes** |
| Train consist | `Fleet/Consist/All` | Every **5 minutes** |
| Service guarantee | `ServiceUpdate/ServiceGuarantee` | Every **5 minutes** |

**Smart polling:** Departure, consist, and guarantee coordinators **pause entirely outside service hours** (no trains = no calls). All coordinators **back off automatically** after repeated failures (protecting your API key from rate-limit disabling).

**Estimated daily API calls (1 route, 5hr commute window): ~1,644** — well within the undocumented Metrolinx limits.

Opening route options requests up to two timetable samples. A configured preferred train can add one timetable request per departure poll during its active commute window when the rolling timetable omits it. A one-day train selection can also request a lookup outside that window. This lookup leaves the Smart Commute departure limit unchanged.

The commute window and service hours are configurable at setup and can be changed anytime via the integration's ⚙️ Options menu.

---

## Installation

### Via HACS (recommended)
1. In HACS → Integrations → ⋮ → **Custom repositories**
2. Add this repo URL, category: **Integration**
3. Install **GO Transit** → restart Home Assistant
4. Settings → Devices & Services → **+ Add Integration** → search **GO Transit**

### Manual
1. Copy `custom_components/go_transit/` into your HA config at `config/custom_components/go_transit/`
2. Restart Home Assistant
3. Settings → Devices & Services → **+ Add Integration** → search **GO Transit**

---

## Setup

The config flow is two steps:

### Step 1 — API Key
Enter your OpenMetrolinx API key. The integration will immediately call the GO API to validate it and fetch your live station and line lists.

> Register free at https://api.openmetrolinx.com/OpenDataAPI/Help/Registration/en
> Note: registration is processed manually and can take up to 10 business days.

### Step 2 — Route & Schedule

| Field | Required | Description |
|-------|----------|-------------|
| **Boarding Station** | ✅ | Dropdown populated live from the API — every GO rail stop |
| **Destination Station** | ✅ | Same list |
| **Line** | ❌ | Filters all sensors to this line only. Leave blank to get the next available train regardless of line |
| **Upcoming departures to fetch** | ❌ | 1–10, default 5 |
| **Commute window start** | ❌ | HH:MM format, default `05:00` |
| **Commute window end** | ❌ | HH:MM format, default `10:00` |
| **Travel time sensor** | ❌ | HA entity ID (e.g. `sensor.commute_time`) whose state is travel minutes to your station. Used by Smart Commute and Catchable |
| **Travel time (fixed)** | ❌ | Fallback travel time in minutes if no sensor is set or it's unavailable. Default `10` |
| **Time to park** | Optional | Minutes to park, default 0 |
| **Walk to the platform** | Optional | Minutes from arrival or parking to the platform, default 0 |
| **Boarding buffer** | Optional | Additional minutes before departure, default 2 |
| **Arrive by** | Optional | Local deadline at your final destination. Leave blank to optimize for earliest arrival |
| **Travel after the train** | Optional | 0-240 minutes or a sensor in minutes with the fixed value as fallback |
| **Commute days** | Optional | Weekdays for reminders, default every day |
| **Preferred train** | Options only | Scheduled departure in HH:MM, default No preference |
| **Days for your preferred train** | Options only | Local days to look for your usual departure |
| **Use this train for Leave Now reminders** | Options only | Route Leave Now to the preferred departure, default off |
| **Enable preferred train disruption alerts** | Options only | Allow the preferred disruption blueprint to notify you, default off |
| **Advance reminder before leaving** | Options only | Off by default, or 10, 15 or 30 minutes |
| **Workday sensor** | Optional | A binary sensor that must be on for reminders |
| **Service hours start** | ❌ | HH:MM — departure/consist/guarantee coordinators pause before this. Default `05:00` |
| **Service hours end** | ❌ | HH:MM — same coordinators pause after this. Default `01:30` (overnight window) |

All fields except boarding and destination stations can be changed anytime via the ⚙️ Options menu.

---

## Sensor details

### Next Departure
**State:** The next departure as a **timestamp** (`device_class: timestamp`) — a full timezone-aware datetime, which Home Assistant displays as the clock time plus a relative "in X minutes" countdown. Computed (live) time if the train is running, scheduled otherwise. `unavailable` outside service hours. The bare `HH:MM` values remain available as the `scheduled_time` / `computed_time` attributes.

**Attributes:**
```yaml
trip_number: "1234"
destination: "Union Station"
line: "Lakeshore West"
service_type: "Train"
direction: "LSW"
scheduled_time: "07:12"
computed_time: "07:19"
departure_status: "Delayed"
scheduled_platform: "2"
actual_platform: "2"
status: "Delayed"
delay_minutes: 7
is_cancelled: false
stop_is_cancelled: false
stop_is_stopping: true
latitude: 43.3841
longitude: -79.8053
update_time: "07:08"
updated_at: "2026-06-20T07:08:34.112"
```

---

### Platform
**State:** The boarding platform for your next train — the actual track once Metrolinx posts it, falling back to the scheduled platform. `None` if neither is known yet.

**Attributes:**
```yaml
scheduled_platform: "3"
actual_platform: "2"
track_confirmed: true   # true once the actual platform is assigned
trip_number: "1234"
updated_at: "2026-06-20T07:08:34.112"
```

> Tip: trigger a "your platform is posted" notification on `track_confirmed` flipping to `true`, or on the state changing.

---

### Status
**State:** Human-readable `On time` / `Delayed` / `Cancelled` (`Unknown` when there's no upcoming train). Derived from cancellation and delay rather than the API's cryptic status codes (`device_class: enum`).

**Attributes:**
```yaml
delay_minutes: 7
departure_status: "E"      # raw API code
raw_status: "S"            # raw API code
is_cancelled: false
stop_is_cancelled: false
trip_number: "1234"
updated_at: "2026-06-20T07:08:34.112"
```

---

### Delay
**State:** Integer minutes late. `0` means on time.

**Attributes:**
```yaml
trip_number: "1234"
departure_status: "Delayed"
status: "Delayed"
is_cancelled: false
```

---

### Upcoming Departures
**State:** Integer count of upcoming trips fetched.

**Attributes:**
```yaml
from: "Burlington"
to: "Union Station"
departures:
  - trip_number: "1234"
    departure_time: "07:12"
    arrival_time: "08:14"
    departure_datetime: "2026-06-20 07:12:00"
    arrival_datetime: "2026-06-20 08:14:00"
    duration: "01:02:00"
    line: "LW"
    destination: "LW - Union Station"
    transfers: 0          # >0 when the journey requires a connection
  - trip_number: "1236"
    departure_time: "07:42"
    ...
updated_at: "2026-06-20T07:08:34.112"
```

---

### Service Alerts
**State:** Integer count of active alerts for your line (plus system-wide alerts with no line specified). `0` = no alerts.

**Attributes:**
```yaml
alerts:
  - id: "ALT-9921"
    header: "Lakeshore West — Delays Expected"
    description: "Due to a mechanical issue near Oakville, trains are running 10–15 minutes late."
    effect: "SIGNIFICANT_DELAYS"
    start: "2026-06-20T06:30:00"
    end: "2026-06-20T09:00:00"
updated_at: "2026-06-20T07:00:12.004"
```

---

### Active Trains
**State:** Integer count of trains currently running on your line.

**Attributes:**
```yaml
in_commute_window: true
poll_interval_seconds: 30
trains:
  - trip_number: "1636"
    direction: "E"            # VariantDir: E/W/N/S
    destination: "LW - Union Station"
    latitude: 43.3841
    longitude: -79.8053
    next_stop: "WATE"
    at_station: "AL"          # null when between stops
    in_motion: true
    cars: "12"
    status: "In motion"       # "In motion" / "Stopped"
    delay_minutes: 4          # derived from DelaySeconds
updated_at: "2026-06-20T07:09:01.883"
```

> **Note:** Coordinates use `-1.0` as a "no GPS" sentinel in the API; those are normalised to `null`.

---

### Cars
**State:** Integer car count for the next train (e.g. `12`). Sourced from the `Cars` value reported for the matching trip in the live vehicle feed (readable by every API key). The detailed car lineup from `Fleet/Consist/All` is layered on top **when available** — that endpoint is restricted (returns `403` for most keys), so the lineup may be empty while the car count still works.

**Attributes:**
```yaml
trip_number: "1038"
consist_number: "C42"      # from Fleet/Consist/All when accessible
engine_number: "912"       # "
lineup:                      # " (empty when Fleet/Consist/All is 403)
  - order: 1
    type: "Locomotive"
    number: "912"
cars_source: "vehicle_feed" # "vehicle_feed" or "fleet"
updated_at: "2026-06-20T07:05:00.000"
```

---

### Service Guarantee
**State:** `Active` or `Not active`.

**Attributes:**
```yaml
trip_number: "1234"
reason: "Train delayed more than 15 minutes"
affected_stops:
  - stop_code: "BU"
    scope: "Boarding"
    reason: "Train delayed more than 15 minutes"
updated_at: "2026-06-20T07:05:00.000"
```

---

### Catchable (binary sensor)
**State:** `On` when you can still make the next train from your boarding platform.

The original binary sensor compares the next reported departure with rounded-up travel time plus the three configured buffers. It retains its legacy behaviour for a cancelled departure or unknown departure time, returning `On` so existing automations can redirect to another train. With no next departure it returns `Off`. Use Next Catchable Train to select a specific reachable service.

**Attributes:**
```yaml
minutes_to_departure: 14
travel_minutes: 10
departure_time: "2026-06-20 07:19:00"
trip_number: "1234"
is_cancelled: false
travel_sensor: "sensor.commute_time"
updated_at: "2026-06-20T07:08:34.112"
```

---

## Example automations

### Notify if your train is delayed at departure time
```yaml
automation:
  - alias: "GO Train delay alert"
    trigger:
      - platform: time
        at: "06:50:00"
    condition:
      - condition: numeric_state
        entity_id: sensor.go_burlington_union_delay
        above: 4
    action:
      - service: notify.mobile_app_your_phone
        data:
          title: "GO Train delayed"
          message: >
            Train {{ state_attr('sensor.go_burlington_union_next_departure', 'trip_number') }}
            is running {{ states('sensor.go_burlington_union_delay') }} minutes late.
            New departure: {{ states('sensor.go_burlington_union_next_departure') }}.
```

### Alert when a service disruption is posted
```yaml
automation:
  - alias: "GO service alert"
    trigger:
      - platform: numeric_state
        entity_id: sensor.go_burlington_union_service_alerts
        above: 0
    action:
      - service: notify.mobile_app_your_phone
        data:
          title: "GO Transit alert"
          message: >
            {{ state_attr('sensor.go_burlington_union_service_alerts', 'alerts')[0]['header'] }}
```

---

## Known limitations

- **Vehicle positions:** The Metrolinx GTFS Realtime vehicle feed (`Gtfs/Feed/VehiclePosition`) returns protobuf binary — this integration does not parse it. Positions come from `ServiceataGlance/Trains/All` instead, which is JSON but may have null lat/lon for some trips.
- **Rate limits:** Metrolinx does not publish rate limit numbers. Their docs state keys can be disabled for "excessive" use. The tiered polling in this integration is conservative by design.
- **API field names:** The OpenMetrolinx API docs show sample field names that may not exactly match live responses. If sensors show `unknown`, download the polling diagnostics described below and include them when opening an issue.
- **Delay data:** Delay is computed from `ScheduledDepartureTime` vs `ComputedDepartureTime` when a dedicated delay field isn't present. Outside active service hours, delay sensors return `0`.
- **Schedule only outside service hours:** The `Stop/NextService` endpoint returns nothing when no trains are running. `Next Departure` will show `unavailable` overnight.

---

## Privacy and troubleshooting

Enter the OpenMetrolinx key only in the integration setup form. The integration sends it as a query parameter to the fixed HTTPS API endpoint and rejects redirects. Keep Home Assistant configuration storage, backups and request traces private. Commute sensors expose route and timing details to anyone who can view their states or history. Avoid sharing those details in public issue reports.

For v1.1.6 and older, avoid posting diagnostic exports or network errors. Older builds could include raw responses, personal route settings and request details. The instructions below apply to the privacy-filtered diagnostics in v1.2.

In Home Assistant, go to **Settings → Devices & Services → GO Transit → ⋮ → Download diagnostics**.
The JSON file lists each coordinator's update status, last successful request time,
error category, polling interval, and consecutive failure count. The export omits
credentials, route settings, raw API responses, and raw error messages.

Include the diagnostics file and a description of the affected entity when opening an issue.

---

## API reference

This integration uses the following OpenMetrolinx endpoints:

| Endpoint | Used for |
|----------|----------|
| `GET /api/V1/Stop/All` | Populating station dropdowns at setup |
| `GET /api/V1/Schedule/Line/All/{date}` | Populating line dropdowns at setup |
| `GET /api/V1/Stop/NextService/{StopCode}` | Next departure sensor |
| `GET /api/V1/Schedule/Journey/{date}/{from}/{to}/{time}/{max}` | Upcoming departures sensor |
| `GET /api/V1/ServiceUpdate/Exceptions/All` | Trip cancellation / stop exception data |
| `GET /api/V1/ServiceUpdate/ServiceAlert/All` | Service alerts sensor |
| `GET /api/V1/ServiceataGlance/Trains/All` | Active trains / vehicle positions sensor |
| `GET /api/V1/Fleet/Consist/All` | Train consist sensor |
| `GET /api/V1/ServiceUpdate/ServiceGuarantee/{trip}/{date}` | Service guarantee sensor |

---

## Running the tests

From the repository root, install `requirements_test.txt` and run `python -m pytest -q`. The suite uses simulated schedules, HTTP responses and Home Assistant event callbacks. It requires no live API key.

## Credits

Built for Home Assistant by [bl0ck](https://github.com/bl0ckkkk). Data provided by [Metrolinx / GO Transit](https://www.metrolinx.com) via the [OpenMetrolinx Open Data API](https://api.openmetrolinx.com).

Not affiliated with or endorsed by Metrolinx.
