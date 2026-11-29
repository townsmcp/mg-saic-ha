# Controlling Your Car

Climate, windows, heated seats, scheduled charging, and how the integration reacts to events from the car in real time.

← [Back to the main README](../README.md)

---

## Climate Control
 
The MG SAIC integration exposes a climate entity for remote control of the vehicle's air conditioning. Because SAIC limits remote commands to **3 per cycle between starting the car with a key**, the integration is designed to use commands as efficiently as possible.
 
### Two control schemes
 
Not all MG models expose climate control the same way, so the integration uses one of the following schemes depending on your vehicle:
 
- **Fan-speed models (most cars):** a Low / Medium / High fan slider plus `Cool` / `Fan Only` / `Off` HVAC modes (and `Heat` on models with a confirmed heater: the MG4 Electric, and the Cyberster from 2.0.0-beta06). This is the default and covers the standard MG4, Cyberster, and any model not specifically profiled.
- **Mode-select models (e.g. MGS5 EV, MGS6 EV, MG S9 PHEV, MG4 EV URBAN, MG Marvel R Electric):** on some cars the SAIC API's "fan speed" value is not a fan speed at all — it is a fixed climate *mode* selector, and the car chooses its own fan speed. On these models a Low/Med/High slider is misleading, so instead the integration exposes HVAC modes and presets that map to the car's actual modes (see below). The correct scheme is selected automatically based on your vehicle. Available modes and presets vary by model — a car is only offered `Heat`, `HIGH`, or the windscreen presets if it actually supports them.
- **No-remote-fan models (e.g. MG HS PHEV / Super Hybrid):** this car has no remote fan control — the app's AC page has no fan slider and always runs the fan on AUTO — so the integration hides the fan slider and offers `Cool` / `Fan Only` / `Off` (temperature range 16–30 °C). Here `Fan Only` triggers the car's separate **AC Airflow** cabin-ventilation mode (fresh-air blower, no cooling), matching the app's dedicated AC Airflow button. Like the app, this requires the **AC to be off first**: if you select `Fan Only` while the AC is running, the integration doesn't send the command (which the car would reject anyway) — it leaves the AC on and raises a notification telling you to turn the AC off first, so none of your limited remote commands are wasted.
- **Simple-AC models (e.g. MG3 Hybrid, MG ZS Hybrid+):** a few cars only act on the basic AC command and ignore everything else, so they get a stripped-back `Cool` / `Heat` / `Off` climate entity (Cool = coldest, Heat = warmest) with no fan slider (see below).
 
### How commands are used
 
The SAIC API counts each instruction sent to the car as one command. To avoid wasting your allowance, only explicit HVAC mode or preset changes send a command. Adjusting fan speed or temperature on their own does not.
 
**Uses a command:**
- Turning the AC on (HVAC mode set to `Cool`, `Fan Only`, or `Heat`)
- Turning the AC off (HVAC mode set to `Off`)
- Switching between HVAC modes
- Selecting a preset (`LOW` / `HIGH` / `Front Windscreen` / `Rear Windscreen`)
**Does NOT use a command:**
- Changing fan speed (`Low`, `Medium`, `High`) on fan-speed models
- Changing target temperature
### Recommended usage
 
Set your preferred temperature (and fan speed, on fan-speed models) **first**, then turn the AC on. The command sent to the car will include whatever settings you have already applied in HA. A complete remote pre-conditioning session uses exactly **2 commands** — one to turn on, one to turn off — leaving one spare for a lock or unlock action.
 
If you want to change settings while the AC is already running, update the values in HA first, then turn the AC off and back on. This applies your new settings using 2 commands.
 
### Voice and automation control

Home Assistant's voice assistants, the MCP bridge, and some automations can only set a limited range of entity types — in particular, they **cannot set a climate entity's mode**, so they can't turn the AC on from the climate widget alone. To make remote AC fully controllable that way, the integration also exposes the same climate state as plain, assistant-friendly entities that stay in sync with the climate entity (change one, the others follow):

