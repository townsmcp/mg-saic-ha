# Real-Time Push (instant car-start and charging alerts)

How the integration hears from SAIC the moment something happens, instead of asking every minute.

← [Back to the main README](../README.md)

---

## What it does

SAIC sends a push notification to the iSmart app when the car starts and when charging stops. From 2.0.0-beta01 the integration registers its own push channel with Google's Firebase Cloud Messaging (FCM) and listens for the same notifications.

- **Car start** (message type 323): the car is refreshed within a few seconds of being started, and the powered-on polling begins straight away.
- **Charging stopped** (message type 328): "Finish Charging … remaining power is NN%". SAIC sends this whenever charging stops, not only at full. That includes the end of a cheap-rate slot, so it is not proof the battery is full.

While push is working, the message queue is only checked every **30 minutes** as a safety net. That check is the reason for the 12V battery drain people saw with 60-second polling, so push is the main saving. If push drops, the integration goes back to every minute until it recovers.

Push is available on the global/EU backend. It is not available for MG India.

## Which cars send which pushes

What we know so far, from owners testing the 2.0.0 betas:

| Car | Car start push | Charging stopped push |
|---|---|---|
| MGS6 | Working | Working |
| MGS5 | Working | Working (thanks @SteveMSJ) |
| MG4 (earlier models) | Working (thanks @Heiko-Schneider) | Not working (thanks @SteveMSJ) |
| MG4 (2026 model) | Not yet tested | Reported, not confirmed |
| HS PHEV | Working | Not working (thanks @HarryFlatter) |

The car start push comes on a full start. On an MG4, switching the ignition on while V2L is running doesn't send it, so Power Mode can stay Off during V2L until the next update. On normal drives it arrived within seconds, and HA showed the car on 10–30 seconds after getting in.

The car-start push is the main feature; treat charging stopped as a bonus where your car supports it. Whether a car sends it is up to SAIC, not the integration, and other models may not get it either. It can also differ between versions of the same model: a 2026 MG4 owner has reported End of Charge notifications in the iSmart app, which earlier MG4s don't send to the integration. The app and the integration receive their messages separately, so that's a good sign rather than proof until it's confirmed with the integration. The integration listens for the charging-stopped push on every car, so if yours sends it, **Last Charging Stopped Push** fills in without any change.

**Got a car that isn't listed, or a different result?** Please tell us in [Push notifications – known compatibility (discussion #506)](https://github.com/townsmcp/mg-saic-ha/discussions/506): your model, **model year** and trim, whether **Push Status** reaches `push`, and whether you get a **Last Start Push** and a **Last Charging Stopped Push**. The table there is kept up to date.

## Which MG servers

Each MG server sends its pushes through its own iSMART app's push channel, and a registration only receives pushes from the app it was made for.

| MG server (region) | Push |
|---|---|
| EU (UK and Europe), and Rest of World | Working |
| Australia (and New Zealand) | **Working** from 2.0.1-beta05 (registers as the Australian iSMART app and logs in as it) |
| Brazil, Israel, Turkey, Thailand, China | Not yet supported: registers as the European app, so Push Status can show `push` while no push ever arrives |
| India | No push (a different MG system) |

