# <img width="256" height="128" src="https://raw.githubusercontent.com/townsmcp/mg-saic-ha/main/custom_components/mg_saic/brand/icon.png"> MG/SAIC Custom Integration

[![License: MIT](https://img.shields.io/badge/License-MIT-steelblue.svg)](https://github.com/townsmcp/mg-saic-ha/blob/main/LICENSE)
![World Wide Users][ha-installs-shield] ![Lines of Code](https://img.shields.io/badge/Lines_of_Code-41.1k-steelblue.svg) [![HACS](https://img.shields.io/badge/HACS-Default-steelblue.svg)](https://github.com/hacs/default) [![Marketplace](https://img.shields.io/badge/HA_Marketplace-2026.11+-steelblue.svg)](#marketplace-home-assistant-202611-and-later) ![Type](https://img.shields.io/badge/Type-Custom_Integration-steelblue.svg)
[![HACS Action](https://github.com/townsmcp/mg-saic-ha/actions/workflows/validate.yaml/badge.svg)](https://github.com/townsmcp/mg-saic-ha/actions/workflows/validate.yaml)
[![Hassfest](https://github.com/townsmcp/mg-saic-ha/actions/workflows/hassfest.yaml/badge.svg)](https://github.com/townsmcp/mg-saic-ha/actions/workflows/hassfest.yaml)

[![General Release Version][release-shield]][releases-latest] ![Released][release-date-shield] ![Release Downloads][downloads-shield] [![GitHub Stars][stars-shield]][stargazers]<br>
[![Beta/Prerelease Version][beta-shield]][releases] ![Released][beta-date-shield]

[![Buy Me a Coffee](https://img.shields.io/badge/Support_My_Work-Click_here_to_Buy_Me_a_Coffee-chocolate.svg?logo=buy-me-a-coffee&logoColor=white)](https://buymeacoffee.com/Townsmcp)

[ha-installs-shield]: https://img.shields.io/badge/dynamic/json?color=steelblue&logo=home-assistant&label=World%20Wide%20Users&cacheSeconds=15600&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.mg_saic.total
[release-shield]: https://img.shields.io/github/v/release/townsmcp/mg-saic-ha.svg?label=General%20Release%20Version&color=mediumseagreen
[release-date-shield]: https://img.shields.io/github/release-date/townsmcp/mg-saic-ha.svg?label=Released&color=mediumseagreen
[downloads-shield]: https://img.shields.io/github/downloads/townsmcp/mg-saic-ha/total.svg?label=Release%20Downloads&color=mediumseagreen
[stars-shield]: https://img.shields.io/github/stars/townsmcp/mg-saic-ha?style=flat&label=Stars&color=mediumseagreen
[beta-shield]: https://img.shields.io/github/v/release/townsmcp/mg-saic-ha.svg?include_prereleases&label=Beta/Prerelease%20Version&color=mediumseagreen
[beta-date-shield]: https://img.shields.io/github/release-date-pre/townsmcp/mg-saic-ha.svg?label=Released&color=mediumseagreen
[releases-latest]: https://github.com/townsmcp/mg-saic-ha/releases/latest
[releases]: https://github.com/townsmcp/mg-saic-ha/releases
[stargazers]: https://github.com/townsmcp/mg-saic-ha/stargazers


**Important Notes:** 
- **Using this integration causes the MG/SAIC mobile app to shut down if the same account is used, as per API requirements.**
- **To avoid issues, make sure to setup a Secondary Account on iSmart App.**

**Requirements:**
- Home Assistant 2025.12 or later.
- Confirmed compatible with Python 3.14, the runtime used by current Home Assistant core releases (2026.3+). No action needed on your part this is handled automatically by Home Assistant on supported installation methods.

## INSTALLATION
 
### Marketplace (Home Assistant 2026.11 and later)

Home Assistant 2026.11 brought HACS into Home Assistant itself as the **Marketplace**. MG SAIC is listed there.

1. Go to **Settings → Marketplace**.
2. Search for "MG SAIC" and open it.
3. Install it. Home Assistant asks you to accept a notice for community content the first time.
4. Restart Home Assistant.

Already installed through HACS? Nothing to do: when you update Home Assistant to 2026.11, HACS moves to the Marketplace by itself, and MG SAIC keeps updating from there.

### HACS (Home Assistant 2026.10 and earlier)
 
1. Ensure that HACS is installed.
2. Go to HACS
3. Search for "MG SAIC" and download the repository.
4. Restart Home Assistant.
### Manual Installation
 
1. Download the latest release from the [MG SAIC Custom Integration GitHub repository](https://github.com/townsmcp/mg-saic-ha/releases).
2. Unzip the release and copy the `mg_saic` directory to `custom_components` in your Home Assistant configuration directory.
3. Restart Home Assistant.

### Checking for updates

Home Assistant's dashboard doesn't always show a pending MG SAIC update by name, even when one is waiting — it's easy to assume you're up to date when you're not. See [Where to find updates](docs/troubleshooting.md#where-to-find-updates) if you're not sure which version you're running.

## CONFIGURATION
 
To add the integration to your local Home Assistant, click here:
 
[![Open your Home Assistant instance and open this repository in the Marketplace (or HACS before 2026.11).](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=townsmcp&repository=mg-saic-ha&category=integration)

This opens MG SAIC in the Marketplace on Home Assistant 2026.11 and later, or in HACS before that.
 
Install the integration, restart Home Assistant and then add the integration, either:
 
[<img src="https://github.com/user-attachments/assets/36459daa-a780-448a-82a5-19ee07ccd3f6">](https://my.home-assistant.io/redirect/config_flow_start?domain=mg_saic)
 
Or manually by:
 
1. Go to Configuration -> Integrations.
2. Click on the "+ Add Integration" button.
3. Search for "MG SAIC" and follow the instructions to set up the integration.
4. Select your type of account (email or phone), enter the details and select the region for your country ([which region to choose](docs/regions.md)). If your country isn't covered, choose **Custom** and enter the server address, region code and tenant ID yourself.
5. Once connected to the API, a list of available VINs associated with your account will be shown. Select the vehicle that you want to integrate and finish the process.
6. You will be asked which optional capabilities your vehicle has (heated seats, heated steering wheel, sunroof, window control, power tailgate, V2L, etc.). Tick the ones your car supports — this controls which entities are created. You can change these later via the integration's **Configure** (options) menu without re-adding the vehicle.
You may add additional vehicles by following the same steps as above.

### Polling while your car is discharging (V2L or a two-way charger)

From 1.5.0-beta12, while your car is powering something through V2L or a two-way charger, or has a V2L adapter in the charge port, it's polled **every 30 minutes** by default instead of every 5. This applies to every car, whether or not you tick **Has V2L**. Change it under **Configure** with **V2X Discharging Update Interval** and **V2L Adapter Connected Update Interval**.

**MG4 owners:** an MG4 discharging through a two-way charger reports *Charging (DC)*, not *V2X Discharging*, so it still uses the **DC Charging Update Interval** (5 minutes by default). Raise that if you want it polled less often while discharging. That also slows polling during real DC charging. Details: [Polling while discharging](docs/power-management.md#polling-while-discharging-v2l-and-two-way-chargers).
 
### Multiple Vehicles
 
If you have more than one MG/SAIC vehicle, you can add each one as a separate integration entry. Vehicles on the **same SAIC account** are fully supported — the integration uses a single shared API session per account, so adding a second vehicle does not interfere with the first.
 
If your vehicles are on different SAIC accounts, add each account separately in the same way.
 
### Changing or updating your password
 
If you change your iSmart password (in the mobile app or on SAIC's website), the stored password stops working. You **no longer need to delete and re-add** the integration:
 
* **Automatic prompt:** the next time the integration finds the old password is rejected, Home Assistant raises a **"Reauthentication needed"** notification. Click it, enter your new password, and the vehicle reconnects — every other setting is kept.
* **Do it yourself at any time:** open the integration and choose **Reconfigure** from the entry's menu, then enter the new password.
 
**A note on password length.** The integration sends your password to SAIC exactly as entered (hashed, and never truncated on our side). However, SAIC's own servers limit password length when a password is *set*, so a very long password generated by a password manager can be accepted by the app but silently shortened on SAIC's side — after which it will never match what you type here. If a long password fails to log in, set a shorter one (around **16 characters or fewer**, with no trailing spaces) in the iSmart app and use that. The password field also trims accidental leading/trailing spaces from pasting.
 
 

## MG India Support (Beta)

MG India runs on its own servers, so India cars use a separate client, maintained by [John Lazarus](https://github.com/john-lazarus). From 2.0.1-beta13 it tries MG India's newer server first and falls back to the older one. Vehicle status, lock/unlock, climate, windows, sunroof, heated seats and charging telemetry are supported.

Select **India** as your region during setup and follow the same configuration steps as above.

Don't run this integration and the India-only [mg-ismart-india-ha](https://github.com/john-lazarus/mg-ismart-india-ha) on the same MG India account at the same time: they would keep logging each other out and double the polling.

India support is in **beta** and actively looking for testers. Whether it works or not, please [open a new issue](https://github.com/townsmcp/mg-saic-ha/issues/new/choose) to tell us how it goes, with your model and year.

**Full detail — what's confirmed, what isn't, and PIN setup:** [docs/india.md](docs/india.md)


## Documentation

This README covers installation and initial setup. Everything else lives in its own page:

| Page | What's in it |
|---|---|
| [Sensors & Vehicle Profiles](docs/sensors.md) | Every sensor and binary sensor (including the ones that only exist on certain models), trip/efficiency and charging statistics, battery capacity measured over time and estimated battery health (battery fade), entity state reference, per-model vehicle profile notes, the battery capacity / fuel tank size overrides and the official battery health option, and negative charging power for cars that discharge while reporting charging |
| [Controlling Your Car](docs/controls.md) | Climate control (both control schemes), windows, the boot (including [one open/close Boot tile for your dashboard](docs/controls.md#one-boot-control-for-your-dashboard)), heated seats, scheduled charging (what's sent when, and what you see if you also use the iSmart app), and event-driven updates (including how they behave across restarts) |
| [MG India Support](docs/india.md) | Setup, what's confirmed working, and current limitations for India-region vehicles |
| [A Better Route Planner (ABRP)](docs/abrp.md) | Connecting your car's live data to ABRP |
| [Which Region to Choose](docs/regions.md) | Which MG server covers which country, and what to do if yours isn't listed |
| [Real-Time Push](docs/push.md) | Instant car-start and charging-stopped alerts from SAIC instead of 60-second polling: how to turn it on, the Push Status and Last Push sensors, the `mg_saic_push` event for automations, and how it keeps itself healthy |
| [Deep Sleep, Holiday Mode & Update Behaviour](docs/power-management.md) | Why the car sometimes goes quiet, the polling options that control it (including Holiday Mode, with its end time and Fully Quiet for dealer visits, Quiet Charging, and [polling while discharging](docs/power-management.md#polling-while-discharging-v2l-and-two-way-chargers) through V2L or a two-way charger, with a note for MG4 owners), and how to tell whether your data — including charging data — is current |
| [Troubleshooting & FAQ](docs/troubleshooting.md) | Common problems, enabling debug logging, [acting on a failed command in an automation](docs/troubleshooting.md#acting-on-a-failed-command-in-an-automation) (e.g. checking the A/C actually started), the **Read cached status** action (reads SAIC's stored copy of your car's status without waking it), and the diagnostic tools in `tools/` |


## Contributing
 
Contributions are welcome! If you have any suggestions or find any issues, please open an [issue](https://github.com/townsmcp/mg-saic-ha/issues) or a [pull request](https://github.com/townsmcp/mg-saic-ha/pulls).

The integration, including its entity names, states and options, is available in English, Dutch, Spanish, French, Portuguese and Thai (`custom_components/mg_saic/translations`). Corrections from native speakers are very welcome, especially for Thai, which is new and hasn't been checked by one yet.
 
## Credits
 
The global/EU backend runs on [`mg-saic-client`](https://github.com/townsmcp/saic-python-client-ng), our maintained fork of [saic-ismart-client-ng](https://github.com/SAIC-iSmart-API/saic-python-client-ng). Huge thanks to that original project and its developers/contributors, whose work this builds on. Included under the MIT License.
 
Special thanks to ad-ha for creating the original integration and for the hard work put into building and maintaining it in its previous stages. This repository continues that work.
 
India region support is built on the work of [John Lazarus](https://github.com/john-lazarus) ([john-lazarus](https://github.com/john-lazarus)), who reverse-engineered the MG India TAP protocol and created the [mg-ismart-india-ha](https://github.com/john-lazarus/mg-ismart-india-ha) client this integration uses. John maintains the India backend. Included under the MIT License.
 
## License
 
This project is licensed under the MIT License. See the LICENSE file for details.
 
## Disclaimer
THIS PROJECT IS NOT IN ANY WAY ASSOCIATED WITH OR RELATED TO THE SAIC MOTOR OR ANY OF ITS SUBSIDIARIES. The information here and online is for educational and resource purposes only and therefore the developers do not endorse or condone any inappropriate use of it, and take no legal responsibility for the functionality or security of your devices.