- **Air Conditioning** *(switch)* — turns the AC on/off. This is the one an assistant can toggle by voice. Turning it **on runs the AC at whatever temperature is currently set** — it does not force a hot/cold extreme.
- **Climate Target Temperature** *(number)* — the setpoint as a plain number. Display-only, exactly like the climate slider: changing it never sends a command; it rides along with the next AC command. *(From 2.0.0-beta11)* It's kept across a Home Assistant restart; before, a restart put it back to 22 °C.
- **Climate Mode** *(select)* — Off / Cool / Fan only / Heat/cool (and Heat where supported). Not shown on simple-AC models that only have Cool. From 2.0.0 its options are the climate entity's own HVAC mode values (`off`, `cool`, `fan_only`, `heat_cool`, `heat`), which is what `select.select_option` takes; see [State values from 2.0.0](sensors.md#state-values-from-200).
- **Climate Mode** *(sensor)* — a detailed read-back of the mode the car is actually running (`off` / `cool` / `fan_only` / `heat` / `defrost`), so an assistant or automation can confirm the result — more than the simple on/off HVAC Status. It also reports **On (under car control)** when the car's climate is running under **local** control (i.e. you're driving with it on from the dashboard) rather than from a remote command — see below.

All of these mirror the climate entity, so you can mix and match: set the temperature with the number, turn it on with the switch, and read the result from the sensor. The 3-command limit still applies — only turning the AC on/off or changing mode sends a command.

> **Checking the A/C actually started (pre-conditioning automations):** if the car or SAIC turns the command down, it doesn't raise an error that stops your automation. It's recorded in the **Command Errors** event, and you get a persistent notification. To have the automation itself notice, for example to tell you the car won't be warm, follow the example in [Acting on a failed command in an automation](troubleshooting.md#acting-on-a-failed-command-in-an-automation). It's written for the A/C switch, and also explains why a failed command doesn't stop the automation.

> **Setting a specific temperature:** the AC on/off switch (and the climate power button) run the AC at the **currently set temperature**. The `Cool` and `Heat` *modes* carry their own temperature — on simple-AC models like the MG3, `Cool` goes to the coldest setting and `Heat` to the warmest. So if you want a temperature **between** the extremes, **set the temperature first, then turn the AC on with the switch** — that pushes your chosen value. Using the `Cool`/`Heat` mode instead will move to the min/max end.

