# Sensors & Vehicle Profiles Reference

Every entity the integration creates, what it means, and how battery capacity is worked out. Start here if you're trying to understand a specific sensor's value or attributes.

← [Back to the main README](../README.md)

---

## SENSORS AVAILABLE
 
The MG/SAIC Custom Integration provides the following sensors, binary sensors, and controls. Not all entities are available on every vehicle — availability depends on vehicle type (BEV, PHEV, HEV, ICE) and optional equipment.
 
> **Looking for what "on"/"off" or a particular sensor value actually means?** See the [Entity States Reference](#entity-states-reference) section below — it lists every possible state for every status and control entity.

### Entity names and your language

*(From 2.0.0-beta18, #535.)* Entity names follow Home Assistant's own language (**Settings → System → General**, not your user profile's language): English, Dutch, Spanish, French, Portuguese or (from 2.0.1-beta14) Thai. Any other language shows the English names, as before. Home Assistant puts the car's device name (brand and model, e.g. "MG MGS6 EV") in front of each name, so in English nothing has changed: "MG MGS6 EV Battery Heating" is still exactly that. This page uses the English names.

- **Entity IDs don't change.** Cars already set up keep every entity ID, so automations, scripts and dashboards carry on working. Names you've given entities yourself are kept too.
- **A car added from now on** gets its entity IDs from its names in Home Assistant's language. In English they're the same as before (`switch.mg_mgs6_ev_battery_heating`); on a Dutch Home Assistant a newly added car's would be in Dutch (for example `switch.mg_mgs6_ev_accuverwarming`). In Thai they stay in English, as Home Assistant only makes entity IDs from certain languages.
- **Renaming the car's device** (Settings → Devices) now renames its entities to match, as for most integrations. On Home Assistant 2026.11 and later that was already the case.
- **States and options** follow the language too, from 2.0.0-beta19. That one changes the values automations see: see [State values from 2.0.0](#state-values-from-200).
 
### SENSORS
 
#### General
- Brand
- Model
- Model Year
- VIN *(displayed masked, e.g. `LS**********46986`; the full VIN is available as the `vin_full` attribute for use in automations/services)*
- Mileage *(the odometer. On EVs and PHEVs it comes from the car's status, falling back to the charging data where the status figure is missing or stuck at 6,553.5 km. From 1.4.0-beta20 it no longer waits for charging data after a restart when the status has a good figure)*
- Interior Temperature
- Exterior Temperature
- Ancillary Battery Voltage *(12V battery — on the MG4 EV Urban it is corrected, see [12V battery voltage](#12v-battery-voltage))*
- Speed
- Power Mode
- Last Key Seen *(raw key fob identifier; shown as Unknown when key is not present)*
- Last Powered On
- Last Powered Off
- Last Vehicle Activity *(the last time the car's lock, doors, windows, boot, bonnet, climate, rear screen heater, engine, power mode or charging state was seen to change between two updates — not only when the car is switched on. A change that's undone before the next update, e.g. unlocking and the car relocking itself, isn't seen)*
- Last Update Time
- Next Update Time
- Journey Distance *(from 1.3.0-beta12; the car's own distance for the journey in progress, or the last one — see [Journey Distance](#journey-distance). Only on cars that report it)*

Last Powered On, Last Powered Off and Last Vehicle Activity are saved by the integration and restored after a Home Assistant restart.
#### Tyre Pressure
- Tyre Pressure Front Left
- Tyre Pressure Front Right
- Tyre Pressure Rear Left
- Tyre Pressure Rear Right

The car's tyre sensors only transmit while the wheels turn, so with the car off it reports the pressures from its last drive. *(From 2.0.0-beta02, #504)* each tyre sensor keeps its last real reading, and says where it came from:

| Attribute | Meaning |
|---|---|
| `reading` | `car_on`: read while the car was on. `last_drive`: read while the car was off, so it's the pressure from the last drive |
| `held` | `true` when the latest update brought no reading for this tyre and the value is the last one kept, including just after a Home Assistant restart |
| `reading_time` | When the value was read |
| `pressure_bar` | The value in bar, whatever unit the sensor is shown in |

- **Kept across restarts:** the last value is restored when Home Assistant starts, so the sensors don't go empty while the car is asleep.
- **MG Marvel R (EP21):** shortly after it's switched off, the car sends exactly 2.20 bar on all four tyres, which isn't a real reading. All four at exactly that value is ignored and the last real values are kept. A single tyre at 2.20 bar still counts.

#### Wheel Tyre Monitor Status
*(changed in 1.6.0-beta06, front right confirmed in beta07, #497)* On while the car itself warns about a tyre, the same warning the car's dashboard and iSmart show.

The car's `wheelTyreMonitorStatus` field never changed during real low-pressure warnings on an MGS5 and an MG4, so until beta06 this sensor stayed **OK** while the car was warning. The warnings turned out to be in the car's `alertDataSum` alert list, one slot per tyre, anticlockwise from the front right:

| Slot | Tyre | Seen on |
|---|---|---|
| 1 | Front Right | MG4 |
| 2 | Front Left | MG4 |
| 3 | Rear Left | MG4 |
| 4 | Rear Right | MGS5 |

Any value other than 0 counts (2 was seen for low pressure; something else might mean high pressure or a fast leak). The old field still counts too.

- **Attributes:** `warning_tyres` (which tyres, e.g. `["Rear Left"]`), `car_tyre_monitor_flag` (the old field) and `car_alert_slots` (every slot that isn't 0).
- The car only warns well below normal pressure, and not at the same level front and rear: an MG4 warned at 2.24 bar (32.5 psi) on a rear tyre but only at 1.88–2.04 bar (27.3–29.6 psi) on the fronts. For an earlier warning, use **Tyre Pressure Low** with your own threshold.

#### Tyre Pressure Low
*(from 1.6.0-beta04, #497)* A problem binary sensor that turns on when any tyre is below a threshold you set under **Configure → Tyre Pressure Low threshold**. The default is **34 psi (2.34 bar)**.

It works from the four tyre pressures rather than the car's own warning, for two reasons:
- On an MGS5 with a rear tyre at 0.9 bar, the car and iSmart both warned, but the car's old tyre-monitor field stayed off. (From 1.6.0-beta06, Wheel Tyre Monitor Status follows the car's own per-tyre warnings instead; see below.)
- A slow leak can stay above the car's own alarm level altogether. A nail took an MGS6 rear tyre to 33 psi, from its usual 37–39, without a warning from the car or iSmart.

So set the threshold a little below the pressure your car normally runs at.

- **Units:** type psi, bar or kPa after the number (`34 psi`, `2.3 bar`, `235 kPa`). A number on its own is read as bar under 10, psi under 100, otherwise kPa. Blank goes back to 34 psi. Anything outside about 15–65 psi (1.0–4.5 bar) is refused.
- **A change applies straight away**, with no reload.
- **Attributes:** `threshold` (as you entered it), `threshold_bar`, `threshold_psi`, and `low_tyres`, a list of the low tyres (lowest first) with each one's pressure in bar and psi.
- **The car's own warning**: `car_warning_tyres` lists the tyres the car itself is warning about (from its `alertDataSum` alert list, see Wheel Tyre Monitor Status), and `car_alert_slots` lists every slot of that list that isn't 0 (`{}` when none). They're shown alongside; this sensor's state still follows your threshold. *(1.6.0-beta04 and beta05 had `car_tyre_alert` instead, which only read one slot.)*
- A tyre reading `-128` (no reading) is ignored. A single `0` counts as a flat tyre; all four at `0` is treated as no reading.
- It works from the same values as the four Tyre Pressure sensors, so it keeps the last real readings through a poll with none (and through the Marvel R's 2.20 bar filler), and after a restart.
#### Electric / Hybrid
- State of Charge (SOC) *(BEV/PHEV; also HEV on self-charging hybrids with no charge port, e.g. MG3 Hybrid+ — see [Vehicle Profiles](#vehicle-profiles))*
- Electric Range *(on models whose status range is sometimes a placeholder, e.g. the HS PHEV and Cyberster, it comes from the charging data; if the charging data isn't arriving, the status range is used whenever it holds a real value)*
- Instant Power *(kW draw/regen while driving; negative = traction, positive = regen/charge)*
- Fuel Level *(PHEV/HEV/ICE only)*
- Fuel Range *(PHEV/HEV/ICE only)*
#### Climate
- Front Left Heated Seat Level *(if equipped)*
- Front Right Heated Seat Level *(if equipped)*
- Rear Left Heated Seat Status / Rear Right Heated Seat Status *(if **Has Rear Heated Seats** is enabled)*
- Steering Wheel Heat *(if equipped)*
  *(Note: the AC/HVAC running state itself is a **binary sensor**, not a sensor — see "HVAC Status" below.)*
#### Charging Data *(BEV/PHEV)*
- Charging Status *(Unplugged / Charging (AC) / Charging (DC) / V2X Discharging / …)*
- Charging Voltage
- Charging Current *(negative while the battery is giving power out; see [Negative charging power and current](#negative-charging-power-and-current))*
- Charging Current Limit
- Charging Power *(negative while the battery is giving power out, as above)*
  *(Charging Power and Charging Current both have `held` and `reading_time` attributes from 1.4.0-beta17: see [Is the value current?](power-management.md#is-the-charging-power-or-current-value-current))*
- Requested Charging Current *(from 1.3.0-beta12; **MGS6 only for now** — see [Sensors that depend on the model](#sensors-that-depend-on-the-model))*
- Charger Input Voltage / Charger Input Current / Charger Input Power *(from 1.3.0-beta12; AC side of the on-board charger; **MGS6, and MG4 Electric from 1.4.0-beta15** — see [Sensors that depend on the model](#sensors-that-depend-on-the-model))*
- V2L Discharge Remaining Time / V2L Range At Discharge Limit / V2L Output Voltage / V2L Output Current / V2L Output Power *(from 1.5.0-beta12; only with **Has V2L** ticked in the options — see [V2L (vehicle-to-load)](#v2l-vehicle-to-load))*
- Estimated Range After Charging *(the range expected when the current charge completes; between charges, the figure from when the car was last plugged in — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Target SOC *(read-only mirror of the Target SOC slider — shown only on models where the iSmart app supports it)*
- Charging Duration *(the car's own counter: it starts again from zero if charging pauses and restarts, even for a few seconds — for the whole charge see **Charge Session Duration** and **Last Charge Duration** below)*
- Remaining Charging Time *(minutes. The car's own figure when it gives one. From 1.5.0-beta3, while charging with no figure from the car (it sends 1023, meaning "not worked out yet", for the first minutes of a charge) it shows the integration's own estimate: the battery left to fill at the power going in now. 0 when not charging, instead of the 1023 it used to show after a charge. The `source` attribute says which: `car`, `estimated`, `not_charging`, or `unknown` when charging with nothing to go on yet. From 2.0.0-beta03, 0 with `source: full` when the car still says charging but the battery is already at its target (100% if it has none): an HS PHEV can do that after a charge has finished, and it used to show unknown, #488)*
- Charging Completion Time *(from 1.6.0-beta01. When the charge in progress should finish, as a clock time, like the iSmart app's Completion Time: when the charging data came in, plus Remaining Charging Time. It counts from when the car's figure arrived and is shown to the minute, so it doesn't creep forward between polls. The `source` attribute is `car` or `estimated`, the same as Remaining Charging Time. From 1.6.0-beta02, when the charge stops it shows when it actually ended, from the car (`source: car_end_time`), so a charge your charger stopped early doesn't keep showing a finish time hours away. From 2.0.0-beta03, when the car still says charging but the battery is already at its target, it shows when the car says that charge ended, or the time of the reading if it hasn't said (`source: full`). It used to keep the previous charge's finish time (#488). In the entities list Home Assistant shows timestamps as "in 4 hours" or "1 hour ago"; open the sensor to see the clock time.)*
- Added Electric Range *(the range the last charge added, where the car reports it — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Power Usage Since Last Charge *(held through resets the car makes without a charge — see [Charging figures reset to 0 without a charge](troubleshooting.md#charging-figures-reset-to-0-without-a-charge))*
- Mileage Since Last Charge *(as above)*
- Efficiency Since Last Charge (Driving and Parked) *(BEV/PHEV; km/kWh, derived from the two sensors above, so it includes energy used while parked. Called Efficiency Since Last Charge before 1.4.0-beta13; the entity ID is unchanged — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Efficiency Since Last Charge (Driving Only) *(BEV/PHEV, from 1.4.0-beta13; km/kWh, the drives since the last charge added up, so the time parked is left out — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Parked Energy Since Last Charge *(BEV/PHEV, from 1.4.0-beta13; kWh used while not being driven since the last charge — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Efficiency Since Charge (SOC) *(BEV/PHEV; km/kWh, an SOC/odometer-only alternative independent of the counters above — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Last Charge Range Added *(BEV/PHEV; electric range the last completed charge put back — shown in your Home Assistant unit system, so miles if that's what you use)*
- Last Charge Energy (Estimated) *(BEV/PHEV; kWh put **into** the battery by the last completed charge, estimated from the battery % — see [Trip & efficiency statistics](#trip--efficiency-statistics). Called Last Charge Energy before 2.0.1-beta03; its entity ID is unchanged)*
- Last Charge Energy (Measured) *(from 2.0.1-beta03, BEV/PHEV, an option in Configure, off by default; the charges since the car was last driven, measured — see [Last Charge Energy (Measured)](#last-charge-energy-measured))**
- Battery Capacity (Measured Over Time) *(BEV/PHEV, from 1.4.0-beta19; kWh, the battery's usable capacity measured on your own big charges, averaged over the last five — for watching battery fade. See [Battery Capacity (Measured Over Time)](#battery-capacity-measured-over-time))*
- Battery Health (Estimated) *(BEV/PHEV, from 1.5.0-beta1; %, an estimate of the battery's health worked out from Battery Capacity (Measured Over Time) — not a reading from the car or a battery test. See [Battery Health (Estimated)](#battery-health-estimated))*
- Last Charge Duration *(BEV/PHEV; how long the last completed charge spent charging, pauses left out — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Charge Session Duration *(BEV/PHEV; how long the charge in progress has spent charging so far, counting up across pauses, then the total once it ends — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Last Trip Distance *(distance driven on the last completed drive)*
- Last Trip Efficiency *(BEV/PHEV; switchable km/kWh · mi/kWh · kWh/100km, full breakdown in attributes. From 1.4.0-beta13 the drive only: energy used while parked before it is left out — see [Trip & efficiency statistics](#trip--efficiency-statistics))*
- Last Trip Fuel Economy *(ICE/HEV/PHEV; L/100km, with the full breakdown in its attributes)*
- Total Battery Capacity *(kWh; corrected for models where the API reports an inaccurate value, and can be overridden per vehicle — see [Battery capacity override](#battery-capacity-override))*
- Battery Energy *(kWh; how much energy is in the battery right now — battery percentage × usable capacity, falling back to the car's own pack-energy figure only where no capacity is known. A `source` attribute says which: `estimated` or `reported` — see [Battery Energy and capacity](#battery-energy-and-capacity))*
- Battery Heating Status *(if equipped)*
- Reachability *(diagnostic from 1.4.0-beta13: is the car awake / likely asleep / unreachable — see [Deep sleep & holiday mode](power-management.md#deep-sleep--holiday-mode). Moved to the device's **Diagnostic** section in beta13, next to Data Freshness and Data Refresh. Its entity ID, name, states and history are unchanged, so automations, templates and dashboard cards that use it carry on as before; it just no longer appears on Home Assistant's auto-generated dashboard)*
- Data Freshness *(diagnostic: whether the last poll returned `live`, `cached` or `failed` data — see [Data Freshness sensor](power-management.md#data-freshness-sensor))*
- Data Refresh *(diagnostic, from 1.4.0-beta13: `Running` while the integration is polling the car, `Not running` otherwise. A poll of a car that isn't answering can take about 4 minutes, 5 tries, before Last Update Time moves. Attributes: `step` — which request and which try, e.g. `vehicle status, try 3 of 5`; `started`; `last_duration_s` — how long the last poll took)*
- Charging Data Freshness *(diagnostic, BEV/PHEV: whether the charging figures are `live`, `stale` (held from before a charging-endpoint outage) or `no_data` — see [Charging Data Freshness sensor](power-management.md#charging-data-freshness-sensor))*
- Charging Data Last Updated *(diagnostic, BEV/PHEV: when the charging figures were last genuinely refreshed)*
### Trip & efficiency statistics

The integration derives per-trip and per-charge efficiency from data it already collects — the odometer, state of charge, and (for combustion models) fuel level — so no extra setup is needed.

**Efficiency Since Last Charge (Driving and Parked)** *(BEV/PHEV)* comes straight from the car's own `Mileage Since Last Charge` and `Power Usage Since Last Charge` figures, so it's available immediately and needs no trip tracking. Those figures count everything the car has used since it charged, **parked or driving**: keeping the 12 V battery topped up, battery management, and climate run while parked all count against the distance driven. After a long time parked, or with only short drives, it reads much worse than the car really drives. *(Called Efficiency Since Last Charge before 1.4.0-beta13. Only the name shown changed: the entity ID of an existing install stays the same, for example `sensor.mg_mgs6_ev_efficiency_since_last_charge`, and a name you've set yourself is kept.)*

**Efficiency Since Last Charge (Driving Only)** *(BEV/PHEV, from 1.4.0-beta13)* counts only the drives. It adds up the drives since the last charge and divides the distance by the energy, so the time parked is left out. Each drive's energy is the car's own counter from the reading taken when it's switched on to the one when it's switched off. Short trips are included: one short trip on its own is too rough to judge (see `Last Trip Efficiency`), but added together their distances and energy even out.

**Parked Energy Since Last Charge** *(BEV/PHEV, from 1.4.0-beta13)* is the rest: the energy the car has used since the charge while **not** being driven — everything since the charge, less what the drives used. It doesn't change during a drive.

An example from a MG IM6 after 18 hours parked: 6.2 kWh over 26 km (16 miles) since the charge, so **Driving and Parked** read 23.9 kWh/100km (about 2.6 mi/kWh). If the drives used 4.5 kWh of that, **Driving Only** reads 17.3 kWh/100km (about 3.6 mi/kWh) and **Parked Energy** 1.7 kWh.

Both new sensors have the same attributes:

| Attribute | Meaning |
|---|---|
| `driving_distance_km` / `driving_distance_mi` | distance of the drives added up |
| `driving_energy_kWh` | energy those drives used |
| `parked_energy_kWh` | energy used while parked (the Parked Energy sensor's value) |
| `energy_since_charge_kWh`, `distance_since_charge_km` | the car's own since-charge totals (what Driving and Parked uses) |
| `trips` | how many drives were added up |
| `trips_without_energy` | drives with a distance but no energy figure (counted in the distance only) |
| `approximate_trips` | drives whose energy couldn't be read across the drive itself — pieced together afterwards because HA didn't see them happen, or the charging data was missing when the car was switched on — so their energy may include some time parked |
| `trip_in_progress` | a drive is under way; it's added when it ends |
| `efficiency_km_per_kWh`, `efficiency_mi_per_kWh`, `consumption_kWh_per_100km`, `consumption_kWh_per_100mi` | the driving-only figure in each unit |

Both start again at each charge. After installing beta13 they start from the next charge, as there are no drives to add up before that. They need the car's `Mileage Since Last Charge` figure; a car that doesn't report it shows Unknown.

**Efficiency Since Charge (SOC)** *(BEV/PHEV)* is an alternative to the sensor above, computed entirely from the odometer and battery percentage — it never touches the `Mileage Since Last Charge` / `Power Usage Since Last Charge` fields at all. It exists because those fields are unreliable on some cars (they can reset spuriously without an actual charge — see below) and permanently unpopulated (`Unknown`) on others; this sensor works either way, and lets you compare the two where both are available. Its "since charge" point is where the car was last seen to gain charge, which may not always be a full charge to 100%. That's taken from the car's own charging state where it reports one, and otherwise inferred: a battery percentage rise while the odometer is unchanged means energy came from outside the car. A rise after the car has moved is regen, not a charge, so it doesn't reset the measurement — without that distinction, arriving somewhere downhill on a net regen gain would look identical to plugging in and would silently drop the leg you'd just driven from the figures.

**Last Charge Energy (Estimated)** *(BEV/PHEV; called Last Charge Energy before 2.0.1-beta03, same entity ID)* reports how much energy the last completed charge put **into** the battery. Its value is an **estimate**: the battery % added × the battery size (or, without a battery %, the car's own figure, which is the same arithmetic done by the car). For a measured figure, see [Last Charge Energy (Measured)](#last-charge-energy-measured). The API has no field for this — it reports charging power live, and `Power Usage Since Last Charge` (energy taken back *out* afterwards), but there is no "starting power" to subtract from `lastChargeEndingPower` — so the session is measured across its start and end. Two independent figures are produced, and both appear in the attributes:

- `energy_added_kWh_soc` — the rise in battery percentage × the usable capacity. This is the headline value, because it works on any car that reports SOC and has a known capacity (see [Battery capacity override](#battery-capacity-override) if yours is wrong).
- `energy_added_kWh_counter` — the change in the car's own pack-energy figure (`lastChargeEndingPower` minus `Power Usage Since Last Charge`). Independent of the capacity figure, but it relies on the car refreshing `lastChargeEndingPower` promptly when the charge ends, so it's omitted when it doesn't look plausible.
- `energy_measured_kWh` *(from 1.3.0-beta12)* — a third figure, **measured** rather than calculated: the pack's charging power (voltage × current) added up over the readings taken while the charge ran. It never replaces the headline value. How good it is depends entirely on how often the car was polled, so it comes with the evidence to judge it:
  - `energy_measured_samples` — how many power readings went into it. It is left out altogether with fewer than two.
  - `energy_measured_max_gap_s` — the longest gap between two readings. A reading a minute on a DC charger follows the power as it tapers; one every half hour on AC is fine while the power is steady and blind to anything in between.
  - `energy_measured_estimated_kWh` — the part that was filled in rather than measured. The readings only cover first reading to last, so the stretch before the first and after the last is filled in from the car's own start and end times, taking the power to have been what the nearest reading saw. From 2.0.0-beta05 it also includes any gap of more than an hour between two readings: the energy across it is a straight line between them, which is a guess (#508). An end more than an hour from the nearest reading isn't filled in (see the next attribute), with one exception: when the reading after a long gap came once the charge had already ended, the power is taken to have stayed as it was until the car says the charge ended. Before 2.0.0-beta05 it was taken to have slid down to nothing across the whole gap, which on a ZS EV charging overnight under Quiet Charging lost about 8 kWh of a 31 kWh charge.
  - `energy_measured_unseen_s` *(from 2.0.0-beta05, only there when it happened)* — how long, in seconds, the start or end of the charge was more than an hour from the nearest reading and so wasn't filled in at all. The measured figure is then too low by whatever went in during that time.
  - `energy_measured_ignored_zero_samples` *(from 1.3.0-beta14, only there when it happened)* — readings of exactly 0 kW that were left out. A car that says it is charging occasionally reports no power for one reading, with full power either side and the battery level still rising. Averaged in like any other reading, one of those took about 0.3 kWh off a 3.9 kWh charge on an MG4 EV Urban (#407). A zero is only left out when power is flowing again at the very next reading; two in a row, or one followed by a pause or the end of the charge, are real and are counted.

  This is energy going into the battery's terminals, so expect it a little above the SOC figure (some of it becomes heat in the pack) and still below what a wall charger reports.

Also in the attributes: `range_added_km` (with `range_start_km` / `range_end_km`), `soc_start_pct`, `soc_end_pct`, `soc_added_pct`, `duration_s`, `average_power_kW`, `method` (which figure was used), and the timestamps described below.

### Last Charge Energy (Measured)

*From 2.0.1-beta03. Tick **Last Charge Energy (Measured) sensor** in **Configure** to add it; it's off by default.*

The energy your charges took since the car was last driven, **measured** from the car's power readings, never estimated from the battery %. Made for the [Spritmonitor integration](https://github.com/matbott/home_assistant_Spritmonitor)'s charging log, which can use a car's "energy of the last charge" for charges your wallbox didn't measure (public charging, say), but not one worked out from the battery %.

- **What's measured:** the power readings taken through each charge, added up. On cars that report the on-board charger's input (the MG4 and MGS6), that's the **charger input**: what the car draws from the charger, the nearer figure to what a wallbox or a public AC charger counts. Otherwise, and on DC charging, it's the **battery**'s (the `energy_measured_kWh` attribute above). On one MGS6's home charges in December 2026, the battery figure came out 9–13% under the wallbox's meter, the charger input's about 3%: the difference is what the on-board charger loses.
- **Since the car was last driven:** the charges while it's parked are added up, so a night split into several bursts (Intelligent Octopus, say) is one figure, as Spritmonitor counts it. It changes as each charge ends, and the total is kept until the first charge after the car has been driven again.
- **Unknown** when a charge in it couldn't be measured: more than an hour without a reading (most charges during Quiet Charging hours), more than a quarter of it filled in rather than measured, or no power readings at all. Spritmonitor then sends nothing for it rather than a figure that's too low. It stays unknown until the next charge after a drive. A "charge" of under 1% with no readings (a few seconds at the start of a schedule) is ignored.
- **How good it is** depends on how often the car is read while charging: the charging interval (5 minutes by default) is plenty for a steady AC charge.

Attributes: `charges` (how many charges are in it), `measured_at` (`charger_input`, `battery`, or `mixed` when it's some of each), `first_charge_start`, `last_charge_end`, and `not_measured` (`gap_over_an_hour`, `mostly_estimated` or `not_measured`) when it's unknown. Each charge's own figures are on **Last Charge Energy (Estimated)**: `energy_measured_kWh` (battery) and, from 2.0.1-beta03, `energy_input_measured_kWh` (charger input) with the same `_estimated_kWh`, `_samples`, `_max_gap_s` and `_unseen_s` details.

**Duration and average power** come from the car's own record of the charge where possible (`duration_source: car`). The integration only notices a charge start or end when it next polls — on a 30-minute interval each edge can be up to 30 minutes late — so without the car's record a 28-minute charge could show as 1½ hours at a third of its real power. If the car's record doesn't clearly belong to this charge, the figures fall back to what the integration saw (`duration_source: polls`). Energy added is unaffected either way. A `mg_saic_charge_completed` event fires when a charge finishes, carrying the same data, so you can log or notify on it.

**Three duration sensors, three questions.** All are in minutes, and you can change the unit each is shown in (hours, seconds) in the entity's settings.

| Sensor | What it shows | When it changes |
|---|---|---|
| **Charging Duration** | The car's own counter for the stretch of charging now running. It starts again from zero if charging pauses and restarts. | At each poll while charging |
| **Charge Session Duration** *(from 1.3.0-beta11)* | The whole charge while it is still going: the stretches already finished plus the one running, pauses left out. When the charge ends it holds the total until the next charge starts. | At each poll while charging, then once more when the charge ends |
| **Last Charge Duration** *(from 1.3.0-beta10)* | The whole of the last completed charge: first start to end, less any pauses. During the next charge it still shows the previous one. | Once, when a charge ends |

**Charge Session Duration** is the one for a "charge in progress" dashboard. It can only move when the integration polls the car, so it steps at your charging polling interval rather than ticking along. While a charge is running it is the finished stretches plus what **Charging Duration** shows, so the two can be reconciled on a graph. Its attributes:

| Attribute | What it is |
|---|---|
| `in_progress` | `true` while a charge is open (including a pause), `false` once it has ended |
| `duration_s` | The exact figure in seconds |
| `paused_s` | Total of the pauses so far that the integration could measure. `0` when there have been none |
| `interruptions` | How many times charging has restarted. `0` when it hasn't. A restart that happens entirely between two polls can go uncounted, so read it as "at least" |
| `unmeasured_pauses` | *(from 1.5.0-beta3, only there when it happened)* How many of those restarts had a pause no poll saw, so its length isn't known. Those pauses aren't in `paused_s`, so the duration includes them |
| `charge_start_ts` | When the first stretch started, from the car's record |
| `charge_end_ts` | When the charge ended (only once it has) |
| `as_of` | The reading the figure was worked out from (only while in progress) |
| `duration_source` | `car`, `car_partial`, `polls` or `not_seen`, as described above and below |

A charge on a 30-minute polling interval that ran in four stretches (1413 s, 2857 s, 1559 s and 356 s, with three pauses of under a minute):

| Poll | Charging Duration | Charge Session Duration |
|---|---|---|
| 00:32 | 11 s | 11 s |
| 01:02 | 403 s | 1816 s |
| 01:45 | 21 s | 4291 s |
| 02:15 | 261 s | 6090 s |
| 02:46 (finished) | 0 | 6185 s |

The Charging Duration readings can't be added up to the total: each one is how far the stretch then running had got when the poll happened, and the stretch carried on after it.

**Last Charge Duration**'s attributes are the timing fields only: `duration_s` (the exact figure in seconds), `duration_source`, `charge_start_ts`, `charge_end_ts`, and `interruptions` / `paused_s` (and `unmeasured_pauses`, see below) when the charge paused. Both sensors read unknown until a charge has been seen. The `duration_s` attribute on **Last Charge Energy** is unchanged, so anything already using it keeps working.

**Which timestamps to read:**

| Attribute | What it is |
|---|---|
| `charge_start_ts` / `charge_end_ts` | When the charge itself started and ended, from the car's record. **These are the charge's start and end.** |
| `start_ts` / `end_ts` | When the integration's own readings were taken: the last one before charging began and the first one after it finished. `start_ts` is the reading the energy figure is measured from, so a car that sat plugged in waiting for its schedule can show a `start_ts` well before any charging happened. |

**Charges that pause and restart.** A car can stop and restart charging part-way through — some do it briefly as the battery nears full, and a smart charger can pause it too. Each time, the car restarts its own record (and its **Charging Duration** counter). From 1.3.0-beta9 the integration follows the charge across those restarts, so it is still reported as one charge:

- `charge_start_ts` is the first start, not the last restart.
- `duration_s` (and the **Last Charge Duration** and **Charge Session Duration** sensors) is the time spent charging: start to end, less the pauses the car reported.
- `interruptions` is how many times charging restarted, and `paused_s` the total of the pauses. Both are left out when there were none. A restart that happens entirely between two polls can go uncounted, so read `interruptions` as "at least".
- `unmeasured_pauses` *(from 1.5.0-beta3)* is how many of the restarts had a pause that no poll saw, typically overnight with [Quiet charging](power-management.md#quiet-charging), when the car is only polled at the start and end. The car's record shows it restarted, but not when it stopped, so the pause's length isn't known. It is left out of `paused_s` (before 1.5.0-beta3 such a charge showed `paused_s: 0`, which looked like a measurement), so the duration includes it.
- If the integration happens to look while the car is paused, the charge is kept open as long as the cable is still connected and the car hasn't reported **Charging Finished**. It ends when the car reports finished, when the cable is unplugged, or when it has stayed stopped for 20 minutes (in which case it is taken to have ended when it stopped). So a charge is reported once, with all of its energy, rather than as whatever came after the last pause.
- `duration_source: car_partial` means an earlier stretch began and ended between two polls, so the real start was never seen. The duration is then too short (**Last Charge Duration** carries the same `duration_source`, so you can tell), and `average_power_kW` is left out rather than overstated.

Before 1.3.0-beta9 only the last stretch was counted: a 1 h 44 min charge at about 5 kW, with two half-minute pauses, showed as 26 minutes at 19.8 kW (#262).

**Charges no poll saw.** *(From 1.4.0-beta3.)* A charge can start and finish between two polls: overnight with [Quiet charging](power-management.md#quiet-charging), or on a long polling interval. If the car was plugged in at the poll before, and the poll after finds the battery higher and the car's own record showing a charge that ended in between, the charge is still recorded:

- `reconstructed: true` on **Last Charge Energy**, and `duration_source: not_seen`.
- Energy and range added come from the battery % before and after, as for any charge.
- `charge_end_ts` is when the car says the charge ended.
- The duration comes from the car's record when it's believable *(from 1.4.0-beta6)*: it started after the poll before, and the energy over it is a real charging rate (22 kW or less). That record restarts whenever charging restarts, so it may still miss an earlier stretch: it's marked `duration_source: car_partial`, and there's no average power. One granny-charger night: 5 h 46 min, the whole charge.
- When the record isn't believable (an HS PHEV night where it covered only the last 4 minutes of a 1 h 47 min charge), there's no duration: `duration_source: not_seen`, and **Last Charge Duration** and **Charge Session Duration** read unknown.

Before 1.4.0-beta3 such a charge was not recorded at all, and Last Charge kept showing the previous one (#269).


### Battery Capacity (Measured Over Time)

*(BEV/PHEV, from 1.4.0-beta19)* This sensor shows how much energy your battery actually holds, worked out from your own charges. Its trend over months is the thing to watch for battery fade. **Estimated Range After Charging** can't show fade, because it moves with your driving, the weather and the target SOC.

**How it's measured.** At the end of each charge, the energy measured going into the battery (`energy_measured_kWh` on **Last Charge Energy**) is divided by the % added. For example, 25 kWh for 33% works out at 75.8 kWh for the whole battery. The sensor shows the average of the last five charges that count.

**Which charges count.** Only charges that can give a fair figure:

- at least 30% added — on a small charge, the battery percentage being whole numbers makes too much difference;
- at least three power readings during the charge;
- no more than a quarter of the energy filled in rather than measured (`energy_measured_estimated_kWh`). From 2.0.0-beta05 that includes any gap of more than an hour between readings;
- *(from 2.0.0-beta05)* no stretch at the start or end of the charge more than an hour from a reading (`energy_measured_unseen_s`).

Other charges are simply left out, so the sensor doesn't change. It reads unknown until the first charge that counts. On a 30-minute polling interval a long charge counts; a short top-up won't. With [Quiet charging](power-management.md#quiet-charging) the car isn't polled during the quiet hours, so a charge that runs into them mostly doesn't count, and one that starts in them has only a start and an end reading and doesn't count either. Before 2.0.0-beta05 a charge that ran into quiet hours could count, with a figure far too low (#508). On first install it starts from your last charge, if that one counts.

**Smaller charges add up.** *(from 2.0.0-beta08)* Charges too small to count on their own are kept, and count together once the ones since the car was last driven add up to 30%. Only the charging itself is added (each charge's own energy and % added), so any battery drain while it sat between charges doesn't count. Each of those charges still has to pass the other checks above, and one that doesn't is simply left out. The charges have to be within four days of the first. A charge of 30% or more still counts on its own. This is for charging that comes in parts: from a 3-pin socket following your solar, say, where 30% of a big battery can be 15 hours of charging spread over a weekend, and a charge paused for more than 20 minutes counts as finished. While charges are adding up, `adding_up_charges` and `adding_up_soc_added_pct` show how far they've got, and once they count, that entry in `recent_charges` shows how many charges it was made of (`charges`).

**Getting a steadier figure.** The energy is measured from the charging power at each poll, so the more often the car is polled while charging, the closer it follows the real charge. That matters most when the charging power goes up and down, as it does when following solar. Setting **AC Charging Update Interval** (in **Configure**) to 10 minutes, or even 5, makes the figure noticeably steadier. The car is awake while it charges anyway.

**Taking a charge out.** *(from 2.0.0-beta05)* If one charge gave a figure far from the others, the **MG SAIC: Remove a Charge from Battery Capacity** action (`mg_saic.remove_capacity_charge`) takes it out of the average. In **Developer Tools → Actions**, give it the charge's `charged_at` from `recent_charges` (and the VIN if you have more than one car). The sensor then averages the charges left. If that charge was one of the first five that **Battery Health (Estimated)** is measured against, or was in the average when you entered an official health %, that reference is set again once there are five charges in the average, from those charges. Asked for on #508.

| Attribute | What it is |
|---|---|
| `charges_in_average` | How many charges the state is averaged over (up to 5) |
| `recent_charges_kWh` | The figure from each of those charges, oldest first |
| `recent_charges` | *(from 1.6.0-beta05)* Each of those charges in full, oldest first: `charged_at` (when it finished), `soc_added_pct`, `energy_kWh` (measured going in) and `capacity_kWh`. Shows which charge moved the figure. From 2.0.0-beta08, `charges` too when it was several smaller charges added up |
| `adding_up_charges`, `adding_up_soc_added_pct` | *(from 2.0.0-beta08, only while it's happening)* Smaller charges since the car was last driven, and the % they've added between them, on the way to 30% |
| `last_charge_result` | *(from 2.0.1-beta01)* What happened to the last charge that finished: `counted`; `adding_up` (kept, and counts once the charges since the car was last driven reach 30%); or why it was left out: `gap_over_an_hour` (more than an hour without a reading, most often a charge during Quiet Charging), `mostly_estimated` (more than a quarter of the energy estimated), `under_30_pct`, `too_few_readings` (fewer than three), `not_measured` (no energy or % added recorded) or `out_of_range` (a figure no battery could give). Shown translated in the entity's attributes |
| `last_charge_at`, `last_charge_soc_added_pct` | *(from 2.0.1-beta01)* When that charge finished, and the % it added |
| `latest_charge_capacity_kWh` | The figure from the most recent charge that counted |
| `latest_charge_energy_kWh` / `latest_charge_soc_added_pct` | What that figure was worked out from |
| `latest_charge_at` | When that charge ended |
| `usable_capacity_kWh` | The usable capacity the integration uses for your car (**Total Battery Capacity**) |
| `percent_of_usable` | The measured figure as a % of that. **Not battery health** — see below |

**Reading it.**

- Expect a spread of a kWh or two between charges. The average smooths that out; a steady fall over months is what matters.
- It is measured at the battery, so it is a little below the pack size MG quotes and well below what your wall charger meters (see the next section).
- Cold batteries and very slow charges can read a little differently from warm, fast ones. Compare like with like over the seasons.
- `percent_of_usable` is a check on the usable capacity figure the integration holds for your car, **not a battery health figure**. The two numbers are counted differently: energy lost as heat inside the battery still counts as going in, and the car's 0–100% doesn't cover exactly its quoted kWh. So a healthy new battery often reads a little over 100% (105–110% is common). If it's far off on a new car, the usable capacity figure may be wrong for your model — see [Battery capacity override](#battery-capacity-override). For health, use [Battery Health (Estimated)](#battery-health-estimated).

### Battery Health (Estimated)

*(BEV/PHEV, from 1.5.0-beta1)* An **estimate** of your battery's health: how much it holds now compared with how much it held at the start, as a %. It's worked out by the integration from **Battery Capacity (Measured Over Time)**. Neither SAIC's API nor the iSmart app gives a health figure, so this is not a reading from the car, and it is not the same as a professional battery test or the figure MG would use for a warranty claim. Treat it as an early warning of the trend, not as an exact value.

**How it's worked out.**

- The average of your car's **first five** charges that count for Battery Capacity (Measured Over Time) is saved as its starting point, **100%**.
- After that, the sensor shows the latest five-charge average as a % of that starting point. A battery that held 98 kWh at the start and holds 93 kWh now shows 95%.
- Because the car is compared with itself, measured the same way every time, the quirks that push `percent_of_usable` over 100% cancel out.
- It never shows more than 100%. The average can wander slightly above the starting point from charge to charge, but a battery doesn't grow.
- Whole percentages only, as it's an estimate.

It reads unknown until five charges have counted. On first install, if Battery Capacity (Measured Over Time) already has five charges, they become the starting point straight away.

**Starting from an official reading.** If a dealer or a battery test has told you your battery's health, enter it in **Configure** as **Official battery health (%)**, ideally soon after the test. The sensor then shows that figure and follows your charges from there: it notes the five-charge average when you enter it (or once five charges have counted, if there aren't five yet) and scales from that. For example, 92% entered when the average was 70 kWh, and an average of 66.5 kWh later, shows 87%. Entering a new figure after a later test starts again from that one; clearing the field goes back to your first five charges. It's optional.

| Attribute | What it is |
|---|---|
| `estimate` | Always `true`: this is the integration's estimate, not a reading from the car |
| `source` | `measured` (starting from your first five charges), `official` (starting from the official reading you entered), or empty until there are enough charges |
| `current_capacity_kWh` | The latest five-charge average from Battery Capacity (Measured Over Time) |
| `reference_capacity_kWh` | The average it's compared with: your first five charges, or the average when you entered the official reading |
| `baseline_set_at` | When the first five charges were complete (`measured` only) |
| `official_health_pct` / `official_entered_at` | The official reading and when you entered it (`official` only) |
| `charges_until_baseline` | How many more charges need to count before there's a figure to compare with |

**Reading it.**

- It moves slowly and wobbles by a percent or two from charge to charge. Winter can read slightly high (see Battery Capacity (Measured Over Time) above). Watch the trend over months.
- For a car added to Home Assistant when it was already a few years old, 100% means "when the integration started measuring", not "when new". Entering an official reading fixes that.
- If it ever disagrees with a professional battery test, the test is right: enter its figure as the official reading and the sensor carries on from there.

### Working out your charging losses

A common question is why the energy your wall charger reports is higher than **Last Charge Energy**. It's not an error in either figure — they measure different things:

- Your charger meters what leaves the wall.
- This integration measures what arrives in the **battery**.

The difference is real energy, lost as heat in the cable, the charger, and the car's onboard AC-to-DC conversion. A gap of roughly 10–20% on AC charging is normal.

The integration can't calculate this for you, because it has no visibility of your charger — that data lives in whatever integration talks to your Ohme, Zappi, wallbox or clamp. But it gives you everything needed to work it out yourself, and the `mg_saic_charge_completed` event is the piece that makes it straightforward: it fires when a charge finishes and carries the session's exact start and end timestamps alongside the energy that reached the battery.

A minimal approach: record your charger's cumulative energy total when the car starts charging, then compare on the event.

```yaml
# Snapshot the charger's lifetime total when charging begins
automation:
  - alias: "Charge start - snapshot charger total"
    triggers:
      - trigger: state
        entity_id: sensor.YOUR_CAR_charging_status
        to: "charging_ac"  # Charging (AC); before 2.0.0 the state was "Charging (AC)"
    actions:
      - action: input_number.set_value
        target:
          entity_id: input_number.charger_total_at_charge_start
        data:
          value: "{{ states('sensor.YOUR_CHARGER_total_energy') | float(0) }}"

# Work out the loss when the charge completes
  - alias: "Charge complete - calculate losses"
    triggers:
      - trigger: event
        event_type: mg_saic_charge_completed
    actions:
      - variables:
          wall: >
            {{ (states('sensor.YOUR_CHARGER_total_energy') | float(0))
               - (states('input_number.charger_total_at_charge_start') | float(0)) }}
          battery: "{{ trigger.event.data.energy_added_kWh | float(0) }}"
      - action: logbook.log
        data:
          name: "Charge efficiency"
          message: >
            {{ battery | round(2) }} kWh to battery from
            {{ wall | round(2) }} kWh at the wall
            ({{ (100 * battery / wall) | round(1) if wall > 0 else 'n/a' }}%)
```

Replace the entity IDs with your own. If your charger reports **per-session** energy rather than a lifetime total, skip the first automation entirely and read that sensor directly in the second.

**Worth knowing before you trust a single number:**

- **Efficiency is not a constant.** It varies with ambient temperature, charging current, whether the battery needed heating, and how long the charge spent tapering at low power near the end. One session tells you very little; an average across many tells you something useful.
- **Only count charges at the charger you're measuring.** A session away from home will show a huge apparent loss, because your home charger recorded nothing while the battery gained energy.
- **Timing isn't exact.** Your charger may draw for a short period after the car reports the charge finished, so expect a little noise per session.

If you want the battery-side figure on its own rather than per charge, the **Battery Energy** sensor reports how much energy is in the pack at any moment.

The same figure is also published as its own **Last Charge Range Added** sensor. Prefer that one for dashboards: sensor states are converted to your Home Assistant unit system (so miles on an imperial setup), whereas attribute values never are — the `*_km` attributes below are always kilometres regardless of your settings.

**Added Electric Range** shows the electric range a charge added, in kilometres as the car reports it, taken straight from the car rather than calculated. Support varies by model and there is nothing the integration can do about that: an MG IM5 reports it and keeps the figure between charges, while an MGS6 and an MG HS PHEV report `0` throughout a charge with everything else reporting healthily.

Where the car doesn't populate it the sensor reads unknown rather than `0`, so an absent field no longer looks like a working sensor reporting nothing. If yours shows a value, it is the car's own figure; if you want a number that works regardless of model, use **Last Charge Range Added** instead, which is measured across the charging session.

**Estimated Range After Charging** shows the range you'll have when the current charge finishes. The car usually works this out itself, but some models never do: on an MG HS PHEV the field stays at `0` throughout a charge, as does its discharging equivalent, so that car appears not to compute range estimates at all.

Where the car gives no usable figure, the integration projects one instead, from the electric range and battery percentage the car does report, scaled to whatever the charge is heading for — the target SOC where one is set, or 100% where there isn't. It needs no battery capacity, so a [capacity override](#battery-capacity-override) has no effect on it. Checked against a car reporting both: 257 km at 51.7% with an 80% target projects to 398 km, where the car itself said 410.

**What it's made of:** it's the range the car expects once charged to your **target SOC**, in effect *electric range ÷ battery % × target %*. So it moves when the target changes, not just when the battery does. On an MGS6, setting the target from 80% to 100% took it from 394 to 508 km (245 to 316 mi) in the same second, and setting it back took it from 500 to 389 km (311 to 242 mi).

**Between charges** *(from 1.4.0-beta19)*: the car keeps recalculating this figure as you drive, from its latest range per 1% of battery (which changes with speed, temperature and heating) and whatever the target is now. So it used to drift and wobble between charges, which could look like lost range (an MGS6 went from 508 to 377 km (316 to 234 mi) overnight on a target change and one long, cold drive; an IM6 wobbled between 520 and 591 km (323 and 367 mi) through a day's driving). Now, once the car is unplugged, it **keeps the figure from when it was last plugged in** until you plug in again, and then follows the car as before. It's kept through a restart. The attributes say what the figure was made of:

| Attribute | Meaning |
|---|---|
| `basis` | `plugged_in` while the car is plugged in and the figure follows it; `last_charge` while unplugged and it's held |
| `electric_range_km` | The electric range at that point (km) |
| `soc_pct` | The battery % at that point |
| `target_soc_pct` | The target SOC it was worked out for |
| `as_of` | When that figure was last updated |

If the car is unplugged when you first install this version, the figure at that moment is kept until your next charge.

**It isn't a battery health measure.** The car's range per 1% depends on recent driving, so the same healthy battery shows quite different figures in summer and winter. To track the battery itself, use [Battery Capacity (Measured Over Time)](#battery-capacity-measured-over-time), which measures the usable capacity on each big charge, and [Battery Health (Estimated)](#battery-health-estimated), which turns that into a %.

A `source` attribute says which you're looking at: `reported` when it's the car's own figure, `estimated` when it's ours, or `stale` on the rare poll where neither is available and the last good figure is being held. The car's figure is always preferred when it's live; the moment the car stops providing one — including flagging its existing figure as no longer valid — the sensor switches to the projection rather than continuing to display whatever the car last said. The projection is skipped below about 12% battery, where a percentage point of noise swings the result too far to be useful, and the sensor reads unknown rather than guessing. On a car with no target SOC the estimate assumes a charge to full, so it will read optimistically if you unplug early.


`range_added_km` is the electric range the charge added, measured across the session. Note this is *not* the same as the **Added Electric Range** sensor, which exposes the API's own `chrgngAddedElecRng` — a live counter that runs during a session and resets when it ends, and which on the cars observed so far stays at 0 throughout. The range delta here is derived from the electric range reading at each boundary instead.

Note the energy figure is measured **at the battery**, so it will read lower than a wall meter or smart charger, which also pay for charger and cable losses. A charge that delivers less than 0.5% is ignored (that's the small percentage rebound the pack reports after a drive, not a charge), and a session left open more than 48 hours is abandoned rather than reported. A charging-data dropout is never mistaken for the end of a charge — on some cars the charging endpoint goes quiet the moment a session completes.

**Last Trip** sensors are populated when a drive ends (the car powers off). Distance and electric energy come from the car's own cumulative counters (`Mileage Since Last Charge` / `Power Usage Since Last Charge`), diffed between one trip and the next — so they match the car's own measurements and don't depend on exactly when the trip was detected. (For non-charging models, distance falls back to the odometer.) A charge between trips is handled automatically (the counters reset). A trip is one power-on to power-off, so a journey with a stop in the middle counts as two trips.

**A trip's energy is the drive only** *(from 1.4.0-beta13)*. The car's energy counter keeps counting while it's parked: keeping the 12 V battery topped up, battery management, and climate run while parked. Until beta13 a trip's energy was measured from the end of the *previous* trip, so everything used while parked in between was counted against the next drive. After a long time parked, especially before a short drive, **Last Trip Efficiency** read far worse than the drive really was: a MG IM6 showed 35 kWh/100km after 18 hours parked. Now a trip's energy runs from the reading taken when the car is switched on, and the time parked before it is left out and shown on its own:

| Attribute | Meaning |
|---|---|
| `parked_before_kWh` | energy the car used while parked between the previous trip and this one; it's no longer part of the trip's figures. The total for the whole time since the charge is **Parked Energy Since Last Charge**. |
| `energy_includes_parked` | `true` when the trip's first reading came after the car had already moved, so the start of the drive can't be told apart from the time parked. The energy is then measured from the end of the previous trip, as before, and includes the parked time. |

Trip distance is unchanged, and so is any trip HA pieced together afterwards (`retrospective`).

**Plugging in ends the trip** *(from 1.3.0-beta12)*. Some cars stay "on" for a few minutes after you park, long enough to plug in and start charging before the power-off is seen. The battery level at the end of the trip was then read after charging had raised it, so the energy used came out at nothing (or less) and the trip had no efficiency (#407). Now:

- If the car is still on when the cable is first seen connected, the trip is closed there and then (`closed_at_plug_in: true`).
- If charging has already begun by the time the trip is closed, the battery level is taken from the last reading of that trip with no cable in, when that is lower (`end_soc_before_charging: true`). The distance still comes from the closing reading, since the car hasn't moved.
- No trip is opened while the cable is in, so sitting in the car with it switched on at a charger isn't a trip.

The battery level before charging is only as recent as the last poll before you plugged in, so on a long polling interval the last few minutes of the drive can be missing from the energy figure.

Because the counters aren't always trustworthy (see below), `Last Trip Distance` and `Last Trip Efficiency` also expose the counter-only and odometer/SOC-only figures **independently**, as attributes, alongside the primary (counter-preferred) value — so you can compare them directly for any trip: `distance_km_counter` / `distance_mi_counter` and `distance_km_odometer` / `distance_mi_odometer` on Last Trip Distance; `energy_kWh_counter` / `efficiency_km_per_kWh_counter` / `efficiency_mi_per_kWh_counter` / `consumption_kWh_per_100km_counter` / `consumption_kWh_per_100mi_counter` and the equivalent `_soc` set on Last Trip Efficiency. The counter figures are shown raw/unfiltered, even on a trip where the primary figure discarded them (see `counter_reset_detected` below) — seeing what the counter actually reported is itself useful.

On some cars, the since-charge counters occasionally reset on their own without an actual charge. If that happens mid-trip, the primary trip figure falls back to the odometer for distance and to the battery-percentage change for energy, and carries a `counter_reset_detected` attribute so it's visible when this happened.

If a drive is never seen live — the car wasn't polled while it was powered (a short trip that fell between polls, or a missed vehicle-start message) — the trip is reconstructed afterwards from the odometer movement once the car is next seen parked. These reconstructed trips carry `retrospective: true` and `timing: approximate` attributes, because the exact start/end times aren't known and several short hops in the same gap may be merged into one. If a trip ever gets stuck "open" (its power-off was missed), it's force-closed automatically so it doesn't block new trips.

The `Last Trip Efficiency` (BEV/PHEV) and `Last Trip Fuel Economy` (ICE/HEV/PHEV) sensors carry the full breakdown of the last drive in their **attributes**: distance, SOC used, energy in kWh, fuel used, duration, and both metric and mi/kWh figures. A `mg_saic_trip_completed` event also fires for each completed trip (with the same fields), so automations and the logbook can keep a full history without any single sensor holding a list.

Notes and limitations:
- **Units are switchable per entity.** The efficiency sensors use Home Assistant's `energy_distance` device class, so you can switch each one between **km/kWh, mi/kWh and kWh/100km** in its settings — the same way Mileage switches between km and miles. Fuel economy is reported in **L/100km**; since HA has no fuel-consumption unit conversion, **UK and US mpg are provided in that sensor's attributes**.
- SOC and fuel level are whole-number percentages, so figures for very short trips are coarse.
- **Trips under 2 km (1.2 miles) have no headline efficiency** *(from 1.3.0-beta12)*. The odometer moves in whole kilometres on the cars seen so far, including UK cars set to miles, so a trip's distance can be out by up to 1 km (0.6 miles) either way. A "1 km" trip is anything from just over 0 to just under 2 km (1.2 miles), and the ratio is noise: two such trips on one car came out at 2.7 and 9.43 km/kWh (1.7 and 5.9 mi/kWh). Above that the figure is shown, but treat it as rough on anything under about 5 km (3 miles), where the same 1 km can still be a fifth of the trip or more. `Last Trip Efficiency` reads Unknown for such a trip and the attributes carry `short_trip: true`. Distance, SOC used and energy are still there, and so are the `*_soc` / `*_counter` efficiency figures if you want them anyway.
- Trip *duration* is measured to the poll that detects shutdown, so treat it as approximate.
- Fuel figures in litres / L per 100 km need a per-model tank size; until one is set for a given model, the fuel sensor reports **fuel % used** but not litres, L/100km or mpg.
- A rise in SOC or fuel level across a trip isn't automatically treated as a charge or refuel — a PHEV/HEV's engine or regen can genuinely raise SOC net across a drive with nothing plugged in at all, and that's shown as the trip's actual figure rather than hidden. `charged_during_park` is only set when a completed charge recorded by the integration actually overlaps the trip's time window — real evidence, not an inference from SOC alone. There's no equivalent tracking for refuelling — the car reports no "refuelling" state, so a refuel leaves no trace beyond the level going up. Fuel is therefore judged on magnitude instead: a rise of **5 percentage points or more** can't be sender noise, so it's treated as a refuel, `refuel_detected` is set, and the fuel figures are omitted rather than shown wrong. A smaller rise is most likely slosh (fuel senders move by a point or two on hills and cornering), so the raw figure is reported honestly and no refuel is claimed.

This matters if you refuel shortly after setting off: some cars hold a single trip open across a short stop, so the whole refuel lands inside the trip. Without this, a four-mile drive with a fill-up in it reported *"fuel used: −48%"* — technically the start-minus-end figure, but dominated entirely by the refuel rather than by anything the car burned.

> **Renamed in 1.2.9-beta6:** this attribute was previously `refuelled_during_park`. Nothing about it ever examined whether the car was parked — it compares the fuel level at the start of the trip against the end — so the old name was misleading on exactly the cars where it matters most. If you template against it, update the name.
- When a value can't be computed yet, the efficiency sensors read **Unknown** rather than Unavailable — e.g. `Efficiency Since Last Charge (Driving and Parked)` or `(Driving Only)` while charging or right after a charge (0 km driven since), or `Last Trip Efficiency` for a trip where a charge spanned the drive. The sensor's attributes still show the breakdown so you can see why.

### Journey Distance

*(from 1.3.0-beta12)* The car keeps its own distance for each journey, and this sensor shows it. It is in your Home Assistant distance unit.

- It starts from 0 when the car is switched on for a new journey.
- It counts up during the drive, in step with the odometer (whole kilometres on the cars seen so far, so about 0.6 miles at a time).
- It holds its final value after the car is switched off.
- It goes back to 0 at the start of the next journey, **and when charging starts**.

So it is "this journey so far" while driving and "the last journey" afterwards, until the next journey or the next charge. For a figure that is kept after a charge, use **Last Trip Distance**.

The car's journey number is in the `journey_id` attribute. It goes up when a journey starts (occasionally by more than one).

The sensor is created on any car that reports the field. If yours doesn't have it after updating, the car isn't sending it.

### Negative charging power and current

**Charging Power** and **Charging Current** go negative when the battery is giving power out rather than taking it in: V2L, or a two-way charger powering your home.

While the car says it is **charging** (Charging Status *Charging*, *Charging (AC)*, *Charging (DC)*, *Charging Finished* and similar), negative readings are shown as **0**. Some cars report small negative values around the start and end of a charge, and showing those as a discharge would be wrong. With Charging Status **V2X Discharging**, negative values are always shown.

Some cars report a charging status the whole time they are discharging. An MG4 discharging 15–18 A (about 4–6 kW) through a two-way DC charger reported **Charging (DC)** throughout, so both sensors read 0 while the battery fell 7–11% an hour (#442).

If your car does this *(from 1.4.0-beta16)*:

1. Under **Configure**, tick **Negative charging values switch**. This adds a **Negative Charging Values** switch to the device, among its configuration entities.
2. Turn the switch **on**. Charging Power and Charging Current then show negative values exactly as the car reports them, however small, whatever the Charging Status says. **Off** shows negative readings as 0 while the status says charging, as before.

Both are off by default. The switch takes effect straight away and is kept through a restart, and you can flip it from an automation, for example on while your two-way charger is discharging. Unticking the option removes the switch and goes back to showing 0.

This only changes what the two sensors show. The charge records (**Last Charge Energy** and the rest) only ever count energy going in, so a discharge is never recorded as a charge either way.

### V2L (vehicle-to-load)

*(From 1.5.0-beta12.)* If your car can power things through a V2L adapter in the charge port, tick **Has V2L** in the integration options. It adds:

| Sensor | What it shows |
|---|---|
| **V2L Discharge Remaining Time** | Minutes the car says V2L can keep going at the present load. 0 when it isn't discharging. It's the car's own rough estimate and jumps as the load changes: on an MGS6 it read 860 then 479 within 17 seconds of a kettle going on. With little or no load it can read 1020 (17 hours), which looks like the most the car will show |
| **V2L Range At Discharge Limit** | The range you'll have left when V2L stops at the discharge limit set on the car. Taken only while the car is discharging; otherwise it keeps the reading from the last discharge, including across restarts. Before your car has been seen discharging it shows the car's figure unconfirmed. The `confirmed_by_discharge` attribute says which you're seeing |
| **V2L Output Voltage** / **Current** / **Power** | What V2L is supplying. 0 when it isn't discharging. Only on models with the Charger Input sensors (MGS6, MG4 Electric), as they come from the same readings on the same scales |

Checked on an MGS6 on 8 Nov 2026 with the iSmart app's traffic captured, at 78% charge with a 2.5–3 kW kettle plugged in:

- the output read 220 V, 11.6 A and 2.55 kW while the kettle boiled;
- range at the discharge limit read 206, 134 and 60 km (128, 83 and 37 miles) with the limit at 60, 40 and 20%.
- once the discharge stopped, the car sent 63 and 178 km (39 and 111 miles) in turn for range at the discharge limit. 178 matches no limit that was set, which is why the sensor only takes the figure while discharging.
- the discharge limit itself isn't sent by the car or shown in the iSmart app, so there's no sensor for it.

While V2L is discharging, the **Charger Input** sensors show the same voltage and current, because the readings come from the same side of the on-board charger.

**MG4 Electric** (checked by an owner with a smart plug on the adapter, #484, Nov 2026):

- with a 2 kW heater the car read 8.0 A, 222 V and 1.78 kW, against 8.4 A, 220.8 V and 1.86 kW at the plug, so the scales are right;
- at light loads the car itself reports too little current: with the same heater on low (0.81 kW, about 3.6 A at the plug) it read 1.8–2.2 A and 0.40–0.49 kW, roughly half. That isn't a fixed ratio or offset, so it can't be corrected without making higher loads wrong. Treat V2L Output Current and Power on an MG4 as low when the load is under about 1 kW;
- V2L only runs with the ignition on;
- SAIC's cloud took between about 2 and 15 minutes to report the discharge;
- V2L can't be controlled remotely: the test action's **stop** was refused with code 4 with the ignition off and on, and with the car awake, and **set_limit** was accepted but changed nothing (Nov 2026). The MG4's iSmart app has no V2L section either.

**Charging Status during V2L** (MGS6 and MG4 Electric):

- **V2L Adapter Connected**: the adapter is in the port and nothing is being discharged. This status code (11) was shown as *Super Offboard Charging* before 1.5.0-beta12. Other models may use it for something else; if yours shows it when no V2L adapter is plugged in, please open an issue.
- **V2X Discharging**: discharging.
- **V2X Discharge Stopped**: after a discharge has been stopped.

**Charging Gun State during V2L** *(from 2.0.0-beta09)*: the car reports the charging gun connected while a V2L adapter is in the port, which is true, but looks like "plugged in to charge" to an automation. Its `v2l_adapter` attribute is `true` when Charging Status is any of the three above, and `false` otherwise, so automations can tell a charger from a V2L adapter.

**Polling:** from 1.5.0-beta12, *V2X Discharging* and *V2L Adapter Connected* each have their own polling interval, 30 minutes by default, for every car, whether or not Has V2L is ticked. Before, they were polled every 5 minutes. See [Polling while discharging](power-management.md#polling-while-discharging-v2l-and-two-way-chargers). An MG4 on a two-way charger reports Charging (DC) instead, so it isn't covered (see the same page).

**Charging Port Lock and V2L** (MGS6): starting V2L locks the charge port, and unlocking the port while V2L is running ends the discharge.

Starting and stopping V2L from Home Assistant isn't available as a control. *(From 2.0.0-beta09)* there's a test action to try the commands on your car: **MG SAIC: Send V2X Command (Test)** (`mg_saic.send_v2x_command`). In **Developer Tools → Actions**, choose `stop`, `start` or `set_limit` (with `limit_pct`, the battery % discharging stops at), and it sends that one command and shows the car's full reply. It's logged too. If the car or SAIC refuses, the reason is shown, and it's recorded on **Command Errors**.

What's known so far (Nov 2026):

- **MG4 Electric:** not supported. The car refuses **stop** (code 4) and ignores **set_limit**; see above.
- **MGS6:** the iSmart app has no V2L or discharge section, so it's unlikely to accept the commands. Not yet tried with the test action.
- **Other models** (for example the IM range): unknown. If your car's app can start, stop or limit V2L, please try the test action and post what happens on [#484](https://github.com/townsmcp/mg-saic-ha/issues/484), with your model, whether V2L was running and whether the ignition was on. If a model turns out to accept them, they'll become a proper switch and limit control for it.

**The discharge limit may be coded differently from the charge target.** `set_limit` sends the charge target's codes (40–100% in tens, code 1 = 40%), as the client library does. But an MG4 reported its discharge limit as `imcuDschrgTrgtSOCDspCmd: 2` while its screen showed 30%, where code 2 is 50% for the charge target. So for the discharge limit the same code seems to mean 20 points less (2 = 30%, probably 1 = 20%), and `set_limit` probably asks for 20 points less than the % you pick. Check the car's screen if you try it.

### Sensors that depend on the model

Some of what the car sends means different things on different models, or is on a different scale. Showing those readings everywhere would give wrong numbers on some cars, so each of these sensors only exists on models where the reading has been checked against the real car.

| Sensor | Models | What it is | How it was checked |
|---|---|---|---|
| **Requested Charging Current** | MGS6 EV | The current the battery is asking the charger for, at the pack's voltage. Compare it with **Charging Current**, not with the amps a wall charger shows. Reads 0 when not charging | Read 5.1–5.25 A beside a Charging Current of 5.0–5.4 A |
| **Charger Input Voltage** | MGS6 EV, MG4 Electric *(from 1.4.0-beta15)* | Mains voltage at the on-board charger (AC charging) | MGS6: 234–240 V with the wall charger showing 238 V. MG4: 230–234 V on a home charger |
| **Charger Input Current** | MGS6 EV, MG4 Electric *(from 1.4.0-beta15)* | Mains current into the on-board charger (AC charging) | MGS6: 10.2 A with the wall charger showing 10.5 A. MG4: 29.6–30 A on a 32 A home charger |
| **Charger Input Power** | MGS6 EV, MG4 Electric *(from 1.4.0-beta15)* | The two above multiplied, and by √3 when AC charging at 300 V or more: on three phases the car reports the voltage between phases and the current per phase. A three-phase supply with 230 V between phases (Norway, for example) isn't recognised and reads too low. Compare it with **Charging Power** (what reaches the battery) to see what the on-board charger loses | MGS6: 2.43 kW with the wall charger showing 2.5 kW. MG4: 6.75–6.95 kW in, 2–4% below the charger's own figure in seven steady single-phase readings, with 92–94% of it reaching the battery. Not yet compared with a charger on three phases |
| **Handbrake** *(binary sensor)* | MG HS PHEV | Parking brake on / off | On when parked, off when driving, in an owner's logs |

Why not everywhere:

- **Requested Charging Current:** the same raw value means about 5 A on an MGS6 and would have to mean about 16 A on an HS PHEV, so there is no one scale. On an MG4 it fits neither, so it isn't shown there either.
- **Handbrake:** an MGS6 and an MG4 both report "off" whether they are parked, driving or charging.

**Want one of these on your model?** Open an issue with a debug log that covers the car doing the thing (charging on AC with your charger's own current and voltage noted, or parked then driving for the handbrake). That is what is needed to add it.

### 12V battery voltage

**Ancillary Battery Voltage** is the 12V battery's voltage as the car reports it. On most models that figure can be used as it is: on an MGS6 it stays within 0.1 V of a monitor fitted to the battery.

The **MG4 EV Urban** (series `AH4EM`) reports about 3 V low — 9.5 V for a healthy battery at rest. From 1.3.0-beta14 the sensor is corrected on that model (reported × 0.82 + 4.85), which is within 0.09 V of a monitor on the battery across 16 readings taken parked, driving and on AC and DC chargers (#407, @hoffeck). The sensor's attributes say so:

- `corrected` — `true`
- `correction` — what was applied
- `reported_voltage` — the car's own figure, untouched

Two moments where even the corrected figure is off by up to a volt, because the car's own figure has not caught up with the battery yet: the first poll after the car is switched on, and a poll while a DC charger is still at "Connecting". The next poll is right again.

The **Reachability** sensor keeps the car's own figure in `reported_battery_voltage` and, on a corrected model, adds `corrected_battery_voltage` beside it.

If your model reads wrong too, the same fix needs the same evidence: a monitor on the battery and a dozen or so pairs of readings, with what the car was doing at the time.

### BINARY SENSORS
 
#### Doors
- Door Front Left / Door Front Right *(named "Driver"/"Passenger" logically, but labelled by physical side — automatically swapped for RHD vs LHD vehicles)*
- Door Rear Left / Door Rear Right *(not present on 2-door models, e.g. MG Cyberster)*
- Bonnet Status
- Boot Status
#### Windows
- Window Front Left / Window Front Right
- Window Rear Left / Window Rear Right *(not present on convertibles with no rear glass, e.g. MG Cyberster)*
- Sunroof Status *(if equipped)*
- Ventilation *(reflects ventilation started from Home Assistant — see [Window Control](controls.md#window-control))*
#### Lights
- Dipped Beam Status
- Main Beam Status
- Side Light Status
#### Other
- Engine Status
- HVAC Status *(the AC/climate running state — see states table for what "on" actually covers)*
- Lock Status *(⚠️ reports on/off, not Locked/Unlocked — see Entity States Reference)*
- Wheel Tyre Monitor Status *(a "problem" sensor: on while the car itself warns about a tyre. From 1.6.0-beta06 it follows the car's per-tyre warnings, and `warning_tyres` says which tyre — see [Wheel Tyre Monitor Status](#wheel-tyre-monitor-status))*
- Tyre Pressure Low *(from 1.6.0-beta04; on when any tyre is below the threshold set under Configure — see [Tyre Pressure Low](#tyre-pressure-low))*
- Charging Gun State *(BEV/PHEV only)*
- Handbrake *(from 1.3.0-beta12; **MG HS PHEV only for now** — see [Sensors that depend on the model](#sensors-that-depend-on-the-model))*
### EVENTS
 
- **Command Errors** — a single event entity with four possible event types:
  - `command_error` — fired when a remote command (lock, AC, charge, etc.) fails.
  - `command_rejected` — fired when SAIC refuses a command (return code 8) without saying why in terms of a limit or the locks, e.g. *"Request failed. Please check the vehicle status and try again."* It usually clears by itself: try again in a minute. The event quotes SAIC's own response.
  - `command_limit_reached` — fired only when SAIC's response says the vehicle's remote-command allowance has been used up, or *(from 1.5.0-beta9)* tells you to restart the car with the physical key, e.g. *"Too frequent operations. Please use the physical key to restart the vehicle…(71)"* (#470).
  - `vehicle_not_locked` — fired when a command is refused because the vehicle isn't locked.
  *(From 1.5.0-beta6)* every failed command also gets a persistent notification, whichever way it was sent; see [Troubleshooting](troubleshooting.md). Use this in automations to get notified when a command does not go through; the command itself doesn't raise an error, so to have an automation react to its own command failing, see [Acting on a failed command in an automation](troubleshooting.md#acting-on-a-failed-command-in-an-automation). Alongside the original `source` and `error` attributes (still present), each event now also carries readable ones: `action` (what was attempted, e.g. "Setting HVAC mode"), `reason` (a plain-English explanation, e.g. "The car couldn't be reached…"), and `code` (the SAIC return code where applicable, e.g. `4` or `8`).
### DEVICE TRACKER
- Latitude
- Longitude
- Elevation (Altitude)
- HDOP
- Satellites
- Heading *(numeric, `raw_heading` attribute)*
- Heading *(cardinal direction, e.g. N/NE/E/SE/S/SW/W/NW, `heading` attribute)*
- Position time *(`position_time` attribute, from 2.0.0-beta12)*: when the car took the position, from the car's own GPS clock (UTC). The car keeps sending its last position when it has no GPS fix, so this shows how old the position really is (#519).
- GPS status *(`gps_status` attribute, from 2.0.0-beta12)*: `no_signal`, `time_fix`, `2d_fix` or `3d_fix`. With `no_signal` (or `satellites: 0`), the position is the last one the car had, not where it is now. The car icon in the iSmart app's map shows the same position; the blue dot is your phone.
### SWITCHES
- Charging Start/Stop
- Battery Heating *(if equipped)*. The car decides whether the pack needs heating. If it says no, you get a notification and a Command Errors event with its reason, for example *the battery pack doesn't need to be heated* (from 1.6.0-beta01). The iSmart app shows the same: "Battery pack does not need to be heated". The switch's `last_refusal_reason` and `last_refusal_time` attributes keep the last one, and `stop_reason` shows why heating stopped when the car says.
- Battery Heating Schedule *(if equipped — enables/disables the daily timed battery heating; set the time with the Battery Heating Schedule Time entity)*
- Front Defrost
- Rear Window Defrost
- Heated Seats *(if equipped)* — four independent switches: Front Left, Front Right, Rear Left, Rear Right. Front seat switches apply the level chosen in that seat's Level select (defaulting to Low if the select is Off); rear seats are on/off. See [Heated Seats](controls.md#heated-seats).
- Heated Steering Wheel *(if equipped — enable "Has Steering Wheel Heat" in options. Only where the iSmart app can turn the steering wheel heating on remotely: confirmed on the MGS6; the 2023 MG4 Electric doesn't support it, and rejects the command with return code 4 (#463))*
- Sunroof *(if equipped — currently non-functional on tested models; see note below)*
- Charging Port Lock *(⚠️ "on" means locked — see Entity States Reference)*
- Holiday Mode *(slows polling to reduce wake-ups / 12V drain while the car is left for long periods, or at the dealer — see [Holiday mode](power-management.md#holiday-mode). Attributes `until` and `fully_quiet`)*
- Holiday Mode Fully Quiet *(from 1.5.0-beta4 — while Holiday Mode is on, no live polls at all, even with the car switched on or charging; Update Vehicle Data and commands still reach the car. Its `active` attribute says whether it's in effect, i.e. Holiday Mode is on too — see [Holiday mode](power-management.md#holiday-mode))*
- Negative Charging Values *(only with **Negative charging values switch** ticked in the options — on means Charging Power and Charging Current show negative values even while the status says charging; see [Negative charging power and current](#negative-charging-power-and-current). From 1.4.0-beta16)*
- Quiet Charging *(only with **Quiet charging** ticked in the options — on means scheduled polls read SAIC's stored status instead of waking the car; see [Quiet charging](power-management.md#quiet-charging). Was **Quiet Hours Live Polling**, the other way round, before 1.4.0-beta5)*
> **Sunroof note:** the sunroof switch and status are retained but are currently non-functional on tested models (e.g. MGS6 EV), where the SAIC API always reports the sunroof as closed regardless of its real position and no working control command has been identified. The option is off by default. It may be revisited if MG adds sunroof support to the iSmart app.
### BUTTONS
- Trigger Alarm
- Update Vehicle Data
- Open Boot *(momentary — releases the boot/tailgate latch; with **Has Power Tailgate** ticked, opens a powered tailgate instead)*
- Close Boot *(only with **Has Power Tailgate** ticked, from 1.5.0-beta10)* — closes a powered tailgate. See [Boot (power tailgate)](controls.md#boot-power-tailgate).
- Ventilate Windows / Open Windows / Close Windows *(if "Has Window Control" is enabled in options)* — act on all four door windows together. "Ventilate" cracks them open a few centimetres (mirroring the iSmart app's Ventilation feature); "Open" fully opens; "Close" closes. See [Window Control](controls.md#window-control).
### LOCK
- Lock entity for door lock/unlock
  *(There is no separate lock entity for the boot/tailgate. Use the Open Boot button, plus Close Boot if your car has a power tailgate.)*
### CLIMATE
- AC Control Climate entity
  * Temperature
  * Fan Speed *(most models)* **or** HVAC mode + Preset *(mode-select models, e.g. MG S9 PHEV — see [Climate Control](controls.md#climate-control))*
  * HVAC mode (Cool / Fan Only / Off, plus Heat on models with a heater — the MG4 Electric, and mode-select models that support it)
### SLIDERS
- Target SOC *(shown only on models where the iSmart app supports it)*
### SELECT
- Charging Current Limit
- Heated Seat Front Left Level / Heated Seat Front Right Level *(if equipped)*
- Scheduled Charging Mode *(BEV/PHEV — Disabled / Until Target SOC / Until Scheduled Time. Selecting a mode sends one command applying the mode together with the Scheduled Charging Start/End times)*
### TIME
- Scheduled Charging Start / Scheduled Charging End *(BEV/PHEV — the charging window, shown as in the iSmart app. Changing these does **not** send a command; the window is applied when you change the Scheduled Charging Mode select, so adjusting both times costs a single command. From 1.4.0-beta22 a `source` attribute says whether the time shown is the car's or one waiting to be sent, and `car_time` shows the car's — see [Scheduled Charging](controls.md#scheduled-charging))*
- Quiet Charging Start / Quiet Charging End *(only with **Quiet charging** ticked in the options — when Quiet Charging turns on and off, in your Home Assistant timezone; see [Quiet charging](power-management.md#quiet-charging))*
- Battery Heating Schedule Time *(if equipped — the daily start time for scheduled battery heating, shown in your Home Assistant timezone. Changing it while the schedule is enabled pushes the new time to the vehicle immediately; otherwise it is held locally until the Battery Heating Schedule switch is turned on)*
### DATE AND TIME
- Holiday Mode Until *(from 1.5.0-beta4 — when Holiday Mode turns itself off, in your Home Assistant timezone. Unknown when not set. Cleared when Holiday Mode turns off — see [Holiday mode](power-management.md#holiday-mode))*

**Note: Actions (Services) can be accessed and activated from the Actions menu under Developer Tools.**
![image](https://github.com/user-attachments/assets/14be0d41-ae65-4738-8bc0-5b0f743c290f)
 
 

## State values from 2.0.0

> ⚠️ **Breaking change for automations and templates** *(from 2.0.0-beta19, #537)*

Home Assistant can only show a state or a select option in your language when the value is a *key* (lower case, like `charging_ac`), with the words in the translation files. Until 2.0.0, the text sensors and selects below reported English words, so they couldn't be translated. From 2.0.0 they report keys.

- **Dashboards read the same.** In English the labels are the words the entities always showed ("Charging (AC)", "Low"); in Dutch, Spanish, French, Portuguese and Thai they're translated.
- **Automations, scripts and templates** that compare against the old words need the keys instead: `to: "Charging (AC)"` becomes `to: "charging_ac"`, `{{ is_state('select.mg_mgs6_ev_heated_seat_front_left_level', 'Low') }}` becomes `... 'low') }}`. The history graph and logbook show the labels, so they need nothing.
- **Actions:** `select.select_option` takes the keys (`option: 16a`). The integration's own `mg_saic.set_charging_current_limit` takes the keys and still accepts the old wording (`16A`, `0A (Ignore)`); `mg_saic.set_scheduled_charging` already used keys.
- **A heated seat level** chosen before the upgrade is kept.
- **A code the integration doesn't know** reads `unknown` (Unknown) rather than `Unknown (11)`. The code is logged as a warning, once, so it can still be reported.
- Cars set up before 2.0.0 get a one-off notice under **Settings → Repairs** pointing here. Select **Submit** to clear it.
- **Automations and scripts still using the old words are listed** *(from 2.0.1-beta01, #544)* under **Settings → Repairs** ("automations still use the old state words"). The automation editor shows an old word and the new value the same way, so an automation can look right and never fire; **⋮ → Edit in YAML** shows which it is. It checks state triggers and conditions (`to`, `from`, `state`), `select.select_option` options, and quoted words in templates that name one of the car's sensors or selects. It checks once Home Assistant has started and again a few seconds after you save an automation or script, and goes once none are left. Template sensors, helpers and dashboard cards aren't checked.

Entity IDs and names don't change, and nothing changes for binary sensors, switches, the climate entity, or sensors that were already keys (Climate Mode, Reachability, Data Freshness, Charging Data Freshness, Push Status).

| Entity | Old value → new value |
|---|---|
| Power Mode | `Off` → `off`, `Accessory` → `accessory`, `On` → `on`, `Start` → `start` |
| Charging Status | `Unplugged` → `unplugged`, `Charging (AC)` → `charging_ac`, `Charging Finished` → `charging_finished`, `Charging` → `charging`, `Fault Charging` → `fault_charging`, `Connecting` → `connecting`, `Unrecognized Connection` → `unrecognized_connection`, `Plugged In` → `plugged_in`, `Charging Stopped` → `charging_stopped`, `Scheduled Charging` → `scheduled_charging`, `Charging (DC)` → `charging_dc`, `V2L Adapter Connected` → `v2l_adapter_connected`, `V2X Discharging` → `v2x_discharging`, `V2X Discharge Stopped` → `v2x_discharge_stopped`, `Not Charging` → `not_charging` |
| Battery Heating Status, Steering Wheel Heat, Rear Left/Right Heated Seat Status | `On` → `on`, `Off` → `off` |
| Front Left/Right Heated Seat Level *(sensor)*, Heated Seat Front Left/Right Level *(select)* | `Off` → `off`, `Low` → `low`, `Medium` → `medium`, `High` → `high` |
| Charging Current Limit *(sensor and select)* | `0A (Ignore)` → `0a`, `6A` → `6a`, `8A` → `8a`, `16A` → `16a`, `Max` → `max` |
| Climate Mode *(select)* | `Off` → `off`, `Cool` → `cool`, `Fan only` → `fan_only`, `Heat/cool` → `heat_cool`, `Heat` → `heat` *(the same values as the climate entity's HVAC mode)* |
| Scheduled Charging Mode *(select)* | `Disabled` → `disabled`, `Until Target SOC` → `until_target_soc`, `Until Scheduled Time` → `until_scheduled_time` *(the same values as `mg_saic.set_scheduled_charging`)* |
| Any of the sensors above, for a code the integration doesn't know | `Unknown (n)` → `unknown` |

**Finding what to change:** in **Settings → Automations & Scenes**, search for the old words (for example `Charging (AC)`), and check template helpers and dashboard cards that use `is_state` or `state:` conditions on these entities.

---

## 📋 Entity States Reference
 
This section lists every possible state for every status and control entity, so you know exactly what to expect when coding dashboards or automations. Home Assistant binary sensors always report the underlying state as **`on`/`off`** — never as descriptive text like "Locked"/"Unlocked" or "Open"/"Closed" — the description below tells you what `on` and `off` actually *mean* for each one. The friendly text ("Open", "Locked", etc.) is only shown in the Lovelace UI because of the entity's device class; the state itself, e.g. as read via `states('binary_sensor...')` in a template, is always `on` or `off`.
 
### Binary sensors
 
| Entity | Device class | `on` means | `off` means |
|---|---|---|---|
| Bonnet Status | door | Open | Closed |
| Boot Status | door | Open | Closed |
| Door Front Left / Front Right | door | Open | Closed |
| Door Rear Left / Rear Right | door | Open | Closed |
| Window Front Left / Front Right | window | Open | Closed |
| Window Rear Left / Rear Right | window | Open | Closed |
| Sunroof Status | window | Open | Closed |
| Dipped Beam Status | light | Light on | Light off |
| Main Beam Status | light | Light on | Light off |
| Side Light Status | light | Light on | Light off |
| Engine Status | power | Engine running | Engine not running |
| HVAC Status | running | Climate control active (cooling, fan-only, defrost, or heat) | Climate control fully off |
| **Lock Status** | lock | **Unlocked** | **Locked** |
| Wheel Tyre Monitor Status | problem | The car is warning about a tyre (see `warning_tyres`) | No warning |
| Tyre Pressure Low | problem | At least one tyre is below your threshold | All tyres at or above it |
| Charging Gun State | plug | Charging gun/cable plugged in | Unplugged |
 
> **This is the entity from the issue report:** `binary_sensor` device class **`lock`** is the one HA device class where `on` does *not* mean "active/true" in the usual sense — by HA convention, `on` = unlocked (the "open" state) and `off` = locked. It is easy to assume `on` = Locked, but it's the opposite.
 
### Lock entity
 
| Entity | States |
|---|---|
| Lock | `locked` / `unlocked` (standard HA lock entity — reported as plain text, not on/off) |
 
### Switches
 
| Entity | `on` means | `off` means |
|---|---|---|
| Charging | Actively charging (AC or DC), or V2X discharging in progress | Not charging (includes "Scheduled Charging" status — the switch only reflects active current flow) |
| Battery Heating | Battery heating active | Battery heating inactive |
| Battery Heating Schedule | A daily timed battery heating schedule is enabled on the vehicle | No schedule enabled |
| Front Defrost | Front defrost running | Front defrost off |
| Rear Window Defrost | Rear window heater on | Rear window heater off |
| Heated Seat Front Left / Front Right | Seat heat level 1 or above (Low/Medium/High) | Seat heat level 0 (Off) |
| Heated Seat Rear Left / Rear Right | Rear seat heating | Rear seat off |
| Sunroof | Sunroof open | Sunroof closed |
| **Charging Port Lock** | **Charging port locked** | **Charging port unlocked** |
| Negative Charging Values | Charging Power / Current show negative values as the car reports them | Negative values show as 0 while the Charging Status says charging |
 
> **Charging Port Lock** follows the car's own reading: locked and unlocked were checked on an MGS6 against the iSmart app's lock and unlock (8 Nov 2026). On an MGS6, unlocking the port while V2L is running ends the discharge; see [V2L (vehicle-to-load)](#v2l-vehicle-to-load).

> Note that for **Charging Port Lock**, `on` = locked — the opposite convention to the `lock`-device-class binary sensor above. This is because it's a `switch` entity (where `on` simply reflects "the lock control is engaged"), not a `binary_sensor` with a `lock` device class.
 
### Enumerated sensors (text states)

The state is the key in `code`, the value automations and templates see; the label after it is what the dashboard shows in English *(from 2.0.0; before, the state was the English label — see [State values from 2.0.0](#state-values-from-200))*. Each of these can also read `unknown` (Unknown) for a code the integration doesn't know.
 
| Entity | Possible states |
|---|---|
| Power Mode | `off` Off, `accessory` Accessory, `on` On, `start` Start |
| Charging Status | `unplugged` Unplugged, `charging_ac` Charging (AC), `charging_finished` Charging Finished, `charging` Charging, `fault_charging` Fault Charging, `connecting` Connecting, `unrecognized_connection` Unrecognized Connection, `plugged_in` Plugged In, `charging_stopped` Charging Stopped, `scheduled_charging` Scheduled Charging, `charging_dc` Charging (DC), `v2l_adapter_connected` V2L Adapter Connected *(was Super Offboard Charging before 1.5.0-beta12)*, `v2x_discharging` V2X Discharging, `v2x_discharge_stopped` V2X Discharge Stopped *(from 1.5.0-beta12)*, `not_charging` Not Charging *(the charging data is missing and the car's status says it isn't charging; from 1.4.0-beta9)*. `charging` also shows when the charging data is missing and the car's status says it's charging *(from 2.0.0-beta16)*; see [power management](power-management.md) |
| Battery Heating Status | `off` Off, `on` On *(from 1.6.0-beta01 read from the field that really says whether it's heating; before, it could never show On, and Error actually meant "battery too low")* |
| Front Left/Right Heated Seat Level | `off` Off, `low` Low, `medium` Medium, `high` High |
| Rear Left/Right Heated Seat Status | `on` On, `off` Off *(the rear seats have no levels — on/off only, in the app and in the car)* |
| Steering Wheel Heat | `off` Off, `on` On |
| Reachability | `awake`, `likely_asleep`, `unreachable` |
| Charging Current Limit *(sensor)* | `0a` 0A (Ignore), `6a` 6A, `8a` 8A, `16a` 16A, `max` Max |
| Target SOC *(sensor)* | `40`, `50`, `60`, `70`, `80`, `90`, `100` (%) |
 
> The API reports two separate raw codes (`3` and `12`) that both map to `charging` for the Charging Status sensor. If you need to tell them apart in an automation, use the numeric `bmsChrgSts` value via the debug log rather than the sensor state.
 
> **Plugged in but not charging** can show as Connecting, Plugged In, Charging Stopped or Scheduled Charging, depending on the car and the charger. With a charger that holds the power back (a smart tariff, a schedule on the charger) cars sit in Connecting for hours, before charging starts and between bursts. One car can show more than one of them: an MGS6 showed Charging Stopped when first plugged in and then, once charged, spent the night going between Connecting and Charging Finished. None of them means a charge is about to start, so don't build automations on that assumption — use `charging_ac` / `charging_dc`, or your charger's own status. See [Catching the start of a charge](power-management.md#catching-the-start-of-a-charge).
 
### Select entities (settable, same options as their read-only sensor counterparts)

Options are keys from 2.0.0, like the sensors above: `select.select_option` takes the key.
 
| Entity | Options |
|---|---|
| Charging Current Limit | `0a` 0A (Ignore), `6a` 6A, `8a` 8A, `16a` 16A, `max` Max |
| Heated Seat Front Left/Right Level | `off` Off, `low` Low, `medium` Medium, `high` High |
| Climate Mode | `off` Off, `cool` Cool, `fan_only` Fan only, `heat_cool` Heat/cool, `heat` Heat *(where supported)* |
| Scheduled Charging Mode | `disabled` Disabled, `until_target_soc` Until Target SOC *(cars with a target SOC)*, `until_scheduled_time` Until Scheduled Time |

*(From 2.0.0-beta17)* after you set a **Charging Current Limit**, the car's reply is checked. Cars that support the setting send the new limit straight back. If the reply shows a different limit, the change is reported as not applied (logged, and on **Command Errors**) instead of "set successfully", and the select goes back to what the car reports. On the Marvel R, which has no such setting, the car replied `0A (Ignore)` every time (#533).
 
### Climate entity
 
| Attribute | Possible values |
|---|---|
| HVAC mode | `Cool`, `Fan Only`, `Off` |
| Fan mode | `Low`, `Medium`, `High` |
 
### Event entity
 
| Event type | Fired when | Event data |
|---|---|---|
| `command_error` | A remote command fails | `source` (which command), `error` (the error message), `action`, `reason`, `code` |
| `command_rejected` | SAIC refuses a command (code 8) and its response isn't about a limit or the locks | `source`, `message`, `action`, `reason`, `code`, `saic_message` (SAIC's own response) |
| `command_limit_reached` | SAIC's response says the remote command allowance is used up, or to restart the car with the physical key | `source`, `message`, `action`, `reason`, `code`, `saic_message` *(from 1.5.0-beta9)* |
| `vehicle_not_locked` | A command is refused because the vehicle isn't locked | `source`, `message`, `action`, `reason`, `code` |
 
 

---

## Vehicle Profiles
 
The integration includes built-in profiles for specific MG/SAIC models that correct known inaccuracies in the API data:
 
| Series | Model | Notes |
|---|---|---|
| `EH32` | MG4 Electric | Temperature range and fan speed values confirmed; PTC resistive **Heat** mode supported (#173) |
| `AH4EM` | MG4 EV URBAN | Mode-select climate scheme; `Cool` and `Heat` share one mode, decided by the temperature you set (owner-confirmed, #243, #336) — see [Climate Control](controls.md#climate-control). The reported 12V battery voltage reads about 3 V low and is corrected (#407) — see [12V battery voltage](#12v-battery-voltage) |
| `MIS3E` | MGS6 EV (Long Range / Dual Motor) | Battery capacity 74.3 kWh; inverted temperature index; model year override (API reports 2024, corrected to 2025) |
| `MZS3E` | MGS5 EV | Mode-select climate scheme mirroring the MGS6 (status code 2 = cool, #277); battery capacity 62.1 kWh usable (64 kWh gross pack EU169A64S, #301); temperature index inherited from the MGS6 as best-effort |
| `EC32` | MG Cyberster | 2-door BEV roadster; no rear doors/windows; unreliable live electric range field (falls back to estimated range) |
| `IS31P` | MG S9 PHEV (2025) | Climate status/fan speed mappings confirmed by physical testing |
| `AS33P` | MG HS PHEV (Super Hybrid 2025/2026) | Battery capacity 24.7 kWh; Target SOC and Charging Current Limit not supported by iSmart; electric range uses live SOC-tracking field; energy values corrected for ~3x API over-reporting |
| `S12L` | IM6 (IM by MG Motor) | Battery capacity 96.5 kWh usable (100 kWh nominal NMC) — replaces the API's bogus `totalBatteryCapacity=725` (→ 72.5 kWh) (#53). In the UK/EU the IM6 is sold on the 100 kWh pack only, so this covers every variant; a 75 kWh LFP Premium exists in some other markets and would need 73.5 kWh and a split if it reports the same series |
| `P12L` | IM5 (IM by MG Motor) | Mode-select climate scheme mirroring the MGS6 (status code 2 = cool, confirmed, #326) — fixes the car showing as "Fan only" while genuinely cooling. Fan-only/heat/defrost/max-cool values are still unconfirmed best-effort, pending a debug log with the AC confirmed on. Battery capacity set to **96.5 kWh usable** for the confirmed Long Range/Performance pack (100 kWh nominal NCM, #326), replacing the API's bogus `totalBatteryCapacity=725` (→ 72.5 kWh). ⚠️ The IM5 **Standard Range** (75 kWh LFP, 73.5 kWh usable) reports the same series code and will read too high — set a [battery capacity override](#battery-capacity-override) to 73.5 and please comment on #326 so the variants can be split |
| `ZP22 EU` | MG3 Hybrid+ | Self-charging full hybrid (1.83 kWh HV battery, no charge port); reports as vehicle type HEV. State of Charge is now populated from `basicVehicleStatus.extendedData1`, since this vehicle type has no charging-endpoint data to read (#318) |
| `ZS32` | MG ZS Hybrid+ (2025) | *(From 1.4.0-beta18, #441.)* Self-charging full hybrid with the MG3 Hybrid+'s hybrid system, and the same climate behaviour: it ignores the full climate command (the A/C light comes on but the fan never blows), so it uses the [simple-AC scheme](controls.md#simple-ac-models-mg3-hybrid-mg-zs-hybrid) with `Cool` / `Heat` and the `LOW` / `HIGH` presets. Only the driver window is reported. Fuel tank 41 L. Temperature *(from 1.4.0-beta21)*: 17 °C on the slider is the app's `LOW`, 18–32 °C as shown, 33 °C is `HIGH` — see [Simple-AC models](controls.md#simple-ac-models-mg3-hybrid-mg-zs-hybrid). The petrol ZS may share this series code |
| `EP21` | MG Marvel R Electric (2021) | Mode-select climate scheme; `Cool` and `Heat` share one mode, decided by the temperature you set, plus separate unambiguous `LOW` (max cool) and `HIGH` (max heat) modes (owner-confirmed, #374). Battery capacity not yet set — the API's `totalBatteryCapacity=725` placeholder is correctly rejected, but no usable-capacity figure has been confirmed yet; set a [battery capacity override](#battery-capacity-override) if you know your pack size. Charging Current Limit not supported: the iSmart app has no setting for it and the car ignores it (#533, *from 2.0.0-beta17*) |
 
Models not listed above use safe default values and should work normally. If you notice incorrect sensor readings for your model, please open an issue with your vehicle's debug logs.
 
 

---

### Battery capacity override

Some MG models share one series code across several battery sizes (the MG4, for example, ships with 51, 64, and 77 kWh packs), and the API's reported capacity is unreliable on a few cars — so the value we use isn't always right for your exact variant.

The **Usable battery capacity override (kWh)** option (under **Configure**) lets you set your car's usable capacity yourself. When set, it takes priority over both our built-in per-model value and the API-reported value, and it becomes the figure used everywhere capacity matters: the **Total Battery Capacity** sensor and the electric energy/efficiency calculations (including Last Trip figures on models that fall back to a battery-percentage estimate). Enter the **usable** capacity for your variant; leave it blank to go back to the automatic value. Saving the option takes effect immediately — no restart or reload needed.

The Total Battery Capacity sensor carries a `capacity_source` attribute (`user_override`, `profile`, `api`, or `derived`) so you can see — and template off — exactly where the displayed figure came from. The same resolved figure feeds every energy calculation derived from capacity, so the displayed pack size and the sensors derived from it can't disagree.

Where a car reports a capacity that can't be trusted, none is used: the `totalBatteryCapacity=725` placeholder (→ 72.5 kWh) is rejected outright, as is anything outside 5–200 kWh. On such a car with no profile figure and no override, Total Battery Capacity reads blank and `capacity_source` is absent, rather than showing a number the car invented and deriving charge and efficiency figures from it. Setting a [battery capacity override](#battery-capacity-override) is the fix if you know your real capacity.

**`derived` (India only).** India cars report no capacity at all — the field simply isn't in the charging frame — but they *do* report the energy currently sitting in the pack, in real kWh. Dividing that by the state of charge recovers the usable pack size from the car's own two figures, which is what `capacity_source: derived` means. Because the car answers for itself, a variant with a bigger pack reports a bigger number: there's no series-code table to mis-key, which is how the wrong capacity reaches owners of a variant that shares its code with a different battery size. The derivation is withheld below 25% SOC, where the division stops being trustworthy, and above 100%, which is a decoding fault rather than a reading, and it sits below the API tier — a car that reports a believable capacity of its own is still preferred. An override still wins over everything if you'd rather pin the exact figure.

### Battery Energy and capacity

**Battery Energy** is calculated as battery percentage × the usable capacity resolved above, so a [battery capacity override](#battery-capacity-override) governs it directly. The `source` attribute reads `estimated` in that case.

It only falls back to the car's own reported pack-energy figure — `source: reported` — where no capacity is available at all, such as an unprofiled model with no override.

India cars carry real BMS pack energy in kWh and no capacity field, so they were that case until the `derived` tier above. Now a capacity is derived from those same two figures, and this sensor reads `estimated` on them above 25% SOC — which changes the label, not the number: the derivation inverts the multiplication, so battery percentage × the derived capacity gives back the pack energy the car reported, to within the 0.1 kWh the derived figure is rounded to. Below 25% SOC nothing is derived and the sensor reads `reported` again, the same number by a shorter route.

That order is deliberate, and it changed in **1.2.9-beta9**. The sensor originally preferred the car's reported figure, on the reasonable-sounding basis that the car knows its own pack. In practice it doesn't: on the models where it matters, that figure behaves as battery percentage × a nominal pack size held internally by the car, not as an independent BMS measurement. An MG4 Trophy LR reporting 52.70 kWh at 72.7% implies 72.5 kWh — the API's known-wrong placeholder — rather than the owner's 61.7 kWh override. So the reported figure added nothing the percentage didn't already give, while quietly inheriting the very capacity the override exists to correct.

If you have a capacity override set and this sensor still reads `reported`, that means the override isn't being picked up — worth checking it's saved correctly.

### Fuel tank size override

Petrol tank sizes are market-split for the same model — the MG HS PHEV is documented at 37 L in some markets while owners of 2025/26 UK cars report filling considerably more — and unlike battery capacity, **the API reports no tank size at all**, so there's nothing to cross-check our per-model figure against.

The **Fuel tank size override (litres)** option (under **Configure**) lets you set your car's tank size yourself. When set, it takes priority over our built-in per-model figure and becomes the basis for every fuel figure derived from it: `fuel_used_litres`, `fuel_consumption_L_per_100km`, and both mpg figures on the trip sensors. The `fuel_used_pct` figure comes straight from the car and is unaffected either way. Leave it blank to go back to the built-in value; saving takes effect immediately.

The trip sensors carry a `fuel_tank_litres` attribute showing which tank size is in use, so you can confirm your override without digging through options. From 2.0.0-beta10 it's there on every trip, including one with a refuel (`refuel_detected`), where the fuel figures themselves are left out. Before, it was left out with them (#516).

If your fuel figures look implausible — an unrealistically good mpg is the usual sign, since too small a tank understates the litres used — this is the setting to check. There are only two tiers here (override, then our figure), so if neither has a value the fuel sensors report **% used** but not litres, L/100km or mpg.

Both override fields are shown to every vehicle, since the options form isn't filtered by vehicle type. **If you drive a BEV you can safely ignore the fuel tank field** — setting it has no effect, because nothing on a battery-electric car computes fuel figures. The same applies in reverse: the battery capacity field is shown to ICE owners and is equally inert there.
