# Troubleshooting & FAQ

Common problems, how to turn on debug logging, and the diagnostic tools shipped with the integration.

← [Back to the main README](../README.md)

---

## 💡 Troubleshooting & FAQ
 
* **"Invalid Credentials" or Connection Timeouts:** Ensure you are choosing the correct region matching your mobile app setup.
* **I changed my password and the integration stopped working:** You no longer need to delete and re-add it — Home Assistant will prompt you to re-enter the new password, or you can trigger it yourself via **Reconfigure**. See [Changing or updating your password](../README.md#changing-or-updating-your-password). If a long, password-manager-generated password won't log in, SAIC may have truncated it when it was set; use around 16 characters or fewer.
* **"The account is not registered" (code 1000036):** SAIC didn't find that login on the server it was asked. Check the login type (**Email** for an email address) and retype the address by hand: before 2.0.1-beta01, a space after it (a phone keyboard adds one after an autocompleted address) made SAIC look for the address with the space (#545). A capital letter at the start can do the same, and a phone keyboard adds one in a plain text box: from 2.0.1-beta02 the email address has an email-type box, so a phone shows its email keyboard (no capital, no added space). Adding the integration from a computer's browser avoids both on earlier versions. Otherwise your account exists on a different regional SAIC backend than the one selected. Pick the region for the country where the account was made: [Which region to choose](regions.md) lists every country. 2.0.1-beta11 added Mexico, the Middle East and North Africa, southern and east Africa, and Indonesia, which have servers of their own.
* **Entities showing as 'Unavailable':** The integration respects API rate limits to prevent account lockouts. If an entity is temporarily unavailable, wait for the next scheduled update or use the `button.update_vehicle_data` entity to force a refresh.
* **My App keeps logging me out:** As noted above, ensure your Home Assistant integration uses a **Secondary Account**, not your primary mobile application credentials.
* **Target SOC entity is missing:** Some vehicle models (e.g. MG HS PHEV) do not support remote Target SOC setting via the iSmart API. The entity is intentionally not created for these models.
* **Electric Range shows an unexpected value:** For some PHEV models the live electric range field is not populated by the API. The integration falls back to the estimated-range-after-full-charge figure from the charging management data.
* **Two cars on the same account:** Fully supported. Both vehicles share a single API session so neither interferes with the other.
* **Home Assistant restarted while the car was asleep:** *(from 1.4.0-beta8)* the integration still loads. If the car doesn't answer within 25 seconds at startup (15 seconds in beta8 to beta11), setup finishes without its status: the car's sensors show their last values (or unknown) and fill in at the next scheduled update once the car is awake. The log says so (*"didn't answer within 25s at startup (likely asleep)"*). The whole first refresh still has 30 seconds: the status may use up to 25 of them, and the charging request gets what's left, or waits for the next update if there isn't enough. Before beta8, a sleeping car made setup fail and every automatic retry ask the car again until it woke (#425). In beta8 to beta11, Home Assistant's startup could then wait about 4 minutes on a second poll of the sleeping car (Waiting for integrations to complete setup: mg_saic); fixed in 1.4.0-beta12, which also means every start now polls the car once instead of twice. Also from beta12, the car's last status and charging data are saved, so after a restart with the car not answering the sensors and controls show the last values it gave instead of unavailable (Data Freshness still reads `failed`) until it answers. *(From 2.0.1-beta01)* the saved charging data is only shown when it came with the saved status; an older copy (the charging request had been failing) no longer brings back an old charge's State of Charge and Charging Status after every restart (#546).
* **Instant Power sensor shows a stale value after HA restart:** Home Assistant restores entity states from its database on startup. The value will update to `0 kW` on the first successful poll (usually within 30 seconds) if the car is not driving.
* **"Lock Status" binary sensor shows on/off, not Locked/Unlocked:** This is expected HA behaviour for the `lock` device class — see the [Entity States Reference](sensors.md#entity-states-reference) above for exactly what `on` and `off` mean for every status/control entity in this integration.
* **"MG SAIC: Couldn't Reach the Car" notification** *(from 1.5.0-beta6)*: a command you sent (a switch, the climate, the lock, an `mg_saic` action in an automation…) wasn't carried out because SAIC couldn't reach the car (return code 4): it's probably asleep or out of signal. Try again in a minute or two. The notification says which command it was, and goes by itself the next time a command to the car succeeds.
* **"MG SAIC: Command Failed" notification** *(from 1.5.0-beta6)*: a command failed for another reason (for example SAIC's service being unavailable, or no usable reply). It says which command and why, and goes by itself the next time a command succeeds.
* **About the command notifications** *(from 1.5.0-beta6)*: every failed command now gets a notification as well as the **Command Errors** event, whichever way it was sent: from a control on the device, an `mg_saic` action or a button. There's one notification per car for each kind (Couldn't Reach the Car, Command Failed, Remote Command Rejected, Vehicle Not Locked), and a new failure replaces the last one of the same kind, so an automation that keeps retrying doesn't pile them up. They're cleared when a later command to the car succeeds. The command itself never raises an error, so a failure doesn't stop the rest of your automation; to act on a failure, see [Acting on a failed command in an automation](#acting-on-a-failed-command-in-an-automation). Background updates that fail don't notify: **Reachability** and **Data Freshness** show those. *(One gap, fixed in 1.5.0-beta7: on the MG4 Urban, MG3 Hybrid+, ZS Hybrid+, Marvel R, IM5 and MGS6, a failure from the **A/C** switch or the climate power button was neither recorded nor notified, and it stopped the automation that sent it (#470).)*
* **"MG SAIC: Vehicle Not Locked" notification:** A remote command (e.g. starting climate) was rejected because the car isn't locked. Lock it with the key fob or the iSmart app and send the command again — no physical key start is needed. This is a separate condition from **"MG SAIC: Remote Command Rejected"** below: SAIC uses the same underlying error code (8) for both (#374).
* **"MG SAIC: Remote Command Rejected" notification:** SAIC turned down a remote command with error code 8. The notification quotes **SAIC's own response**, and only suggests starting the car with the key when that response is about a limit, or *(from 1.5.0-beta9)* itself tells you to restart the car with the physical key. On an MG4 Urban that's *"Too frequent operations. Please use the physical key to restart the vehicle, lock the car and turn off the engine, and then try again.(71)"*: waiting doesn't clear it, only starting the car with the key, then switching it off and locking it (#470). Before beta9 that message got `command_rejected` and "wait a minute". Code 8 isn't always a limit: on 24 Sep 2026 an MGS6 got one, and the same command worked 74 seconds later with no key start. Try again in a minute; if every command keeps being rejected, check the log for SAIC's full response. (Before 1.3.0-beta3 this was titled "Remote Command Limit Reached" and always said a key start was needed.) From 1.3.0-beta9 the **Command Errors** event follows the same rule: it fires `command_rejected` with SAIC's response, and `command_limit_reached` only when that response is about a limit. Before that the event said "maximum number of remote commands" for every code 8 — including on 2 Oct 2026, when an MGS6 refused two commands about a minute after a climate session had ended and accepted the next one 15 seconds later.
* **Lock or unlock worked, but you got an error** *(fixed in 1.6.0-beta03, #488)*: SAIC sometimes never hears back from the car, even though the car did what it was told. On an MG HS PHEV an unlock got *"The remote control instruction failed"* (return code 4) for 15 seconds, then *"Please confirm that the vehicle status or the overall vehicle network status is normal.(253)"* (return code 8), and a "Remote Command Rejected" notification fired, but the car had unlocked. Now, when lock or unlock comes back with code 4 or 8, the integration reads the car's status straight away and only reports a failure if the car isn't locked (or unlocked) as asked. It checks at once because an MG locks itself again a minute or two after an unlock if no door is opened, and when it drives off. The (253) message on any other command now says SAIC didn't hear back from the car, so it may still have done it: check the car before trying again.
* **Charging figures look out of date, or didn't change during an outage:** SAIC's charging endpoint fails independently of everything else, and while it's down the charging sensors hold their last values on purpose. Check the **Charging Data Freshness** sensor — `stale` means the figures are held, and its `last_success` / `data_age_minutes` attributes say from when. See [Charging Data Freshness sensor](power-management.md#charging-data-freshness-sensor).
* **Mileage Since Last Charge suddenly shows thousands of miles (your odometer):** SAIC sometimes sends the odometer in that field. From 1.3.0-beta3 the integration works out the real figure instead — see [below](#mileage-since-last-charge-shows-the-odometer).
* **Mileage Since Last Charge shows 4,072 mi (6,553.5 km):** SAIC sent its "no figure" value. From 2.0.1-beta06 the integration works out the real figure instead — see [below](#mileage-since-last-charge-shows-4072-mi-65535-km).
* **Last Charge Energy's duration looks far too long, or its average power too low:** before 1.3.0-beta3 these came from when the integration happened to poll, so each end could be up to a whole polling interval late. They now use the car's own record of the charge — see [Trip & efficiency statistics](sensors.md#trip--efficiency-statistics).
* **Mileage / Power Usage Since Last Charge reset to 0 without a charge:** this comes from the car itself. From 1.3.0 the integration detects it and holds the previous figures — see [below](#charging-figures-reset-to-0-without-a-charge).
* **Last Powered On changed, or the integration refreshed, right after a restart even though nobody touched the car:** Before 1.3.0-beta2, a restart could replay an old "Vehicle Start" message (typically from your last drive) as if the car had just been started. That overwrote Last Powered On / Last Powered Off and triggered a couple of unnecessary refreshes. The integration now remembers the last message it processed across restarts — see [Event-Driven Updates](controls.md#event-driven-updates).
* **After a restart, Last Powered On and Last Powered Off show the same time, about 24 hours before the restart (and Last Vehicle Activity shows the restart itself):** before 1.3.0-beta6 the integration looked for the previous values under the wrong entity IDs, so every restart replaced them with "24 hours ago", and its first update after the restart counted as vehicle activity. The times are now saved by the integration and restored. The first restart after updating may still show the fallback once, until the car next does something.
* **The car shows Unreachable overnight and comes back when you use it:** that's deep sleep — see [Deep sleep & holiday mode](power-management.md#deep-sleep--holiday-mode). While it's unreachable, scheduled polls make one attempt each rather than five.
* **I can't find the update, or don't realise there is one:** See [Where to find updates](#where-to-find-updates) below — the dashboard summary card doesn't always show every pending update by name.

---

## Charging figures reset to 0 without a charge

Some cars reset their own **Mileage Since Last Charge** and **Power Usage Since Last Charge** counters to 0 — taking **Efficiency Since Last Charge (Driving and Parked)** with them — even though they haven't been charged. This comes from the car, not Home Assistant: SAIC returns a normal, successful response in which the counters have been zeroed, as if a charge had just finished.

A debug log from an MG HS PHEV (#262) caught it happening. After a SAIC outage lasting about two hours (`return code 6`, then `return code 4`), the first successful response showed the counters reset to 0, `lastChargeEndingPower` reset to the battery's current energy, and a charge record stamped *during* the outage with no start time — while battery percentage, charging status, plug state and odometer were all **unchanged**. A genuine charge in the same log had a real start and end time.

**From 1.3.0 the integration detects this and holds the previous figures.** A counter reset is only accepted when there's evidence a charge actually happened since the last reading:

- the car was seen plugged in or charging, **or**
- the battery percentage rose by at least 1% with the odometer unchanged (or by 5% or more even if the car was also driven — more than regen can add), **or**
- the car reports a new charge record with a real start time.

Without any of those, the reset is ignored: the figures carry on from where they were, and anything driven afterwards is added on top. The next genuine charge resets everything as normal. Held figures survive a Home Assistant restart.

It's deliberately cautious: **whenever the evidence is unclear, the reset is accepted**, which is exactly how things behaved before. The only reset it can't judge is one that happens while Home Assistant is off, since there's no earlier reading to compare against.

**How to tell when it's happened:** the log shows a warning — *"since-charge counters reset without a charge … holding the previous figures"* — with the raw and held values, and the **Charging Data Freshness** sensor's attributes show `counter_reset_held: true` and `ignored_counter_reset_at`. If you ever see a genuine charge not reset the counters, please open an issue with a debug log.

**Small dips are not resets** *(fixed in 1.4.0-beta14, #436)*. Some cars' counters wobble down a little now and then: an MG4's Power Usage Since Last Charge went 25.0 → 24.9 → 25.0 → 24.9 kWh. Before beta14 any fall at all was taken as a reset, so each wobble added the whole previous figure on top: after nine of them the car's 45.0 kWh showed as 297.9 kWh, and Efficiency Since Last Charge as 0.75 km/kWh. Now a counter only counts as reset when it falls to **less than half** of what it was (a real reset goes back to about zero). A smaller dip keeps the previous figure on show until the car's own figure passes it again, so the sensor never goes backwards.

If your figures were inflated this way, beta14 **repairs them automatically** on the first start: a real reset always takes the distance and energy counters back together, so a hold on only one of them can only have come from wobbles, and it's cleared (the log says *"cleared a since-charge hold built up by the car's figure wobbling"*). Two things it can't undo: the long-term statistics already recorded for **Power Usage Since Last Charge** keep the jumps (you can correct them under **Developer Tools → Statistics**), and the **Last Trip** figures for drives during that time were inflated too — the next drive is right again.

**Efficiency Since Charge (SOC)** never reads these counters at all — it works from battery percentage and odometer — so it's a useful cross-check. See [Trip & efficiency statistics](sensors.md#trip--efficiency-statistics).

## Mileage Since Last Charge shows the odometer

A second fault with the same counter: sometimes SAIC sends the car's **odometer** as Mileage Since Last Charge, so it suddenly shows thousands of miles and **Efficiency Since Last Charge (Driving and Parked)** goes with it. An MG HS PHEV (#262) did this after one charge (61120 = odometer 61120, i.e. 6,112 km / 3,797.8 mi) and kept it up — rising with the odometer as the car was driven — until it was next plugged in, when it reset properly to 0. Its next charge ended correctly, so it doesn't happen every time.

**From 1.3.0-beta3 the integration spots it** — a figure exactly equal to the odometer is never trusted — and shows the real distance instead, worked out from the odometer at your last charge (for that car's first drive afterwards: 3.0 km rather than 6,115 km). The odometer at your last charge is remembered across restarts. If the fault is already happening when you first install this version, there's no last-charge figure to work from yet, so the sensor keeps its previous value rather than showing the odometer; it corrects itself at your next charge.

**How to tell:** the log shows *"SAIC is reporting the odometer … as Mileage Since Last Charge"* — an INFO line from 1.5.0-beta7, as it's handled (#468: an MG S9 PHEV does it too); still a warning if there's no odometer from your last charge to work it out from yet — and **Charging Data Freshness** has `mileage_since_charge_from_odometer: true` while it's being worked around.

### Mileage Since Last Charge shows 4,072 mi (6,553.5 km)

A third fault with the same counter: SAIC sometimes sends **65535**, the biggest number the field can hold, as its way of saying "no figure". It's read as 6,553.5 km, so the sensor shows **4,072.2 mi** whatever the car has done. An MG HS Super Hybrid (#555) sent it straight after a charge, parked and plugged in, with Power Usage Since Last Charge at 0. The figure happens to be close to the odometer on cars around 4,000–5,000 mi, so it can look like a slightly wrong odometer.

**From 2.0.1-beta06 it's handled the same way as the odometer fault:** 65535 is never trusted, and the distance is worked out from the odometer at your last charge, so it shows **0** straight after a charge. If there's no last-charge figure yet but nothing has been used since the charge (Power Usage Since Last Charge 0), it's 0 too, and it counts on from there. A last-charge figure that an earlier version worked out from 65535 is thrown away. The log shows *"SAIC is reporting no figure (65535) as Mileage Since Last Charge"*, and `mileage_since_charge_from_odometer` is `true` while it's being worked around. A car really driven more than 6,553.5 km since its last charge would also stick at 65535; it then shows the real distance, worked out the same way.


## Acting on a failed command in an automation

A command to the car that fails doesn't raise an error in your automation. It's recorded in the **Command Errors** event and shown as a persistent notification instead (from 1.5.0-beta6, and from 1.5.0-beta7 for the A/C switch and climate power button on every car, #470).

**Why it doesn't stop the automation:** a command failing is usually nothing to do with Home Assistant. The car is asleep or out of signal (return code 4), or SAIC turned it down (code 8). If the integration raised an error, Home Assistant would stop the automation at that step, so everything after it would be skipped: the lights, the heating, the message telling you what happened, or the retry you'd built in. Every control, `mg_saic` action and button works the same way, so you can rely on that whichever you use. The Command Errors event also says what went wrong in plain English (`reason`) with SAIC's return code (`code`), which a raised error wouldn't give your automation.

**The workaround, if you want your automation to know:** note the Command Errors event before sending the command, then check whether it changed. Its state is the time of the last failure, so any change means this command failed. Use your own entity IDs:

```yaml
- variables:
    errors_before: "{{ states('event.mg_mg4_ev_command_errors') }}"
- action: switch.turn_on
  target:
    entity_id: switch.mg_mg4_ev_air_conditioning
# The event can land a moment after the action returns, so wait briefly.
- wait_template: "{{ states('event.mg_mg4_ev_command_errors') != errors_before }}"
  timeout: "00:00:05"
  continue_on_timeout: true
- if:
    - condition: template
      value_template: "{{ wait.completed }}"
  then:
    - action: notify.notify
      data:
        message: >-
          The A/C didn't start:
          {{ state_attr('event.mg_mg4_ev_command_errors', 'reason') }}
    # Optional: stop here and mark the run as failed, as before.
    - stop: "The A/C command failed"
      error: true
```

What the event tells you: `event_type` (`command_error`, `command_rejected`, `command_limit_reached` or `vehicle_not_locked`), `action` (what was attempted), `reason`, `code`, plus the original `source`, and `error` or SAIC's own words in `saic_message`. Leave out the `stop` to carry on with the rest of the automation instead, for example to try again in a few minutes.

If you only want to be told and don't need the automation itself to react, a separate automation triggered by the Command Errors entity changing does that for every command, whatever sent it.

## Where to find updates

If you've updated the integration through the Marketplace (HACS before Home Assistant 2026.11) but people are telling you they're still on an old version, it's usually not that the update isn't there — it's that they haven't seen it.

Home Assistant's dashboard shows a summary card like this one, and it only lists a couple of names even when there are more updates waiting:

![Home Assistant dashboard update summary, showing 5 updates but only two named](images/updates-dashboard-summary.png)

Five updates are available here, but only two are named on the card. MG SAIC could easily be one of the three not shown, and there's nothing on this card to tell you either way.

**Tap the arrow to see the full list.** Go to **Settings → System → Updates**, or tap through from the summary card above, and every pending update is listed — usually grouped by source, with everything installed through the Marketplace (including this integration) under its own heading with an **Update all**. Before Home Assistant 2026.11 that heading is **HACS**:

![Full Home Assistant Updates page, showing MG SAIC listed under the HACS group](images/updates-full-list.png)

If you're not seeing a version you expect on your own dashboard, check here before assuming the update hasn't reached you.

---

## How to enable logging

**Quickest: the Enable debug logging button.** Go to **Settings → Devices & services → MG SAIC → ⋮ → Enable debug logging**, reproduce the problem (or press the integration's refresh button and let one update run), then choose **Disable debug logging**. Home Assistant downloads the log file. From 1.3.0-beta7 this also switches on the SAIC client libraries, so the log includes SAIC's actual replies (`Response code: …` lines) — often the part that explains a problem.

**Or permanently, in `configuration.yaml`** (or your `logger.yaml` if you've split `configuration.yaml` into smaller files):

```yaml
logger:
  default: warning
  logs:
    custom_components.mg_saic: debug
    saic_ismart_client_ng: debug
```

* Restart Home Assistant
* Go to **Settings → System → Logs**
* Click the 3 vertical dots and choose **Show full logs**, then search for `mg_saic`

Debug logging writes a lot while it's on, so turn it off again once you have what you need.

### What the log leaves out

From 1.3.0-beta8 the integration masks personal details in every line it and the SAIC libraries write, so a log is safer to attach to a public issue. This is always on; there is nothing to configure.

| Detail | Appears in the log as |
|---|---|
| Login tokens and passwords | `***` |
| Account email address or phone number | `***@***` / `***` |
| Account identifiers in SAIC's login reply (`user_id`, `user_name`, `account`) | `***` |
| VIN | its last 4 characters, e.g. `…9373` (so a log with two cars can still be followed) |
| Latitude and longitude | `***` |

Everything else — return codes, statuses, temperatures, timings — is unchanged.

> **Still check a log before sharing it.** The masking covers lines written by this integration and the SAIC libraries. A line written by Home Assistant itself can still quote an entity's unique ID, which contains the VIN, and the traceback shown in the **Logs** panel is not masked. Logs taken on 1.3.0-beta7 or earlier are not masked at all: remove your email address, VIN and GPS coordinates, and any `access_token` / `refresh_token` values, before posting them.

---

## Reading SAIC's stored status (`read_cached_status`)

*From 1.3.0-beta14. [Quiet charging](power-management.md#quiet-charging) reads the same copy overnight. From 1.4.0-beta23 the request is made by the mg-saic-client library (0.9.7+) rather than the integration itself; nothing about it changes.*

Every normal poll asks the car itself for a live reading, so the car has to wake up to answer (and on some models, such as the HS PHEV, that can flash the lights while it charges). SAIC also keeps a copy of the car's last status on its own server, which the iSmart app reads when it opens. The **Read cached status** action reads that copy without contacting the car.

**How to run it:** **Developer Tools → Actions**, choose **MG SAIC: Read Cached Status (Diagnostic)** (`mg_saic.read_cached_status`) and press **Perform action**. With one car set up you can leave the VIN out (from 1.3.0-beta15; on beta14 it has to be filled in — the full VIN is the `vin_full` attribute of the VIN sensor). With more than one car, give the VIN of the one to read. The result appears on screen. It does not refresh the integration or change any entity, and the car's position is left out of it, so it is safe to paste into an issue.

What comes back:

| Field | Meaning |
|---|---|
| `status_time` | When SAIC last heard from the car (UTC) |
| `age_seconds` | How old that is, in seconds |
| `online_status` | SAIC's own flag. It has stayed at 1 even with the car asleep for hours, so it says nothing about sleep |
| `fields.extendedData1` | Battery % |
| `fields.extendedData2` | 1 while the car is charging, 0 otherwise |
| `fields.lockStatus` | 1 locked, 0 unlocked |
| `fields.mileage` | Odometer in tenths of a km (53040 = 5,304 km / 3,296 miles) |
| `fields.fuelRangeElec` | Electric range in tenths of a km |

What it showed on an MGS6 over two days (Oct 2026):

- **It does not wake the car.** A monitor on the 12V battery showed no dip at any of the reads, where every normal poll the night before had shown one.
- **The car updates the copy by itself** when it is plugged in and when a charge starts (to the second), when it arrives and is switched off, and roughly every 4 hours while parked. It did not update it for an unlock, or at any point during a charge.
- **The values are not always right.** 3 reads in 28 came back with nonsense (battery 0 %, an odometer in the hundreds of millions, bonnet and boot open), so treat the time and the charging flag as the useful parts.

If you are asked to run it on an issue or discussion, it is usually to find out whether your model behaves the same: run it once, then again a minute or two after the thing being tested (plugging in, a charge starting), and paste both results.

---

## Diagnostic Tools (`tools/`)
 
The [`tools/`](tools/) folder contains optional helper scripts for **researching how a specific car model behaves** — they are not part of the integration and are never loaded by Home Assistant. They let owners capture what the official iSmart app sends and receives, so we can map new features (like climate modes, heated seats, and window control) accurately per model.
 
| File | Purpose |
|------|---------|
| `redact.py` | Makes a safe copy of a capture **before** you share it, hiding passwords, tokens, your email, VIN and location. Always run this first, then check the result. |
 
These scripts only *observe* app traffic; they do not modify your car, account, or the integration. See [`tools/README.md`](tools/README.md) for the full walkthrough. If you'd like to help profile your model, contributions of captured (redacted) data are very welcome.
 
 