> **Climate under local control (while driving):** if you're driving with the climate on from the car's own dashboard, the car reports it as running under *local* control. The remote controls — the climate entity, the A/C switch and the Climate Mode select — represent what Home Assistant is *commanding*, so they stay **Off** in this case (there's no active remote command). Only the **Climate Mode sensor** reflects the physical reality, showing **On (under car control)**. This is also why the car's own dashboard temperature isn't shown while driving: SAIC doesn't report the car's live setpoint, so Home Assistant only ever shows the temperature *you've* set.

### Front defrost behaviour
 
Front defrost (the standalone **Front Defrost switch**, and the **Front Windscreen preset**) mirrors the iSmart app exactly, based on decrypted app traffic and a live control test:
 
- **Always runs at 22°C**, regardless of the temperature set on the climate slider — this matches what the app sends. Your own temperature setting is **not** changed by starting defrost, and defrost auto-cancels after roughly 10 minutes, so your preference is intact for the next AC session.
- **The AC flag matches the app** *(from 2.0.0-beta11)*: on the MGS6 EV, whose app sends it off for every climate command, defrost now sends it off too. A decrypted capture on 25 Nov 2026 showed the app sending defrost at 22°C with its own temperature slider at High, and with the flag off. HA had been sending it on. Other models are unchanged.
- **Cannot start while the AC is already running.** The vehicle rejects this (the iSmart app blocks it too, asking you to turn AC Auto off first). Rather than waste one of your limited daily remote commands on a request the car would ignore, the integration does not send it — you get a **persistent notification** explaining the AC must be turned off first, plus a command-error event in the Logbook.
 
### Fan-speed models
 
**Fan speeds**
 
| HA setting | Behaviour |
|---|---|
| Low | Gentle airflow |
| Medium | Default when turning on |
| High | Maximum normal fan speed |
 
> **Note:** Fan speed values used internally vary by vehicle model. The integration automatically selects the correct values for your car based on its series. The Front Defrost command uses a separate API speed value and is never accidentally triggered by fan speed changes.
 
**HVAC modes**
 
| Mode | Behaviour |
|---|---|
| `Cool` | Runs the compressor with your chosen temperature and fan speed |
| `Heat` | Runs the heater — **shown only on models with a confirmed heater: the MG4 Electric, and the Cyberster from 2.0.0-beta06.** The MG4 heats to the top of the temperature range (this is how the car's own app drives it); the Cyberster heats to the **Climate Target Temperature** |
| `Fan Only` | Runs the fan without the compressor (blowing only) |
| `Off` | Stops all climate activity |

> **Note:** `Heat` appears only on models where resistive heating has been confirmed. On the MG4 Electric it engages the PTC heater; because of how the car works, heating always runs at the top of the temperature range rather than a chosen setpoint.

> **Cyberster** *(from 2.0.0-beta06, #509)*: `Heat` sends the same command as the MG4's (compressor off, fan on Auto), which @SecurityJon confirmed heats the cabin. Unlike the MG4 it heats to the temperature you set, so set **Climate Target Temperature** first, then choose `Heat`. Setting the temperature doesn't send anything on its own. The car reports heating as climate status 2, which used to be shown as `Fan Only`, so Home Assistant showed Fan Only while the car was heating, including when heating was started from the iSmart app. It now shows `Heat`.

> **MG4 Electric and other fan-speed cars** *(fixed in 1.6.0-beta03, #495)*: the car reports back the fan speed it was sent, so the same reading can mean Cool, AC On or Heat (Cool at medium fan reads exactly like the heater). After a command from Home Assistant, the climate entity and the Climate Mode sensor now show the mode you asked for. Before that, Cool at medium fan switched to Heat a few seconds after it was sent, and Cool at low fan wasn't recognised. If the climate was started from the iSmart app, or Home Assistant restarted while it was running, there's nothing to tell them apart, so that reading still shows as Heat.
 
### Simple-AC models (MG3 Hybrid, MG ZS Hybrid+)

Some cars only accept the simplest remote-AC command and silently ignore the fuller one that carries a fan speed. The **MG3 Hybrid** was the first such model, and the **MG ZS Hybrid+** *(from 1.4.0-beta18, #441)*, which shares its hybrid system, works the same way: it has a single command that just drives the cabin to a target temperature, heating or cooling as needed — there's no separate fan speed or mode. The integration therefore shows a stripped-back climate entity with two one-tap ends of the range:

| Mode | Behaviour |
|---|---|
| `Cool` | Air conditioning at the **coldest** setting (drops the setpoint to the minimum) |
| `Heat` | Air conditioning at the **warmest** setting (raises the setpoint to the maximum) |
| `Off` | Turns the air conditioning off |

Both `Cool` and `Heat` use the same underlying command — the only difference is the temperature they aim for — and each moves the temperature slider to the matching end automatically. There is **no fan-speed slider, no `Fan Only` mode, and no Front Defrost** on this model, because the car doesn't act on the commands those need. The MG3 and the ZS Hybrid+ also only report their **driver window**, so only that one window sensor is created.

**Temperature on the MG ZS Hybrid+** *(from 1.4.0-beta21)*: the iSmart app offers `LOW`, 18–32 °C and `HIGH`. The temperature slider runs from 17 to 33 °C, where **17 is the app's `LOW` and 33 is its `HIGH`**, so `Cool` and the `LOW` preset send the app's LOW, and `Heat` and the `HIGH` preset send its HIGH (which can start the engine for heat). 18–32 °C are sent as those temperatures. Up to beta20 the slider ran 16–30 °C, copied from the MG3 Hybrid, which sent `Cool` as a setting this car doesn't use and `Heat` as 30 °C.

### While you're driving

When the climate is running under your own control from the car's dashboard, the climate entity now reports the system as **on** rather than Off. Home Assistant has no "on, but I can't tell whether it's heating or cooling" state, so it shows `AC On` — the car is running and managing the cabin, which is exactly what's happening. The separate **Climate Mode** sensor still reports `On (under car control)` if you need to distinguish that specifically in an automation.

Remote climate commands are rejected by the car while you have local control of the climate. The integration now recognises this and doesn't send the command at all, so it isn't wasted from your limited daily allowance — you'll get a notification explaining why, instead of the car's generic "instruction failed" message.

### Mode-select models (e.g. MG S9 PHEV, MG4 EV URBAN)
 
On these models there is **no fan-speed slider** — the car manages its own fan. Control is via HVAC modes and presets instead:
 
| Mode / Preset | Behaviour |
|---|---|
| HVAC `AC On` | AC on at whatever target temperature you've set, letting the car decide whether to heat or cool — the same thing the iSmart app's **AC On** button does. Since moving the temperature slider deliberately doesn't send a command on its own, this is how a chosen temperature actually reaches the car |
| HVAC `Cool` | AC on, automatic fan, follows your target temperature |
| HVAC `Heat` | Heating |
| HVAC `Fan Only` | Fan without the compressor |
| HVAC `Off` | Stops all climate activity |
| Preset `LOW` | Coldest setting in one tap, matching the app's **LOW** button. Where the app's LOW command has been captured it's sent byte for byte (MGS6 EV — see below); otherwise it uses the car's dedicated max-cool mode where it has one, or ordinary cooling with the temperature pinned to the bottom of its range |
| Preset `HIGH` | Warmest setting in one tap, matching the app's **HIGH** button. Where the app's HIGH command has been captured it's sent byte for byte (MGS6 EV — see below); otherwise it uses the car's dedicated max-heat mode where it has one, or ordinary heating with the temperature pinned to the top of its range |
| Preset `Front Windscreen` | Front windscreen defrost (what the app calls defrost) |
| Preset `Rear Windscreen` | Rear windscreen heater. This is a separate command rather than a climate mode, so it doesn't change what the climate entity reports |
 
> **Note:** not every car offers all of these. `HIGH` is only shown where the car can actually heat, `Front Windscreen` where it supports defrost, and `Rear Windscreen` where it has a rear-screen heater.
>
> **⚠️ Preset names in automations (changed in 1.2.9-beta17):** the names above are what you see in the UI. In automations and scripts, `climate.set_preset_mode` now takes the underlying value instead: `low`, `high`, `front_windscreen`, `rear_windscreen`, `none`. This changed so each preset can show its own icon on Tile-style cards (Home Assistant requires these values to be lowercase with underscores before it can attach an icon or a translated label). The displayed text is unchanged. If you have an automation using the old names, update it:
>
> ```yaml
> action: climate.set_preset_mode
> target:
>   entity_id: climate.your_car_climate
> data:
>   preset_mode: "low"    # was "LOW"
> ```
>
> **MG4 EV URBAN owners:** `Cool` and `Heat` share the same underlying mode — the car decides which to run based purely on the temperature you set, exactly like the iSmart app's own slider (confirmed via real-world testing, #336). Setting a low temperature cools; setting a high one heats. `LOW` still reaches a genuinely separate, stronger cooling mode that ignores the temperature setting entirely — use it when you want the fastest possible cool-down rather than a specific target.
>
> **MGS6 EV owners:** from 1.3.0-beta3, `HIGH` and `LOW` send exactly what the iSmart app's HIGH and LOW buttons send, confirmed from decrypted captures of the app. Both use the car's ordinary temperature-following mode, aimed at the maximum (30°C) or minimum (16°C) temperature, with the car's AC flag off. Before that they used the car's fixed maximum-heat and maximum-cool modes — different commands. The iSmart app labels either version as "HIGH"/"LOW" with "AC on", so its screen isn't a reliable guide to what was sent. If the car is ever in the fixed maximum-heat mode (e.g. started by an older version), HA shows it as `Heat` rather than `Off`. From 1.3.0-beta9 the ordinary modes (`AC On`, `Cool`, `Heat`) match the app byte for byte as well: a capture of the app starting the climate at 22°C showed it sends the same mode and temperature as Home Assistant, but with the command's AC flag off, where Home Assistant had been sending it on. The app sends that flag off in every capture taken on this car (HIGH, LOW and 22°C), so Home Assistant now does too. No difference in how the car behaves has been seen with the flag on or off.
 
> **Climate started from the iSmart app:** on cars where Heat and Cool share one status (MGS6 EV, MG4 EV Urban, Marvel R, IM5), the car only reports "working towards a set temperature" — not whether it's heating or cooling. When Home Assistant started the session it knows which you asked for, and shows `Heat` or `Cool`. When it didn't, it now shows `Heat/Cool` (the `AC On` mode) rather than guessing — previously it guessed `Cool`, or reused the mode from an earlier HA session, so an app LOW that was cooling the car could show as `Heat`. The **Climate Mode** sensor shows `Heat/Cool` for the same reason.
 
> **MG Marvel R Electric owners:** the same applies here — `Cool` and `Heat` share one mode, decided by your target temperature (#374). Unlike the MG4 EV URBAN, this car also has a genuinely separate, dedicated `HIGH` (max heat) mode as well as `LOW` (max cool), matching the iSmart app's own LOW/HIGH buttons — both ignore the temperature setting entirely for the strongest possible result in that direction.
 
> **⚠️ Note for MG S9 PHEV owners:** from **1.1.2** this model uses the mode-select scheme. The previous Low/Med/High fan control has been replaced by the HVAC modes and presets above. If you have automations or scripts that called `climate.set_fan_mode` on your S9 PHEV, update them to use `climate.set_hvac_mode` (`cool` / `heat` / `fan_only`) or `climate.set_preset_mode` instead.
 
 

---

## Window Control
 
If your vehicle supports it, enable **Has Window Control** in the integration options to add three window buttons:
 
| Button | Action |
|---|---|
| Ventilate Windows | Cracks all four door windows open a few centimetres (mirrors the iSmart app's "Ventilation") |
| Open Windows | Fully opens all four door windows |
| Close Windows | Closes all four door windows |
 
Notes:
- The commands act on **all four door windows together** — the SAIC API does not support controlling a single window remotely.
- The window status sensors are open/closed only; the car does not report "ventilated" as distinct from "fully open", so a ventilated window shows as open.
- These commands are confirmed on the MGS6 EV. On other models the command is assumed to be the same — if it behaves differently on your car, please open an issue so we can add a per-model mapping.
### Ventilation binary sensor
 
A **Ventilation** binary sensor indicates whether the car is currently ventilating. The vehicle exposes no reliable ventilation status field (the remote-climate status reports the A/C, not ventilation, and window status can't distinguish "ventilated" from "fully open"), so this sensor uses **optimistic tracking of commands sent from Home Assistant**:
 
- It turns **on** when you press **Ventilate Windows**.
- It turns **off** when you press **Open Windows** or **Close Windows**, or once the windows report closed again (ventilation ended). A short guard keeps it on during the brief delay between pressing ventilate and the car actioning it.
> **Known limitation:** if you start ventilation from the **iSmart app** rather than Home Assistant, this sensor cannot detect it and will stay off (your window sensors will still correctly show the windows open). When ventilation is controlled through Home Assistant, the sensor is accurate.

---

## Boot (power tailgate)

*(From 1.5.0-beta10.)* If your boot opens and closes by itself, tick **Has Power Tailgate** in the integration options:

- **Open Boot** then opens it with the power tailgate, as the iSmart app does.
- A **Close Boot** button is added next to it.
- **Boot Status** shows whether it's open, as Window Status does for the window buttons.

Without the option, **Open Boot** works as before: it unlocks the tailgate, which releases the latch ("Unlock Tailgate" in the iSmart app). Nothing changes for existing users until the option is ticked, and the Open Boot entity stays the same.

- **Confirmed on the MG S6 EV** (7 Nov 2026), from the iSmart app's own commands: opening and closing were both accepted, the tailgate moved, and the car then reported the boot open and closed.
- **Other models:** if your car has a powered tailgate, try the option. If SAIC refuses the command, you'll get the usual notification and the Command Errors event, and you can untick the option to go back. Please [open an issue](https://github.com/townsmcp/mg-saic-ha/issues) either way, so we can note which cars it works on.

> **Safety:** a power tailgate closing can trap a hand or catch on a roof box or bike rack. Only close it remotely when you know the area behind the car is clear.

### One Boot control for your dashboard

The integration gives you two buttons, like the windows. If you'd rather have a single **Boot** tile with open and close arrows that shows whether it's open, make a **Template cover** helper from them. It needs no YAML files and no restart.

1. Go to **Settings → Devices & services → Helpers → Create helper → Template → Cover**.
2. Fill it in, swapping in your own entity IDs (these are from an MG S6 EV):
   - **Name:** `MG Boot`
   - **State:**
     ```jinja
     {{ 'open' if is_state('binary_sensor.mg_mgs6_ev_boot_status', 'on') else 'closed' }}
     ```
   - **Open action:** *Button: Press* on `button.mg_mgs6_ev_open_boot`
   - **Close action:** *Button: Press* on `button.mg_mgs6_ev_close_boot`
   - **Device class:** Door
   - **Device:** your car, so the helper sits with the car's other entities (optional)
   - Under **Advanced options**, **Availability** (optional, so the tile greys out rather than showing *closed* when the car's status isn't known):
     ```jinja
     {{ has_value('binary_sensor.mg_mgs6_ev_boot_status') }}
     ```
3. Submit. You now have `cover.mg_boot`.

Then add it to a dashboard as a **Tile** card with the open/close buttons:

```yaml
type: tile
entity: cover.mg_boot
name: Boot
features:
  - type: cover-open-close
```

The tile follows **Boot Status**, which updates with the car's status, so after pressing open or close it can take a short while to change. Both arrows send a command to the car each time you press them. Without a power tailgate, leave out the close action, or just use the Open Boot button.

## Heated Seats
 
When **Has Heated Seats** is enabled, the integration exposes:
 
- **Front Left / Front Right:** a Level select (Off / Low / Medium / High), an on/off switch, and a Heated Seat Level sensor.
- **Rear Left / Rear Right** *(only when **Has Rear Heated Seats** is also enabled)*: an on/off switch and a Heated Seat Status sensor (On / Off). The rear seats have no heat levels: the car only has on and off, and reports an active rear seat as level 1.

> **Confirmed on a UK MGS6 EV** (7 Nov 2026): turning a rear seat on from Home Assistant was accepted within about 10 seconds, the seat's light came on in the car and the seat warmed, and turning it off worked too. While on, the car reports the rear seat as level 1.

Changing either option in **Configure** reloads the integration so the entities appear or disappear straight away.

**How front seats work:** the Level select only stores your chosen level — it does **not** send a command by itself. The level is applied when you turn that seat's switch on. If the switch is turned on while the select still says "Off", it defaults to **Low**. This mirrors the climate entity's "set the value, then activate" pattern and avoids spending a remote command every time you nudge the dropdown.

*(From 2.0.0-beta11)* The level you choose is kept across a Home Assistant restart. Before, a restart put the select back to the car's own reading (Off with the car off), so the next switch-on used Low. "Off" isn't restored: the select shows the car's own level until you choose one.
 
Each seat is sent as its own independent command, so changing one seat never disturbs another.

**Left and right are the physical sides of the car**, on both right- and left-hand drive cars — Front Left is always the seat on the left as you sit in the car, whichever side the steering wheel is on. (Doors and windows are different: the car reports those as driver/passenger, so the integration swaps their names on right-hand drive cars.)

**What the car reports:** the switches and sensors show what the car itself reports, so they follow the seats whatever turned them on — Home Assistant, the iSmart app, or the buttons in the car. A change made outside Home Assistant shows up at the next status update.

> **Rear seat status before 1.3.0-beta5:** the car has always reported the rear seats, but the SAIC client library (mg-saic-client) didn't read those fields, so the rear switches could only ever show Off. mg-saic-client 0.9.5 reads them.
 
---

## Heated Steering Wheel

The **Heated Steering Wheel** switch (with **Has Steering Wheel Heat** ticked in the options) sends the same command as the iSmart app. It only works on cars whose iSmart app can turn the steering wheel heating on remotely:

- **Confirmed:** MGS6. The car switches it off by itself after about 10 minutes.
- **Not supported:** the 2023 MG4 Electric (#463). Its app has no remote steering wheel heating, and the car rejects the command with return code 4 every time, whether the car is switched on or off. Its Steering Wheel Heat sensor doesn't change either, even when the heating is turned on in the car.

If every attempt fails with return code 4 while other commands work, your car probably doesn't support it: untick **Has Steering Wheel Heat** in **Configure**, which removes the switch and the sensor. The error message says so too *(from 1.5.0-beta3)*. Return code 4 can also mean the car couldn't be reached at that moment, so one failure on its own doesn't mean it's unsupported.

## Scheduled Charging

*(BEV/PHEV)* The car holds the charging schedule. Home Assistant and the iSmart app both read it from the car and send changes to the car; neither updates the other directly, so a change made in one shows in the other once it has read the car again.

| Control | What it does |
|---|---|
| **Scheduled Charging Mode** | Disabled, Until Target SOC or Until Scheduled Time (`disabled`, `until_target_soc`, `until_scheduled_time` from 2.0.0, the same as `mg_saic.set_scheduled_charging`). **Changing it sends one command**, with the mode and both times |
| **Scheduled Charging Start / End** | The charging window. **Changing these sends nothing on its own**: the times are held in Home Assistant and sent the next time you change the mode, so changing both costs one command, not two |

**What you see in the Start and End boxes** *(from 1.4.0-beta22)*: their `source` attribute says where the time shown comes from, and `car_time` is the time the car has, so you can compare the two.

| `source` | Meaning |
|---|---|
| `car` | The car's own time |
| `not_sent` | You changed it here and it hasn't been sent yet. Change the mode to send it |
| `sent` | Sent, waiting for the car to report it back (at the next update) |
| `default` | Nothing from the car yet; 00:00 / 06:00 is shown |

**How the scenarios play out:**

- **You change a time in Home Assistant, but not the mode:** nothing is sent; the box shows your time with `source: not_sent`.
- **You then change the mode:** your times and the mode are sent together. The app shows them once it refreshes, and Home Assistant shows the car's times again (`source: car`) after its next update.
- **You change the schedule in the iSmart app:** Home Assistant shows the new times at its next update.
- **You change a time in Home Assistant, don't send it, and the schedule is then changed in the app:** the newest change wins. Home Assistant drops your unsent time and shows the app's, so a later mode change sends the app's times rather than quietly overwriting them.
- **The send fails** (e.g. the car can't be reached): your time stays held (`not_sent`), so you can try again.

> **Up to 1.4.0-beta21**, a time changed in Home Assistant stayed on screen for good, even after it had been sent: a schedule changed in the app afterwards didn't show in Home Assistant until it restarted (#452). Nothing showed whether a time had been sent either.

**Sending new times without changing the mode:** Home Assistant does nothing when you pick the mode that's already selected, so use the `mg_saic.set_scheduled_charging` action. It sends the mode and both times in one command:

```yaml
action: mg_saic.set_scheduled_charging
data:
  vin: YOUR_FULL_VIN   # the vin_full attribute of the VIN sensor
  mode: until_scheduled_time   # disabled / until_target_soc / until_scheduled_time
  start_time: "00:30:00"
  end_time: "05:30:00"
```

---

## Event-Driven Updates
 
The integration polls the SAIC alarm message queue once per minute per account and automatically triggers an immediate data refresh when it detects:
 
- **Engine start** — data refreshes as soon as the car is driven away
- **Vehicle shutdown** — data refreshes after the car is turned off
- **Charging plug-in** — data refreshes when charging begins
- **Locking a switched-off car** — a short burst of refreshes to catch you plugging in, so charging shows up within a few minutes. Cars that lock themselves once moving don't trigger this while driving; switching the car off does.
This means you can set a long polling interval (e.g. 30 minutes or more) for idle/parked state and still get near-real-time updates when the car is active.
 
**After a Home Assistant restart**, the integration carries on from the last message it processed before the restart, so messages it has already dealt with — such as the "Vehicle Start" from your last drive — are never replayed as new events. The bookmark is stored per account in Home Assistant's own storage (no username appears in the file name).
 
**Clearing old messages:** whenever a genuine vehicle start comes through, the integration clears the account's alarm message queue in a single request, so unactioned messages — shutdown, charging, geofence and fault alerts, and anything skipped as old — don't pile up on SAIC's servers. This also clears those alerts from the **iSmart app's message list**. As a safeguard it first checks that nothing new has arrived since it read the queue; if something has, it leaves the queue alone, deletes only the start message, and clears on the next start instead.
 
On a **brand-new install** there's no bookmark yet. Anything already sitting in the queue at that point is treated as old and ignored, unless SAIC dates it as arriving after Home Assistant started. SAIC doesn't date messages on some regions (EU included), so a car started in the first minute after a fresh install is picked up by the normal status poll rather than by the message. From then on, every new message is handled as it arrives.
 
> **Multiple vehicles on one account:** The integration uses a single API session and a single message poll loop per SAIC account, regardless of how many vehicles are registered under it. This prevents session conflicts and duplicate API calls.
 
 
