# MG India Support

← [Back to the main README](../README.md)

---

## MG India Support (Beta)
 
MG India runs on its own servers, not the ones used in other regions. From 2.0.1-beta13 the client uses the newer one first and falls back to the older one, which uses a binary "TAP" protocol. As of v1.1.4-beta2 this integration supports MG India vehicles natively, powered by the [mg-ismart-india-client](https://pypi.org/project/mg-ismart-india-client/) library created and maintained by [John Lazarus](https://github.com/john-lazarus), who reverse-engineered the protocol.
 
### Setting up an India vehicle
 
Follow the normal configuration steps above and select **India** as your region (also for the Hector Tomahawk EV, not Custom). You will then be asked for your **4-digit iSmart PIN** — the same PIN you use to authorise commands in the iSmart India app. MG India's older server requires this PIN for all remote commands. Only a secure one-way hash of the PIN is stored by the integration; the PIN itself is never saved. When choosing your vehicle you will see its model name with a shortened VIN (e.g. “MG Comet EV (…0001)”) rather than only the raw VIN.
 
**Set up with the Custom region?** Before 2.0.1-beta13 that was the only way to add a Hector Tomahawk EV. Remove that entry and add the car again with **India**. This creates new entities, so history from the old ones doesn't carry over. The Hector Tomahawk EV's charging sensors work with **India** from 2.0.1-beta15. They don't work with Custom.

**Use a second MG account.** MG India's newer server allows one login per account, so Home Assistant and the iSMART app are likely to sign each other out. Share the car with a second MG account and use that one in Home Assistant.

### What works for India (confirmed on a real vehicle)
 
- Vehicle status: doors, windows, boot, bonnet, lock state, climate state, interior/exterior temperature, range, odometer, tyre pressures, 12V battery voltage
- State of Charge for BEVs, reported by the ordinary vehicle-status payload
- Door lock / unlock (with automatic verification — MG India sometimes applies a command without confirming it, and the integration re-checks the vehicle state)
- Climate control on / off (a Comet's AC does not start while it is plugged in)
- Windows open / close and sunroof open / close (if equipped). From 2.0.1-beta15, if MG doesn't confirm the command, the car is checked again for about 30 seconds before an error is shown
- Front heated seats (if equipped)
- Tailgate release
- Find My Car
- Charging data for EVs: charging status, plug, voltage, current, power, battery energy, time remaining, completion time, and distance and energy since the last charge

**Wrong readings** *(from 2.0.1-beta15)*. An electric car sometimes sends a battery level of 0, a range that's far too low, or a battery energy of 0. The last good reading is shown instead: for up to 24 hours while the car stays parked, and for the range, up to an hour after a drive. If there isn't a good battery energy reading yet, it shows as unknown.

**Tested on:** a Hector Tomahawk EV and a Comet EV for the changes in 2.0.1-beta15. Nobody has tried them on a ZS EV, Windsor or Gloster yet, so reports from those are especially useful.
 
### Not available for India
 
- **Charging control**: charging start/stop, scheduled charging, battery heating, setting a target SOC or charging current
- Window **ventilate** (crack open) — not yet confirmed safe on the India protocol; the open/close buttons work.
- Event-driven updates — India vehicles use regular polling only.
 
India support is in **beta** and actively looking for testers. Whether it works or not, please [open a new issue](https://github.com/townsmcp/mg-saic-ha/issues/new/choose) to tell us how it goes, with your model and year.
 
 
 