Before 2.0.1-beta04, every region registered as the European app, which is why push connected in Australia but nothing arrived. beta04 registered as the Australian app, and beta05 also logs in the way the Australian app does (thanks @halfcab1981 for testing, #552). After updating, an existing Australian registration is replaced automatically, and there's nothing to set.

**Push login suffix** (in Configure): what the integration tells MG it is when it logs in with push. **Leave it blank**, and the integration uses the right one for your MG server: `europecar` for Europe, `au` for Australia. It's only there for testing push on another MG server: a value typed in is used instead. A `europecar` saved by beta04 counts as blank, so Australian accounts that kept it switch to `au` on their own. Changing it logs in again.

## What push doesn't cover

The integration recognises car starts and charging stops directly. Don't rely on push for **plugging in**, **a charge starting** or **V2L**, so on those Home Assistant still waits for the next poll. On an MG4 this was tested twice by @Heiko-Schneider (#484): with the charger unpowered and then powered and charging, nothing arrived for over 3 minutes, until a manual **Update Vehicle Data**.

To catch a charge starting straight away, pick your charger's status under **Charger status** in Configure and tick **Charger status: follow all day**. The integration then does one live poll when the charger starts and one once it has stopped. See [Following the charger all day](power-management.md), which also covers chargers that only have an energy meter.

## Parked lock checks

A lock or unlock may happen without a push. On the global backend, enable **Parked lock checks** under **Configure** for each car you want to monitor. It is off by default and works with push turned off.

While parked, the integration checks SAIC's stored lock status every two minutes (up to 30 scheduled requests per hour). With push enabled, a fresh message for that car that has no other handler can prompt an extra check. All checks for one car share a 30-second minimum interval. The checks pause during quiet hours and Holiday Mode, while driving and during post-shutdown refreshes.

If a newer stored reading disagrees with the last full lock reading, the integration requests a live confirmation. It can also check once when a door was last seen open, even if the lock is unchanged. After a failed confirmation, newer evidence can prompt one retry after ten minutes. **Live requests may wake the car.** The stored copy alone never changes a lock or door entity.

For notifications, trigger a Home Assistant automation on changes to the lock or door entities. The `stored_check` action on `mg_saic_push` only means a check was scheduled. SAIC may update its copy late or omit door states. A door opening without a lock change, or a failed confirmation, can still leave you waiting for the next regular poll.

## Turning on push

- **New installs:** on by default.
- **Existing cars:** off until you choose. A Repair item ("Turn on real-time push") appears; **Submit** turns it on. You can also tick **Push notifications** under **Configure**.

When it is first turned on, the integration re-arms the car's alarm switches (fault and car-start) once: off, a 10-second pause, then on. On an MGS6 this may be what made SAIC start sending the charging-stopped message to the integration; that is not proven. On an MG4 it made no difference.

## Entities

| Entity | What it shows |
|---|---|
| **Push Status** | `off`, `connecting`, `push` (working; queue checked every 30 min) or `polling` (not dependable; queue checked every minute). The `reason` attribute says why it is not `push`. |
| **Last Push Received** | Time of the latest push of any kind, with its message type and title. |
| **Last Start Push** | Time of the latest car-start push. |
| **Last Charging Stopped Push** *(called Last Charging Finished Push in 2.0.0-beta01)* | Time of the latest charging-stopped push. The `battery_percent` attribute is the level SAIC reported. |

Both "Last … Push" sensors keep their value across restarts.

## Automations

Every push fires the event `mg_saic_push`, so you can react without waiting for a refresh. Open **Developer tools → Events**, listen to `mg_saic_push` and start the car to see the contents.

## Holiday Mode

In **Fully Quiet** holiday mode a push still fires the event but no refresh is made.

## How it keeps itself healthy

- The registration is replaced roughly every 18 hours. A registration several days old stopped receiving the car-start alarm while still looking connected.
- If the message queue shows a start that no push announced (and the connection had been up for 35 minutes or more), push is treated as unhealthy for 3 hours, polling returns to every minute and the registration is renewed.
- A push more than 10 minutes old is recorded but not acted on. SAIC keeps undelivered pushes for 28 days and replays them when the connection returns.
- After 3 failed logins in a row with the push registration, a new one is made.

## One account, one push channel

SAIC keeps one session per account, and the most recent login owns the push channel. Use a separate SAIC account for Home Assistant, shared with the car as a secondary account, so the iSmart app on your phone is not disturbed.

## Requirements

`mg-saic-client` 0.10.1 or later (0.11.1 from 2.0.1-beta05, for servers outside the EU) and `protobuf`. Both are installed automatically.

## Troubleshooting

- **Push Status stays on `polling`:** check the `reason` attribute. `registration_failed` and `login_with_push_token_failed` usually clear on their own after 30 minutes; if not, turn the option off and on.
- **Push Status is `push`, but no push ever arrives, and `missed_pushes` keeps going up:** MG is sending the alerts, but not to the integration. Outside the EU server that's most likely the push channel: see [which MG servers](#which-mg-servers), and please report it in [discussion #506](https://github.com/townsmcp/mg-saic-ha/discussions/506).
- **No charging-stopped push:** only the MGS5 and MGS6 have been confirmed sending it. An earlier MG4 and an HS PHEV have been observed not to (a 2026 MG4 may; not yet confirmed), and other models may not be able to be enabled for it. This is down to the car and SAIC, not the integration. See [which cars send which pushes](#which-cars-send-which-pushes), and please report your model in [discussion #506](https://github.com/townsmcp/mg-saic-ha/discussions/506).
