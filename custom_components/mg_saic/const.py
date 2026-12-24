# File: const.py

import logging
import voluptuous as vol
from homeassistant.helpers import config_validation as cv
from datetime import timedelta
from enum import Enum
from typing import Union

LOGGER = logging.getLogger(__package__)

DOMAIN = "mg_saic"

# API Base Urls. The keys are stored in config entries: never rename one (what
# the form shows is REGION_LABELS). Which countries use which server comes from
# MG's own country lookup (Dec 2026), listed in docs/regions.md.
REGION_BASE_URIS = {
    "EU": "https://gateway-mg-eu.soimt.com/api.app/v1/",
    "China": "https://tap-cn.soimt.com/api.app/v1/",
    "Australia": "https://gateway-mg-au.soimt.com/api.app/v1/",
    "Brazil": "https://gateway-mg-br.soimt.com/api.app/v1/",
    "Israel": "https://gateway-mg-il.soimt.com/api.app/v1/",
    "Turkey": "https://gateway-mg-tr.soimt.com/api.app/v1/",
    "India": "https://gateway-mg-in.soimt.com/api.app/v1/",
    "Thailand": "https://gateway-mg-th.soimt.com/api.app/v1/",
    "Mexico": "https://gateway-mg-use.soimt.com/api.app/v1/",
    "Middle East and North Africa": "https://gateway-mg-gcc.soimt.com/api.app/v1/",
    "Southern and East Africa": "https://gateway-mg-za.soimt.com/api.app/v1/",
    "Indonesia": "https://gateway-mg-id.soimt.com/api.app/v1/",
    "Rest of World": "https://gateway-mg-eu.soimt.com/api.app/v1/",
}

# Region codes sent in the REGION request header (see saic-python-client-ng
# SaicApiConfiguration).  These follow the upstream mqtt-gateway convention.
REGION_API_CODES = {
    "EU": "eu",
    "China": "cn",
    "Australia": "au",
    "Brazil": "br",
    "Israel": "il",
    "Turkey": "tr",
    "India": "in",
    "Thailand": "th",
    "Mexico": "use",
    "Middle East and North Africa": "gcc",
    "Southern and East Africa": "za",
    "Indonesia": "id",
    "Rest of World": "eu",
}

# Default tenant ID (EU production value; part of the request signature).
DEFAULT_TENANT_ID = "459771"

# Config flow option for a user-supplied endpoint (base URI / region code /
# tenant ID), for markets that run on separate SAIC infrastructure.
REGION_CUSTOM = "Custom"

# Shown instead of the stored name where that doesn't say who it's for.
REGION_LABELS = {
    "EU": "Europe, including the UK",
    "Australia": "Australia and New Zealand",
    "Brazil": "Brazil, Latin America and the Caribbean",
    "Rest of World": "Rest of World (European server)",
}

# Regions for selection in the config flow: stored name -> what the form shows
REGION_CHOICES = {
    region: REGION_LABELS.get(region, region)
    for region in (*REGION_BASE_URIS, REGION_CUSTOM)
}

# Phone Login Country Codes
COUNTRY_CODES = [
    {"code": "+1", "country": "USA"},
    {"code": "+7", "country": "Russia"},
    {"code": "+20", "country": "Egypt"},
    {"code": "+27", "country": "South Africa"},
    {"code": "+30", "country": "Greece"},
    {"code": "+31", "country": "Netherlands"},
    {"code": "+32", "country": "Belgium"},
    {"code": "+33", "country": "France"},
    {"code": "+34", "country": "Spain"},
    {"code": "+36", "country": "Hungary"},
    {"code": "+39", "country": "Italy"},
    {"code": "+40", "country": "Romania"},
    {"code": "+41", "country": "Switzerland"},
    {"code": "+43", "country": "Austria"},
    {"code": "+44", "country": "United Kingdom"},
    {"code": "+45", "country": "Denmark"},
    {"code": "+46", "country": "Sweden"},
    {"code": "+47", "country": "Norway"},
    {"code": "+48", "country": "Poland"},
    {"code": "+49", "country": "Germany"},
    {"code": "+52", "country": "Mexico"},
    {"code": "+53", "country": "Cuba"},
    {"code": "+54", "country": "Argentina"},
    {"code": "+55", "country": "Brazil"},
    {"code": "+56", "country": "Chile"},
    {"code": "+57", "country": "Colombia"},
    {"code": "+58", "country": "Venezuela"},
    {"code": "+60", "country": "Malaysia"},
    {"code": "+61", "country": "Australia"},
    {"code": "+62", "country": "Indonesia"},
    {"code": "+63", "country": "Philippines"},
    {"code": "+64", "country": "New Zealand"},
    {"code": "+65", "country": "Singapore"},
    {"code": "+66", "country": "Thailand"},
    {"code": "+81", "country": "Japan"},
    {"code": "+82", "country": "South Korea"},
    {"code": "+86", "country": "China"},
    {"code": "+90", "country": "Turkey"},
    {"code": "+91", "country": "India"},
    {"code": "+351", "country": "Portugal"},
    {"code": "+355", "country": "Albania"},
    {"code": "+357", "country": "Cyprus"},
    {"code": "+358", "country": "Finland"},
    {"code": "+359", "country": "Bulgaria"},
    {"code": "+370", "country": "Lithuania"},
    {"code": "+371", "country": "Latvia"},
    {"code": "+372", "country": "Estonia"},
    {"code": "+373", "country": "Moldova"},
    {"code": "+385", "country": "Croatia"},
    {"code": "+386", "country": "Slovenia"},
    {"code": "+387", "country": "Bosnia and Herzegovina"},
    {"code": "+389", "country": "North Macedonia"},
    {"code": "+420", "country": "Czech Republic"},
    {"code": "+421", "country": "Slovakia"},
    {"code": "+381", "country": "Serbia"},
    {"code": "+382", "country": "Montenegro"},
    {"code": "+354", "country": "Iceland"},
    {"code": "+353", "country": "Ireland"},
    {"code": "+380", "country": "Ukraine"},
    {"code": "+596", "country": "Martinique"},
    {"code": "+852", "country": "Hong Kong"},
    {"code": "+966", "country": "Saudi Arabia"},
    {"code": "+971", "country": "United Arab Emirates"},
    {"code": "+972", "country": "Israel"},
    # The rest of the iSMART app's own list (Dec 2026)
    {"code": "+51", "country": "Peru"},
    {"code": "+84", "country": "Vietnam"},
    {"code": "+92", "country": "Pakistan"},
    {"code": "+212", "country": "Morocco"},
    {"code": "+213", "country": "Algeria"},
    {"code": "+216", "country": "Tunisia"},
    {"code": "+218", "country": "Libya"},
    {"code": "+225", "country": "Ivory Coast"},
    {"code": "+228", "country": "Togo"},
    {"code": "+229", "country": "Benin"},
    {"code": "+230", "country": "Mauritius"},
    {"code": "+233", "country": "Ghana"},
    {"code": "+234", "country": "Nigeria"},
    {"code": "+241", "country": "Gabon"},
    {"code": "+242", "country": "Republic of the Congo"},
    {"code": "+243", "country": "Democratic Republic of the Congo"},
    {"code": "+244", "country": "Angola"},
    {"code": "+248", "country": "Seychelles"},
    {"code": "+250", "country": "Rwanda"},
    {"code": "+255", "country": "Tanzania"},
    {"code": "+256", "country": "Uganda"},
    {"code": "+257", "country": "Burundi"},
    {"code": "+258", "country": "Mozambique"},
    {"code": "+260", "country": "Zambia"},
    {"code": "+261", "country": "Madagascar"},
    {"code": "+263", "country": "Zimbabwe"},
    {"code": "+264", "country": "Namibia"},
    {"code": "+265", "country": "Malawi"},
    {"code": "+266", "country": "Lesotho"},
    {"code": "+267", "country": "Botswana"},
    {"code": "+268", "country": "Swaziland"},
    {"code": "+269", "country": "Comoros"},
    {"code": "+297", "country": "Aruba"},
    {"code": "+298", "country": "Faroe Islands"},
    {"code": "+352", "country": "Luxembourg"},
    {"code": "+356", "country": "Malta"},
    {"code": "+375", "country": "Belarus"},
    {"code": "+377", "country": "Monaco"},
    {"code": "+502", "country": "Guatemala"},
    {"code": "+506", "country": "Costa Rica"},
    {"code": "+507", "country": "Panama"},
    {"code": "+509", "country": "Haiti"},
    {"code": "+591", "country": "Bolivia"},
    {"code": "+593", "country": "Ecuador"},
    {"code": "+595", "country": "Paraguay"},
    {"code": "+598", "country": "Uruguay"},
    {"code": "+599", "country": "Curaçao"},
    {"code": "+855", "country": "Cambodia"},
    {"code": "+961", "country": "Lebanon"},
    {"code": "+962", "country": "Jordan"},
    {"code": "+964", "country": "Iraq"},
    {"code": "+965", "country": "Kuwait"},
    {"code": "+968", "country": "Oman"},
    {"code": "+970", "country": "Palestinian territories"},
    {"code": "+973", "country": "Bahrain"},
    {"code": "+974", "country": "Qatar"},
    {"code": "+977", "country": "Nepal"},
    {"code": "+992", "country": "Tajikistan"},
    {"code": "+997", "country": "Kazakhstan"},
    {"code": "+998", "country": "Uzbekistan"},
    {"code": "+1868", "country": "Trinidad and Tobago"},
    {"code": "+1876", "country": "Jamaica"},
]

# Conversion factors
PRESSURE_TO_BAR = 0.04
DATA_DECIMAL_CORRECTION = 0.1
DATA_DECIMAL_CORRECTION_SOC = 0.1
DATA_100_DECIMAL_CORRECTION = 0.01

# Conversion factors for charging data
CHARGING_CURRENT_FACTOR = 0.05
CHARGING_VOLTAGE_FACTOR = 0.25

# Per-vehicle-series profiles.
#
# The SAIC API exposes some values (notably AC temperature index scale and
# totalBatteryCapacity) inconsistently or unreliably across models, so these
# are tracked here per series rather than trusted from the API response.
# Series codes come from VinInfo.series (e.g. "EH32SP3", "MIS3E S") and are
# matched as a substring, consistent with the existing detection pattern.
#
# Fields:
#   min_temp / max_temp / temp_offset: AC temperature index mapping. See
#       MGSAICDataUpdateCoordinator.get_ac_temperature_idx for usage.
#   battery_capacity_kwh: known-good usable battery capacity in kWh, used to
#       override the API's totalBatteryCapacity field when it is known to be
#       inaccurate. None means "trust the API value" (no override).
#
# Sources: EH32 (MG4 Electric) values were already present in this codebase
# prior to this table's introduction. MIS3E (MGS6 EV) values confirmed
# against MG UK's official spec sheet and cross-referenced with EV Database,
# electrive.com, and Carwow (77 kWh gross / 74.3 kWh usable, same across
# single-motor Long Range and Dual Motor variants).
VEHICLE_PROFILES = {
    "P12L": {  # MG IM5 (IM Motors, "IM presented by MG Motor") — BEV liftback saloon. See #326.
        # Reported by tabannis (#326): iSmart app showed AC on, 20°C, Auto (owner
        # confirmed by sitting in the car — genuinely cooling). Debug logs showed
        # 'P12L' as unprofiled, falling to DEFAULT_VEHICLE_PROFILE (fan_speed
        # scheme). A follow-up screenshot of the HA Climate Ctrl card confirmed the
        # failure: Mode showed "Fan only" (plus an irrelevant Fan mode "Medium"
        # slider) while the car was genuinely cooling. This is the exact #277
        # (MGS5) signature: DEFAULT maps remoteClimateStatus=2 (the car's real
        # "cooling" status) to climate_status_fan_only={2}, not cool.
        #
        # The IM5/IM6 are a separate platform from the classic MG ICE-derived
        # range, architecturally contemporary with the MGS6/MGS5 (MIS3E/MZS3E).
        # tabannis confirmed (#326 comments) the iSmart app shows Temperature +
        # AC on/off with NO fan-speed control, matching mode_select rather than
        # fan_speed — so this profile mirrors MIS3E's mode_select mapping:
        #   climate_mode_cool / climate_status_cool = 2  — CONFIRMED (screenshot:
        #       genuine cooling while unprofiled DEFAULT reported the status-2
        #       -derived "Fan only" state)
        # RESOLVED 2026-09-13 (tabannis, #326): a step-by-step test plus debug
        # log settled the ambiguous-mode question independently on THIS car,
        # not just inherited from MIS3E. Sequence, from the log
        # (AC_Logs_2_mg_saic_redacted.txt, times UTC):
        #   07:23 HA sends Heat (old profile: byte 4 at 22°C, idx=8) -> car
        #     heated fast and OVERSHOT the 22°C target, reaching 28°C by
        #     07:30 and continuing to climb -- setpoint was not respected.
        #   07:36 app's "Low" button -> remoteClimateStatus went to 2 (not
        #     3), car cooled hard.
        #   ~07:47 app's "High" button -> remoteClimateStatus stayed at 2
        #     (no transition logged -- same value as Low), but the car
        #     genuinely heated (temperature had been left high from the
        #     previous step). Old profile's climate_status_cool={2,3}
        #     unconditionally read status 2 as "cool" with no disambiguation
        #     (climate_mode_cool != climate_mode_heat under the old 2/4
        #     split), so the integration showed "cool" while the car heated
        #     -- exactly the report ("expected heat"/"expected heat", twice).
        # This is the same signature independently found on the AH4EM
        # (#243/#336): the app's own Low/High buttons both drive the single
        # ambiguous general mode (byte 2), differing only by target
        # temperature, not a pair of genuinely separate remote-only bytes.
        # climate_mode_heat=2 + cool_uses_start_ac=True (already in place
        # below, previously just mirrored from MIS3E) is CONFIRMED correct
        # by this test, not merely inherited.
        #
        # climate_mode_defrost=5 is also now CONFIRMED directly: HA's own
        # Front Defrost preset sent byte 5 at 08:19:50 and
        # remoteClimateStatus echoed 5 immediately, matching climate_status_
        # defrost={5} with no ambiguity.
        #
        # The one part of the report that looks like a bug but isn't:
        # tabannis saw the Climate Mode read "cool" while Front Defrost was
        # running and expected "heat". This is the same, already-documented
        # MIS3E finding that front defrost runs via the compressor
        # (dehumidify), not the heater -- "cool" is the mechanically
        # accurate label here, not a mislabel; the "heat" expectation is
        # intuitive but not how the hardware works.
        #
        # STILL UNCONFIRMED: climate_mode_max_cool (3) and climate_mode_fan_
        # only (1) were not exercised by this test -- the app's own "Low"
        # sent byte 2, not 3, so unlike AH4EM (#243, byte 3 independently
        # confirmed real via HA's own Max Cool preset) there is not yet any
        # evidence byte 3 does anything distinct on this car at all.
        #
        # climate_mode_max_heat is deliberately still NOT set. The 07:23
        # overshoot (continuing past the 22°C target to 28°C) is suggestive
        # of a fixed/setpoint-ignoring mode 4, the same shape as MIS3E/EP21 --
        # but that is inferred from an incidental overshoot, not the
        # deliberate low-temperature test (send mode 4 at the coldest
        # supported setting, see whether it still blasts hot) that settled
        # this rigorously for MIS3E. Worth running if tabannis wants the
        # HIGH preset to use a stronger dedicated mode rather than the
        # ambiguous one.
        #
        # AC-gates-heat quirk (tabannis, #326: "to get heat or cool, the AC
        #       has to be on. No AC, no heat") mirrors the MGS6 (James, same
        #       thread) — supporting evidence the MIS3E-inherited values are
        #       directionally right, though not a wire confirmation.
        #
        # Temperature range/offset: 16-28°C / offset 2 — CONFIRMED by tabannis
        # (#326: "16 - 28°C plus a Low and a High"), matches what was already
        # set from DEFAULT.
        #
        # Battery capacity: 96.5 kWh USABLE (100 kWh nominal). tabannis
        # confirmed (#326) his car is
        # the Long Range variant, i.e. the 100 kWh NCM/800V pack — resolving
        # the ambiguity noted below. The log shows the same bogus
        # totalBatteryCapacity=725 placeholder seen on EC32/AS33P/S12L
        # (bmsPackSOCDsp=479 x 725 = realtimePower=347 exactly, confirming
        # it's pure SOC arithmetic on the placeholder, not a measured value),
        # and bmsPackVol=3032 (~758V, 800V-class) independently corroborates
        # the 100 kWh Long Range/Performance pack (same cross-check pattern as
        # S12L/#53). The IM5 also ships a 75 kWh Standard Range (LFP, 400V)
        # variant that 'P12L' cannot yet distinguish from Long
        # Range/Performance by series code alone (same unresolved ambiguity as
        # S12L/IM6 Premium vs Platinum, #53) — if a Standard Range owner's car
        # is later found to also report 'P12L', this entry will need
        # splitting by a better discriminator (e.g. the ~400V vs ~758V
        # bmsPackVol split used here). No charging_capacity_correction is
        # applied — same as S12L, this is a display-only capacity override,
        # not an energy-scaling correction.
        "min_temp": 16,
        "max_temp": 28,
        "temp_offset": 2,
        "battery_capacity_kwh": 96.5,  # usable; 100 nominal
        "fuel_tank_litres": None,  # BEV — no fuel (mirrors DEFAULT)
        "climate_control_scheme": "mode_select",
        "climate_mode_cool": 2,        # CONFIRMED (#326 screenshot + logs)
        "climate_mode_fan_only": 1,    # unconfirmed on IM5 (no app control seen)
        "climate_mode_heat": 2,        # CONFIRMED 2026-09-13 (#326 test+log, see
        # above) -- same mode as cool; direction set by temperature alone
        "climate_mode_max_cool": 3,    # unconfirmed on IM5 -- app's own "Low" sends
        # byte 2, not 3 (see above); unlike AH4EM, no evidence yet that byte 3 does
        # anything distinct on this car
        "climate_mode_defrost": 5,     # CONFIRMED 2026-09-13 (#326 test+log, see above)
        "cool_uses_start_ac": True,    # CONFIRMED 2026-09-13 required, see above
        "climate_status_cool": {3},
        "climate_status_fan_only": {1},
        "climate_status_heat": {2},
        "climate_status_defrost": {5},
        # Unused under mode_select (no FAN_MODE feature is exposed — see
        # climate.py), but kept for consistency with MIS3E/MZS3E and as a
        # safe fallback should the scheme ever need revisiting.
        "fan_speed_low": 1,
        "fan_speed_medium": 2,
        "fan_speed_high": 3,
        "temp_idx_inverted": False,
        "supports_target_soc": True,
        "supports_charging_current_limit": True,
        "reliable_fuel_range_elec": True,
        "charging_capacity_correction": None,
        "model_year_override": None,
        "has_rear_doors": True,
        "has_rear_windows": True,
    },
    "ZP22": {  # MG3 Hybrid (HEV) — see #258
        "min_temp": 16,
        "max_temp": 30,
        "temp_offset": 2,
        "battery_capacity_kwh": None,
        # MG3 Hybrid+ (HEV) petrol tank: 36 L (official spec, consistent across
        # markets; the petrol-only MG3 is 45 L but isn't this series). (#301)
        "fuel_tank_litres": 36.0,
        # start_ac reports remoteClimateStatus=2 while running — whether it is
        # heating or cooling (the car can't distinguish, it just drives to the
        # requested temperature). Map 2 to the on-state so the mode read-back
        # isn't mis-decoded as fan_only, and clear fan_only (this car has none).
        "climate_status_cool": {2},
        "climate_status_fan_only": set(),
        # This car only honours the SIMPLE start_ac command (temperature only).
        # The full control_climate command (with the fan-speed byte) — which
        # both "Cool" and "Front Defrost" ride on — is silently ignored: the car
        # echoes remoteClimateStatus=3 (or stays 0 for defrost) but never
        # actions it. Confirmed from user HVAC tests + logs (#258). So route
        # Cool via start_ac, drop the fan slider, and don't offer Front Defrost.
        "cool_uses_start_ac": True,
        "has_front_defrost": False,
        # The car tracks only the driver window. passengerWindow comes back a
        # phantom (stuck =1) and there are no real rear-window sensors — the
        # iSmart app itself shows only the driver window (WINDOW bitmask 1000).
        "has_front_passenger_window": False,
        "has_rear_windows": False,
        # HEV (no plug) → no Target SOC. Also already gated by vehicle_type,
        # but set explicitly so the profile is self-describing.
        "supports_target_soc": False,
    },
    "ZS32": {  # MG ZS Hybrid+ (2025, HEV; series 'ZS32 EU') — see #441
        # Same hybrid system as the MG3 Hybrid+ (ZP22), and it behaves the
        # same way (owner's tests, 18 Oct 2026):
        # - the iSmart app's HIGH and LOW both make the car report
        #   remoteClimateStatus=2 (HIGH also starts the engine for heat);
        # - our full climate command (control_climate, with the fan byte)
        #   is echoed as status 3 with the A/C light on, but the fan never
        #   blows -- so route Cool / Heat / the presets through start_ac;
        # - only the driver window is reported (WINDOW bitmask 1000, and the
        #   app shows only that one).
        # Temperature (decrypted iSmart traffic from the owner, 21 Oct 2026):
        # the app offers LOW, 18-32 C and HIGH, sending paramId 20 as
        # LOW = 1, 18 C = 4 ... 32 C = 18 (temp - 14), HIGH = 19; 2 and 3 are
        # never sent. Until 1.4.0-beta21 this copied the MG3 Hybrid+'s 16-30 C,
        # so Cool sent 2 and Heat 30 C rather than HIGH. LOW and HIGH sit at
        # the two ends of the range, as on the MGS6 (17 = LOW, 33 = HIGH), so
        # Cool / the Low preset send the app's LOW and Heat / the High preset
        # its HIGH. The petrol ZS may share the series code.
        "min_temp": 17,
        "max_temp": 33,
        "temp_offset": 3,
        "temp_index_map": {
            17: 1,  # LOW
            **{t: t - 14 for t in range(18, 33)},
            33: 19,  # HIGH
        },
        "battery_capacity_kwh": None,
        # 41 L petrol tank, from the owner (#441).
        "fuel_tank_litres": 41.0,
        "climate_status_cool": {2},
        "climate_status_fan_only": set(),
        "cool_uses_start_ac": True,
        "has_front_defrost": False,
        "has_front_passenger_window": False,
        "has_rear_windows": False,
        "supports_target_soc": False,
    },
    "EH32": {  # MG4 Electric
        # Charger input readings (#408), same scales as the MGS6. Checked on
        # an owner's log (#419), 11 Oct 2026, AC charging overnight:
        #   onBdChrgrAltrCrntInptCrnt 148-150 x0.2 -> 29.6-30 A (a 32 A charger)
        #   onBdChrgrAltrCrntInptVol  115-117 x2   -> 230-234 V
        #   so about 6.9 kW in, beside 6.5 kW reaching the pack
        #   (bmsPackCrnt 19665 -> 16.75 A at bmsPackVol 1550 -> 387.5 V).
        # NOT the requested current: bmsChrgOtptCrntReq read 108-116 beside
        # those 16-17 A, which fits neither x0.05 (5.8 A) nor x0.5 (58 A).
        # Nor the handbrake: handBrake read 0 parked and driving.
        "obc_input_current_factor": 0.2,
        "obc_input_voltage_factor": 2.0,
        "min_temp": 17,
        "max_temp": 33,
        "temp_offset": 3,
        "battery_capacity_kwh": None,
        # remoteClimateStatus decode, confirmed from decrypted iSmart traffic
        # and live telemetry (PR #173, kindel0): 2 = HEAT (PTC resistive heater
        # active), 3 = COOL (compressor active). 4 is assumed fan-only by
        # elimination (not independently confirmed). The MG4 heats with the
        # compressor OFF and the AUTO fan value — see the heat path in
        # climate.py (_set_hvac_fan_speed).
        "climate_status_cool": {3},
        "climate_status_heat": {2},
        "climate_status_fan_only": {4},
        # Fan speed values for cooling mode (1=low, 2=med, 3=high).
        # Byte values 4 and 5 are NOT higher fan speeds — on MG4-family cars
        # they trigger heating/front-defrost. Sending 5 as "High" put the car
        # into front defrost and made it report remoteClimateStatus=5 (which the
        # integration then read as defrost, not cooling). See #243. Keep the
        # slider strictly within the safe 1/2/3 range.
        "fan_speed_low": 1,
        "fan_speed_medium": 2,
        "fan_speed_high": 3,
        # Temperature index direction: False = forward (low temp -> low idx)
        "temp_idx_inverted": False,
        # Whether the car supports setting a Target SOC via the SAIC API.
        # True for most BEV/PHEV models; set False for models where the iSmart
        # app does not expose this control (prevents an always-Unknown entity).
        "supports_target_soc": True,
        # Whether the fuelRangeElec field in basicVehicleStatus is reliable for
        # this model.  When False the electric range sensor falls back to
        # bmsEstdElecRng from chrgMgmtData (estimated range after full charge)
        # instead of the per-second live value, which the API returns as -128.
        "reliable_fuel_range_elec": True,
    },
    "AH4EM": {  # MG4 EV URBAN (entry variant; series 'AH4EM L')
        # Confirmed by olflo (#243) through direct testing. Despite being an
        # MG4, this variant does NOT use the fan-speed scheme of the standard
        # MG4 (EH32). It uses mode_select: the API's "fan_speed" byte is a MODE
        # selector that the car echoes back verbatim as remoteClimateStatus.
        # Confirmed with the AC command on (value sent == remoteClimateStatus):
        #   1 -> fan only    (HVAC runs but does not condition the air)
        #   2 -> auto/normal (follows the requested temperature -- see below)
        #   3 -> max cool    (cools regardless of requested temperature)
        #   5 -> front defrost
        #
        # Mode 2 confirmed by MarcThu (#336), two runs a day apart, same mode
        # both times: temperature set LOW -> genuinely cold air, higher fan;
        # temperature set HIGH -> genuinely warm air, slower fan, more toward
        # the windscreen. So unlike the sister MG4 (EH32), where mode 2 is a
        # FIXED heat mode (PR #173, decrypted traffic) and mode 3 is a fixed
        # cool mode -- two distinct, non-overlapping modes -- on THIS car mode
        # 2 is a single general-purpose mode that follows temperature in
        # either direction, and mode 3 is a separate, stronger cool-only mode.
        # The two MG4 variants are NOT interchangeable; do not carry a change
        # from one profile to the other without equivalent confirmation.
        #
        # This resolved the original complaint in #336: HA's plain Cool always
        # sent mode 3, which ignores the requested temperature and always
        # cools -- so asking for 28°C still produced cold air. Cool and Heat
        # now both use mode 2, differing only in the temperature sent
        # alongside it, matching what the app's own slider does.
        #
        # cool_uses_start_ac=True because mode 2 makes remoteClimateStatus
        # ambiguous between Cool and Heat -- the status code alone can't say
        # which is running, only what we last asked for can (climate.py
        # trusts the locally-tracked mode; climate_mode_from_status on the
        # coordinator does the same via requested_hvac_mode, for the separate
        # Climate Mode sensor). Modes 1/3/5 are unambiguous and still resolve
        # normally.
        #
        # Temperature range/offset follow the MG4 (EH32); the car honours a
        # target temperature under mode 2, confirmed by the cold/warm split
        # above. Not independently re-verified beyond that split -- revisit if
        # an owner reports the target temperature landing wrong.
        # The 12 V battery voltage this car reports reads about 3 V low. Measured
        # by @hoffeck (#407, Oct 2026) against a Bluetooth monitor on the
        # battery, 16 steady pairs across parked, driving, AC and DC charging:
        #
        #     reported   monitor        reported   monitor
        #       9.4      12.57           10.6      13.47-13.57
        #       9.5      12.61-12.68     10.7      13.54-13.57
        #       9.6      12.74           10.8      13.63
        #       9.7      12.79           11.8      14.61
        #      10.4      13.38
        #      10.5      13.39-13.48
        #
        # Not a scale (the best one is up to 0.55 V out) and not quite a fixed
        # offset either (+3.1 V parked, +2.85 V on the move, so +3.0 is up to
        # 0.19 V out). A straight line, reported x 0.82 + 4.85, is within
        # 0.09 V of all 16, which is about what the car's 0.1 V steps allow.
        #
        # Two readings it does not fit, both moments when the car's figure
        # had not caught up with the battery: the first poll of a trip
        # (reported 10.2 with the monitor at 12.0-12.4) and a poll during
        # "Connecting" on a DC charger (9.4 with the monitor already at 13.4).
        # The sensor carries the car's own figure as an attribute for those.
        "aux_battery_voltage_correction": (0.82, 4.85),
        "min_temp": 17,
        "max_temp": 33,
        "temp_offset": 3,
        "battery_capacity_kwh": None,
        "temp_idx_inverted": False,
        "supports_target_soc": True,
        "reliable_fuel_range_elec": True,
        # --- mode_select climate scheme ---
        "climate_control_scheme": "mode_select",
        "climate_mode_fan_only": 1,
        "climate_mode_cool": 2,        # auto/normal -- follows requested temp
        "climate_mode_heat": 2,        # same mode; direction set by temp alone
        "climate_mode_max_cool": 3,    # confirmed cool-only, ignores temp
        "climate_mode_defrost": 5,
        "cool_uses_start_ac": True,    # mode 2 is ambiguous -- see notes above
        # Max Cool also pins the setpoint to the profile minimum, on top of
        # using the genuinely stronger mode 3 -- belt and braces.
        #
        # CORRECTION (#336): an earlier version of this comment claimed Max
        # Cool matches the app's one-tap LOW-cool button. It doesn't.
        # @MarcThu checked directly -- the app's dedicated LOW and HIGH
        # buttons both report mode 2 (same as the slider), never mode 3:
        #   LOW:  remoteClimateStatus previous=0, current=2
        #   HIGH: remoteClimateStatus previous=0, current=2
        # So mode 3, while genuinely real and confirmed cool-only (#243), does
        # not appear to be reachable through any control the app itself
        # offers -- Max Cool is a capability this integration adds beyond
        # what the app can do, the same way the Defrost preset already is,
        # not a mirror of an existing app feature.
        "max_cool_forces_min_temp": True,
        "climate_status_fan_only": {1},
        "climate_status_cool": {3},    # only the UNAMBIGUOUS cool-only mode
        "climate_status_heat": {2},    # gates whether Heat is offered at all;
        # the actual mode-2 resolution goes through requested_hvac_mode, not
        # this set -- see climate_mode_from_status.
        "climate_status_defrost": {5},
    },
    "MIS3E": {  # MGS6 EV (Long Range and Dual Motor)
        # Extra charging readings whose scale has been checked on this car
        # (#408). 5 Oct 2026, AC charging at a wall charger showing 10.5 A,
        # 238 V, 2.5 kW:
        #   onBdChrgrAltrCrntInptCrnt 51   x0.2 -> 10.2 A
        #   onBdChrgrAltrCrntInptVol 117-120 x2 -> 234-240 V
        #   bmsChrgOtptCrntReq 102-105    x0.05 -> 5.1-5.25 A, beside a pack
        #     current of 5.0-5.4 A (1023 with its "V" flag set = no value)
        # The scales are NOT the same on every model -- an HS PHEV reported
        # bmsChrgOtptCrntReq 81 beside ~15 A -- so these sensors only exist
        # where a profile gives the factor.
        "charge_current_request_factor": 0.05,
        "obc_input_current_factor": 0.2,
        "obc_input_voltage_factor": 2.0,
        "min_temp": 16,
        "max_temp": 30,
        "temp_offset": 2,  # retained for the fallback formula; index map takes priority
        "battery_capacity_kwh": 74.3,
        # Temperature index: NOT inverted. Confirmed by decrypting the iSmart
        # app's own climate commands (2026-07-04):
        #   16°C→1, 19°C→5, 22/23°C→9, 25°C→11, 28°C→14, 30°C→19
        # The earlier "idx=14 at 16°C, inverted" note was an incorrect inference
        # made before request decryption was available — the decrypted app
        # traffic supersedes it. The middle of the range (17–28°C) is a clean
        # idx = temp - 14; the two extremes are special values (16°C→1, 30°C→19),
        # so a direct lookup map is used rather than a linear formula.
        "temp_idx_inverted": False,
        "temp_index_map": {
            16: 1,
            17: 3,
            18: 4,
            19: 5,
            20: 6,
            21: 7,
            22: 8,
            23: 9,
            24: 10,
            25: 11,
            26: 12,
            27: 13,
            28: 14,
            29: 16,   # interpolated (not directly captured)
            30: 19,
        },
        "supports_target_soc": True,
        "reliable_fuel_range_elec": True,
        # The SAIC API incorrectly reports modelYear='2024' for the MGS6 EV.
        # The MGS6 launched globally to dealerships in November 2025 — there is
        # no 2024 model year variant.  Override to the correct value.
        "model_year_override": "2025",
        # --- mode_select climate scheme ---
        # The MGS6's iSmart app exposes only temperature + AC on/off (no fan
        # control at all — confirmed by the owner). Decrypted climate commands
        # (rvcReqType=6) show paramId 19 as a MODE selector, not a fan speed:
        #   2 = cool (auto fan, follows target temp)  — CONFIRMED
        #   1 = fan only (no heating or cooling)       — CONFIRMED 2026-09-13
        #   3 = max cool (fixed, setpoint ignored)     — CONFIRMED 2026-09-12
        #   4 = heat (fixed max, setpoint ignored)     — CONFIRMED 2026-09-12
        #   5 = defrost / front windscreen            — CONFIRMED (front demist)
        #   0 = off                                   — CONFIRMED
        #
        # Front defrost detail (decrypted capture 2026-07-15): the app sends
        # rvcReqType=6 with paramId 19=5 AND paramId 20=8 — i.e. mode 5 bundled
        # with temperature index 8 = 22°C. It does NOT drop the temperature to
        # minimum; the A/C running during defrost is inherent to demisting
        # (dehumidification), not a cold setpoint. The car auto-cancels defrost
        # after ~10 minutes (the app warns of this) and remoteClimateStatus
        # returns to 0. HA's Front Defrost switch and Defrost preset both send
        # mode 5 at index 8 (22°C) -- the 2026-11-25 capture confirmed the app
        # still does, with its own slider at High. The one byte that differed
        # was the AC flag (paramId 22): the app sends it off, and from
        # 2.0.0-beta11 both HA paths send it as climate_ac_flag says (below).
        #
        # Rear defrost is NOT part of this mode enum: it is a separate command
        # (rvcReqType=32, paramId 23=1) that sets rmtHtdRrWndSt and leaves
        # remoteClimateStatus untouched at 0, running concurrently with any
        # climate mode. It is therefore a standalone switch, never a preset.
        # Fan-only, heat, and max-cool were all unconfirmed on this model (no
        # app control for any of them) until the 2026-09-12/13 tests below
        # settled all three.
        "climate_control_scheme": "mode_select",
        "climate_mode_cool": 2,        # CONFIRMED (decrypted app traffic)
        "climate_mode_defrost": 5,     # CONFIRMED (front windscreen button)
        "climate_mode_fan_only": 1,    # CONFIRMED 2026-09-13, see note below
        # CONFIRMED 2026-09-13 (James, MGS6 EV): sent mode 1 directly via
        # mg_saic.start_climate. remoteClimateStatus went to 1, fans ran at
        # full blast, and the air was neither hot nor cold -- exterior
        # temperature held flat throughout, and interior temperature had
        # already started drifting up before the command even took effect
        # (residual/ambient warming, unrelated to the command), then
        # continued at the same gentle rate rather than jumping the way
        # confirmed heat (mode 4) did. Mode 1 does not condition the air at
        # all -- genuine fan-only, as already assumed here.
        # CONFIRMED 2026-09-09 (James, MGS6 EV): selecting Heat in HA at a 20C
        # target drove remoteClimateStatus 0 -> 4 in a decrypted capture, with
        # the climate entity, the Climate Mode sensor and HVAC Status all
        # agreeing, and the car genuinely heating. Mode 4 is real and the car
        # accepts it -- the "no app control" note below was about the app
        # offering no way to reach it, not about the mode being doubtful.
        #
        # RESOLVED 2026-09-12 (James, MGS6 EV): sent mode 4 directly via
        # mg_saic.start_climate at the COLDEST supported temperature (idx=1 /
        # 16°C), car locked and off beforehand. remoteClimateStatus went
        # 0 -> 4, fans ran full power with hot air at the vents, and interior
        # temperature climbed 20°C -> 26°C in under 4 minutes -- despite the
        # coldest possible target being requested. That rules out
        # temperature-following: mode 4 is a fixed max-heat mode, the mirror
        # of mode 3's max-cool, the same shape found on the MG Marvel R
        # (EP21, byte 4, #374). This settles the "STILL OPEN" question below
        # (kept for history).
        #
        # STILL OPEN (RESOLVED, see above): whether mode 4 FOLLOWS the
        # requested temperature or is a fixed max-heat (the mirror of mode
        # 3's max-cool). The iSmart app showed HIGH at both 24C and 20C,
        # which looked like fixed max-heat -- but the same display also
        # stayed on HIGH after a Cool command, when the car certainly was
        # not heating, so the app's slider does not track actual state and
        # cannot settle this. Needs a physical check at the vents: gently
        # warm at 20C means temperature-following, blasting means fixed. If
        # fixed, mode 4 belongs in the HIGH preset and climate_mode_heat
        # should point at 2 (as on AH4EM, #336).
        #
        # Mode 2 is therefore the genuinely temperature-following mode for
        # BOTH directions -- same shape as the AH4EM / MG4 EV URBAN
        # (#243/#336) -- and mode 4 becomes a dedicated HIGH-only mode via
        # climate_mode_max_heat, mirroring climate_mode_max_cool.
        # cool_uses_start_ac enables the same requested-mode disambiguation
        # those profiles rely on for reading back remoteClimateStatus=2
        # correctly (see climate_mode_from_status).
        #
        # NOTE: cool_uses_start_ac also changes what the plain "turn on"
        # action (climate.turn_on / the AC switch, as opposed to explicitly
        # selecting Cool/Heat/a preset) sends -- it now takes the simpler
        # start_ac() path rather than the mode-select command, the same as
        # every other car with this flag set. Not exercised by the 2026-09-12
        # test above (that used an explicit mode + temperature), so worth
        # a specific check before relying on it.
        "climate_mode_heat": 2,        # same mode as cool; direction set by temp alone
        # CONFIRMED 2026-09-12 (James, MGS6 EV): sent mode 3 directly via
        # mg_saic.start_climate at both ends of the temperature range (idx=1
        # /16°C and idx=19/30°C), car locked and off beforehand, resetting
        # to 0 between the two. remoteClimateStatus went 0 -> 3 both times;
        # interior temperature held flat (21°C then 20°C) and never rose
        # despite 30°C being requested at both an 18°C and a 21°C exterior
        # -- cold air at the vents both times, matching the reading. That
        # rules out temperature-following: mode 3 is a fixed max-cool mode,
        # setpoint ignored, confirming the value already assumed here.
        "climate_mode_max_cool": 3,    # CONFIRMED 2026-09-12, see above
        "climate_mode_max_heat": 4,    # CONFIRMED 2026-09-12 fixed/setpoint-ignoring, see above
        # CONFIRMED 2026-09-24 (James, MGS6 EV, decrypted iSmart capture): the
        # app's HIGH button is NOT mode 4. It sends mode 2 (temperature-
        # following) at the maximum temperature (paramId 20 = 19, 30°C) with
        # the AC flag OFF (paramId 22 = 0), and the car reports
        # remoteClimateStatus 2 throughout (20:26 -> 20:40), not 4. The app
        # still displayed "HIGH" and "AC on" -- its labels don't reflect the
        # bytes sent. The 2026-09-12 conclusion that mode 4 "belongs in the
        # HIGH preset" was an inference, not a capture; HIGH now sends exactly
        # what the app does. Mode 4 stays a real, confirmed fixed max-heat mode
        # (still accepted: HA's mode-4 HIGH worked at 20:46 the same evening)
        # -- it's just not what MG's HIGH is. Whether it heats harder than
        # mode 2 at 30°C has never been compared like for like.
        "climate_preset_high": {"mode": 2, "ac_on": False},
        # CONFIRMED 2026-09-25 08:24 (same car, decrypted iSmart capture): the
        # app's LOW is the same shape -- mode 2 at the MINIMUM temperature
        # (paramId 20 = 1, 16°C), AC flag OFF -- not the fixed max-cool mode
        # 3 HA was sending. The car reported remoteClimateStatus 2 for the
        # whole session (08:24:43 -> 08:38:32) and the cabin fell 22 -> 18°C
        # (14°C outside, so this doesn't show whether the AC flag controls the
        # compressor). The app again displayed "LOW" and "AC on".
        "climate_preset_low": {"mode": 2, "ac_on": False},
        # CONFIRMED 2026-10-03 09:44 (same car, decrypted iSmart capture): at
        # an ORDINARY temperature the app sends the same shape again -- 22°C
        # was mode 2, paramId 20 = 8, AC flag OFF (paramId 22 = 0). So the
        # app never sets the flag on this car: HIGH, LOW and 22°C all send 0.
        # HA's Cool / Heat / Heat-Cool were sending it ON, the one byte that
        # differed from the app.
        #
        # What the flag does here is not known. It is not "compressor on":
        # the app cools with it off, and on the MG HS PHEV (AS33P, #262) the
        # app sets it only for AC Airflow, its ventilation-only mode. With
        # the flag on (HA, 17°C target) and off (app, 22°C) on the same
        # morning the car drew the same ~1.5 A and warmed gently both times
        # -- against ~18 A for HIGH -- so no difference has been seen. HA
        # now sends what the app sends.
        # CONFIRMED 2026-11-25 23:12 (same car, decrypted iSmart capture):
        # FRONT DEFROST is the same -- mode 5, paramId 20 = 8 (22°C, with the
        # app's own slider at High), AC flag OFF, and remoteClimateStatus 5.
        # HA's Front Defrost switch and Defrost preset sent the flag on; from
        # 2.0.0-beta11 they follow this flag too.
        "climate_ac_flag": False,
        "cool_uses_start_ac": True,    # mode 2 is ambiguous -- see notes above
        # The confirmed cool mode (2) is now handled via requested_hvac_mode
        # disambiguation instead (climate_mode_from_status), since it's
        # shared with heat -- this set only needs the confirmed,
        # unambiguous max-cool mode (3).
        "climate_status_cool": {3},
        "climate_status_fan_only": {1},
        "climate_status_heat": {2, 4},  # gates whether Heat is offered at all;
        # the actual mode-2 resolution goes through requested_hvac_mode, not
        # this set -- see climate_mode_from_status. 4 is the fixed max-heat
        # mode: nothing in HA sends it any more, but the car can still be in
        # it (Heat used it until 2026-09-12, HIGH until 2026-09-24, and other
        # clients may), and without it here status 4 showed as OFF while the
        # car was heating flat out (2026-09-24, 07:08 -> 07:24).
        "climate_status_defrost": {5},
    },
    "MZS3E": {  # MGS5 EV (sister to the MGS6 / MIS3E) — see #277
        # Confirmed by owner @jeffreyguilmot (#277, series 'MZS3E S'): the MGS5
        # cools at remoteClimateStatus=2 (iSmart app shows AC on, cabin cools
        # rapidly) — but with no dedicated profile it fell through to
        # DEFAULT_VEHICLE_PROFILE, which maps 2 -> fan_only, so the climate
        # entity misreported "fan_only" while the car was actually cooling.
        # The MGS5 shares the MGS6's mode_select climate scheme, so the climate
        # config mirrors MIS3E. Battery capacity is CONFIRMED by the owner
        # (@jeffreyguilmot, #277/#278): MGS5 EV 64 kWh RWD, battery type
        # EU169A64S. temp_index_map is still inherited from the MGS6 as
        # best-effort and NOT independently confirmed for the MGS5.
        "min_temp": 16,
        "max_temp": 30,
        "temp_offset": 2,
        # 64 kWh gross pack (EU169A64S), 62.1 kWh usable — a 1.9 kWh (3.0%)
        # protection buffer, confirmed by MG's spec and multiple EV databases.
        # The table's convention is usable capacity (it feeds the Last Trip /
        # efficiency energy maths as well as the capacity sensor), so we use
        # 62.1 here. Reported by SteveMSJ (#301): the earlier 64.0 was the gross
        # pack figure. The MGS5 EV ships only as this Long Range / Trophy LR
        # pack in these markets, so a single override is safe.
        "battery_capacity_kwh": 62.1,
        "temp_idx_inverted": False,
        "temp_index_map": {
            16: 1, 17: 3, 18: 4, 19: 5, 20: 6, 21: 7, 22: 8, 23: 9, 24: 10,
            25: 11, 26: 12, 27: 13, 28: 14, 29: 16, 30: 19,
        },
        "supports_target_soc": True,
        "reliable_fuel_range_elec": True,
        # --- mode_select climate scheme (mirrors the MGS6) ---
        "climate_control_scheme": "mode_select",
        "climate_mode_cool": 2,
        "climate_mode_defrost": 5,
        "climate_mode_fan_only": 1,
        "climate_mode_heat": 4,
        "climate_mode_max_cool": 3,
        "climate_status_cool": {2, 3},   # CONFIRMED 2=cool on the MGS5 (#277)
        "climate_status_fan_only": {1},
        "climate_status_heat": {4},
        "climate_status_defrost": {5},
    },
    "EC32": {  # MG Cyberster (2-door BEV roadster/convertible)
        # The Cyberster has no rear doors or rear windows — see the
        # has_rear_doors/has_rear_windows override at the bottom of this
        # profile. Originally this was inferred automatically from the
        # DOOR/WINDOW bitmask in vehicleModelConfiguration, but that field
        # proved unreliable across other models (issue #203) so it's now an
        # explicit profile flag instead.
        #
        # fuelRangeElec: the log shows -128 (sentinel value) when parked, same
        # pattern as the HS PHEV, so Electric Range prefers imcuVehElecRng from
        # the charging data. But it's not always -128: #398's car sent real,
        # live values (3180 -> 3070 across a drive) while its charging data
        # was failing, so the sensor falls back to a real fuelRangeElec when
        # there's no charging data (see SAICMGElectricRangeSensor).
        #
        # Battery: API reports totalBatteryCapacity=725 → 72.5 kWh with ×0.1
        # factor.  MG spec quotes 77 kWh gross / ~72.5 kWh usable — plausible,
        # so no override needed.
        "min_temp": 16,
        "max_temp": 28,
        "temp_offset": 2,
        "battery_capacity_kwh": None,
        # remoteClimateStatus: 2 = HEAT, CONFIRMED by @SecurityJon (#509, 23
        # Nov 2026): start_climate with the compressor off (ac_on=False), fan
        # byte 2 and 24 C heated the cabin (17 -> 19 C in five minutes), the
        # car reported 2 throughout, and showed fan Auto and 24 C. The same
        # recipe and status as the MG4 (#173). 2 had been read as fan only,
        # the unconfirmed default, so HA showed Fan Only while it heated.
        # 4 = fan only is assumed by elimination, as on the MG4.
        "climate_status_cool": {3},
        "climate_status_heat": {2},
        "climate_status_fan_only": {4},
        # Heat runs at the Climate Target Temperature rather than the top of
        # the range: the car took 24 C and showed it (#509).
        "heat_uses_target_temp": True,
        "fan_speed_low": 1,
        "fan_speed_medium": 3,
        "fan_speed_high": 5,
        "temp_idx_inverted": False,
        "supports_target_soc": True,
        "reliable_fuel_range_elec": False,
        "supports_charging_current_limit": True,
        # The Cyberster is a 2-door convertible with no rear doors or rear
        # glass windows. Previously this was inferred from the API's own
        # DOOR/WINDOW vehicleModelConfiguration bitmask, but that data proved
        # unreliable: MG4 and MGS5 (genuine 4-door/4-window cars) report
        # WINDOW='0000' identically to the Cyberster, which incorrectly
        # suppressed their rear window entities (issue #203). This is now an
        # explicit per-model override instead of trusting the API field.
        "has_rear_doors": False,
        "has_rear_windows": False,
    },
    "IS31P": {  # MG S9 PHEV (2025)
        # Series string from API: 'IS31P L'
        # Confirmed by eladrichi (issue #204), modelYear='2025', PHEV.
        #
        # IMPORTANT — this model uses the "mode_select" climate scheme, NOT a
        # fan speed slider. Extensive testing by eladrichi (issue #204) plus
        # independent analysis established that the API's "fan_speed" byte is
        # actually a climate MODE selector: the car echoes it back verbatim as
        # remoteClimateStatus, and each value selects a fixed operating mode,
        # NOT a linear fan intensity. The car manages its own fan speed.
        #
        # Confirmed value → behaviour map (value sent == remoteClimateStatus):
        #   1 → fan only, AC compressor off
        #   2 → AC cooling, AUTO fan, follows the HA target temperature, main
        #       vents. This is the sensible default "cool" mode.
        #   3 → AC cooling, fixed strong fan (~6/11), main vents, temp forced
        #       low. Exposed as the "Max Cool" preset (fast cool-down / boost).
        #   4 → heat: max temp, ~3/11 fan, leg vents. Exposed as HVAC "heat".
        #   5 → defrost: upper/windscreen vents. Exposed as "Defrost" preset.
        #
        # HA presents this as:
        #   hvac_modes:   off / fan_only / cool / heat
        #   preset_modes: Max Cool / Defrost
        #   (no fan-speed slider — it would misrepresent a mode selector)
        #
        # Temperature index confirmed correct (temp_idx_inverted=False):
        #   16°C → index 2, 22°C → index 8 (matches temp_offset=2 formula).
        "min_temp": 16,
        "max_temp": 28,
        "temp_offset": 2,
        "battery_capacity_kwh": None,
        "temp_idx_inverted": False,
        "supports_target_soc": True,
        "reliable_fuel_range_elec": True,
        "supports_charging_current_limit": True,
        # MG S9 PHEV petrol tank: 65 L (official MG UK spec). (#301)
        "fuel_tank_litres": 65.0,
        # --- mode_select climate scheme ---
        "climate_control_scheme": "mode_select",
        "climate_mode_fan_only": 1,
        "climate_mode_cool": 2,
        "climate_mode_heat": 4,
        "climate_mode_max_cool": 3,
        "climate_mode_defrost": 5,
        # Reverse maps: remoteClimateStatus value → HA state.
        #   cool covers both the auto-cool (2) and Max-Cool boost (3) values,
        #   so a running boost still shows as "cool" in HA.
        "climate_status_cool": {2, 3},
        "climate_status_fan_only": {1},
        "climate_status_heat": {4},
        "climate_status_defrost": {5},
    },
    "AS33P": {  # MG HS PHEV (2025/2026 Super Hybrid)
        # Series string from API: 'AS33P S'
        # handBrake follows the parking brake on this car (1 parked, 0 while
        # driving, in @HarryFlatter's logs). It does not everywhere: an MGS6
        # reports 0 parked, driving and charging alike, so the Handbrake
        # sensor only exists where a profile says the field is live (#408).
        "handbrake_reported": True,
        # Battery capacity: API reports totalBatteryCapacity=725 (→ 72.5 kWh with
        # ×0.1 factor), which is inflated by ~3×. The HS PHEV pack is 24.7 kWh
        # nominal / 23.2 kWh usable; we display the usable figure (the table's
        # convention, and it feeds the SOC×capacity fallback). The ~1/3 energy
        # correction below is derived from the nominal 24.7 (24.7/72.5 ≈ 0.3407).
        # lastChargeEndingPower similarly reports 724 (÷10 = 72.4 kWh) — the profile
        # battery_capacity_kwh override covers totalBatteryCapacity; lastChargeEndingPower
        # AND powerUsageSinceLastCharge are corrected via charging_capacity_correction.
        # AC temperature: the app slider runs 16–30 °C (plus LO/HI beyond).
        # Decrypted iSmart traffic (issue #262, Harry's car) confirms a linear
        # wire index of temp − 14: 16 °C → paramId 20 = 2, 23 °C → 9, 29 °C → 15
        # (so 30 °C → 16). That's exactly temp_offset(2) + (temp − min_temp),
        # so the existing formula is correct — the only fix is raising the cap
        # from 28 to 30 so the top of the app's range is reachable.
        "min_temp": 16,
        "max_temp": 30,
        "temp_offset": 2,
        # This car exposes no remote fan control (the app's AC page has no fan
        # slider) and sends a constant AUTO fan of 2 with every temperature
        # command. So we pin the fan to 2 and hide the HA fan slider rather than
        # sending Low/Med/High, which the car ignores. (fan_speed_* below are
        # unused while climate_fan_auto is set, kept only for reference.)
        "climate_fan_auto": 2,
        # "AC Airflow" is a separate cabin-ventilation mode (fresh-air blower,
        # no cooling). The app requires AC Auto to be turned off first, then
        # sends rvcReqType=6 {paramId 19:1, 20:0, 22:1, 255:0} (decoded #262).
        # We expose it as HA's Fan Only HVAC mode for this car.
        "climate_fan_only_airflow": True,
        "battery_capacity_kwh": 23.2,
        # ⚠ MG HS PHEV petrol tank is MARKET-SPLIT (#301): UK/EU official spec is
        # 37 L (MG UK dealer product guide), but the Australian "Super Hybrid" is
        # 55 L (confirmed by multiple AU reviews/long-term tests). Same AS33P
        # series either way, so we can't tell them apart from the API. Defaulting
        # to the UK/EU 37 L (matches this integration's known UK reporters); AU
        # owners should report it and we can revisit. Note some UK owners have
        # also disputed 37 L, so this is a prime report-and-correct candidate.
        "fuel_tank_litres": 37.0,
        # CONFIRMED 2026-09-16 (Harry, #262): confirmed live -- turning the
        # AC on via HA sent fan_speed=2 (climate_fan_auto, as expected) and
        # remoteClimateStatus echoed back 2, but Home Assistant showed "Fan
        # Only" instead of "Cool" almost immediately. Root cause: this
        # profile's climate_status_cool/climate_status_fan_only were left at
        # values written for cars with genuine per-speed fan control, where
        # status 2 means "fan running at a specific speed" and 3 means
        # "cool". On THIS car climate_fan_auto forces EVERY active command
        # (Cool, AC On) to send and echo back the SAME fixed value (2) --
        # so climate_status_fan_only={2} caught it before
        # climate_status_cool={3} (a value this car never actually sends)
        # ever had a chance to. Corrected to match what the car actually
        # echoes: climate_status_cool now includes the real, confirmed
        # value. climate_status_fan_only is left empty rather than guessed --
        # "AC Airflow" (see climate_fan_only_airflow above) uses a genuinely
        # separate command and an unconfirmed status value of its own, not
        # sharing this car's single fixed climate_fan_auto value at all.
        "climate_status_cool": {2},
        "climate_status_fan_only": set(),
        "fan_speed_low": 1,
        "fan_speed_medium": 3,
        "fan_speed_high": 5,
        "temp_idx_inverted": False,
        # iSmart app does not expose Target SOC control for the HS PHEV —
        # bmsOnBdChrgTrgtSOCDspCmd is always 0 (unmapped) so the slider would
        # permanently show Unknown.  Confirmed by Harry (issue #198, 2026 HS PHEV).
        # Suppress both the slider and the status sensor for this model.
        "supports_target_soc": False,
        # iSmart app does not expose Charging Current Limit for the HS PHEV —
        # attempting to set it returns a "Target SOC could not be found" error.
        # Suppress both the status sensor and the select control for this model.
        "supports_charging_current_limit": False,
        # The API returns fuelRangeElec=-128 (sentinel) for this model when the car
        # is parked — the live electric range field is not populated.  Fall back to
        # bmsEstdElecRng (estimated range after full charge) from chrgMgmtData.
        "reliable_fuel_range_elec": False,
        # Correction factor for energy-based fields that the API reports inflated
        # by approximately ×3 (totalBatteryCapacity, lastChargeEndingPower).
        # 24.7 kWh / 72.5 kWh (API) ≈ 0.3407; applying ×0.1 factor then ×(1/3)
        # is equivalent to using the raw value ÷ 30 rather than ÷ 10.
        # This is stored as a divisor multiplier applied on top of the standard
        # DATA_DECIMAL_CORRECTION — see SAICMGChargingSensor for usage.
        "charging_capacity_correction": 1 / 3,
    },
    "S12L": {  # IM6 (IM Motors, "IM presented by MG Motor") — BEV SUV. See Discussion #53.
        # Reported by mstobie (#53): IM6 Platinum (BEV), Australia, series 'S12L'.
        # The Total Battery Capacity sensor showed 72.5 kWh, but the Platinum has a
        # 100 kWh pack. Root cause: the API returns totalBatteryCapacity=725, which
        # the ×0.1 factor turns into 72.5 kWh. That 725 is a known-bogus SAIC
        # placeholder — the SAME 725 shows up on the Cyberster (EC32) and the HS PHEV
        # (AS33P), and another owner reported the identical 72.5 on an MG4 — so it
        # cannot be trusted as a real capacity here. Override it with the known pack
        # size instead (matching the existing EC32/AS33P handling of the same value).
        #
        # IM6 battery options (MG Australia spec sheet): 75 kWh LFP (Premium, 400V
        # IGBT platform) and 100 kWh NCM (Platinum & Performance, 800V SiC platform).
        # mstobie's car is the Platinum → 100 kWh. Independent cross-check from the
        # SAME log: bmsPackVol=3088 × CHARGING_VOLTAGE_FACTOR (0.25) ≈ 772 V — an
        # 800V-class pack, consistent with the 100 kWh NCM Platinum/Performance and
        # NOT the 400V Premium.
        #
        # ⚠ TRIM CAVEAT: it is not yet confirmed whether the 75 kWh Premium reports
        # the same 'S12L' series or a different one — no Premium log has been seen. If
        # a Premium turns out to also match 'S12L', this 100 kWh value would be wrong
        # for it, and this entry must then be split by a better discriminator (e.g.
        # the ~400V vs ~772V pack voltage noted above, or a distinct series/config
        # code once a Premium log is available). Until then it is scoped to the
        # confirmed Platinum/Performance figure. Note the Premium is already shown the
        # wrong 72.5 kWh today, so this override does not make any Premium worse — it
        # only corrects the 100 kWh cars. Total Battery Capacity is a display-only
        # sensor and drives no control logic, so the blast radius is a single number.
        #
        # 100.0 is the nominal/pack figure — matches the owner's expectation, the
        # marketed spec, and the "Total Battery Capacity" sensor name (same convention
        # as the MGS5's 64.0 pack figure).
        #
        # Everything below mirrors DEFAULT_VEHICLE_PROFILE, which is what the IM6 used
        # while unprofiled — so the ONLY behavioural change for this car is the battery
        # capacity. IM6 climate has not been tested; leave it at the safe defaults
        # (fan_speed scheme, fan bytes limited to 1/2/3) until an owner reports back.
        "min_temp": 16,
        "max_temp": 28,
        "temp_offset": 2,
        # 96.5 kWh USABLE (100 kWh nominal NMC). Profiles store usable
        # capacity, not marketed pack size — see AS33P (23.2 usable / 24.7
        # nominal).
        #
        # The 75 kWh LFP Premium noted in the Australian spec sheet above is
        # not offered in the UK/EU: the IM6 ships there on the 100 kWh NMC
        # pack only, in Long Range and Performance. So for these markets
        # S12L is unambiguous and the trim caveat below does not apply. It is
        # kept because a 75 kWh Premium may exist in other markets; if one
        # ever reports 'S12L' it needs 73.5 usable and its own split.
        "battery_capacity_kwh": 96.5,
        "fuel_tank_litres": None,  # BEV — no fuel (mirrors DEFAULT)
        "climate_status_cool": {3},
        "climate_status_fan_only": {2},
        "fan_speed_low": 1,
        "fan_speed_medium": 2,
        "fan_speed_high": 3,
        "temp_idx_inverted": False,
        "supports_target_soc": True,
        "supports_charging_current_limit": True,
        "reliable_fuel_range_elec": True,
        "charging_capacity_correction": None,
        "model_year_override": None,
        "has_rear_doors": True,
        "has_rear_windows": True,
        "climate_control_scheme": "fan_speed",
    },
    "EP21": {  # MG Marvel R Electric (2021) — BEV, heat pump. See #374.
        # Tyre pressures (#504, stfvrg): shortly after the car is switched off
        # all four read exactly 55 (2.20 bar); switched on again, even
        # without driving, they go back to the last real values, matching the
        # cluster's TPMS page. So 55 on all four tyres is filler, not a reading.
        "tyre_pressure_no_reading_raw": 55,
        # Reported by stfvrg (#374): Italy (EU), MY2021, Comfort/Luxury trim,
        # RWD, 132 kW. EU Marvel R shipped only three trims -- Comfort/Luxury
        # (132 kW RWD) and Performance (212 kW tri-motor AWD) -- all quoted at
        # one shared ~70 kWh gross pack, so unlike the MG4 this series code is
        # not yet known to cover more than one battery size on EU cars. The
        # API doesn't report drivetrain, so an AWD reporter would look
        # identical to this RWD car on capacity grounds alone; no capacity is
        # set here (see the note below), so that risk has no blast radius yet.
        # Non-EU Marvel R / Roewe variants are unconfirmed and may differ.
        #
        # Like the AH4EM (MG4 EV URBAN, #243/#336) this car uses mode_select:
        # the API's "fan_speed" byte is a MODE selector, echoed back verbatim
        # as remoteClimateStatus. Verified on the car, AC and climate off,
        # effect checked by hand at the vents and by compressor noise (screen
        # is dark with the car off, so nothing could be read from it):
        #   1 -> fan only     (ventilation, compressor off -- app "AC Airflow")
        #   2 -> auto/normal  (follows the requested temperature, either
        #                      direction -- confirmed both ways: 26°C gave hot
        #                      air + compressor, 18°C gave cold air + compressor)
        #   3 -> max cool     (app "LOW" -- setpoint apparently ignored, always
        #                      cold; not independently varied by temperature)
        #   4 -> max heat     (app "HIGH" -- even requested at 18°C the result
        #                      was still hot air, i.e. setpoint ignored)
        #   5 -> front defrost (app "Front windscreen"; confirmed separately
        #                      via the integration itself, 1.2.8: switch ON
        #                      gives remoteClimateStatus=5, cold air --
        #                      dehumidify-style rather than heated -- OFF
        #                      returns to 0)
        #   0 -> off
        #
        # Mode 2 is a single general-purpose mode that follows temperature in
        # either direction, exactly the AH4EM/MG4 (EH32) shape -- so Cool and
        # Heat both map to mode 2 here too, differing only in the temperature
        # sent, and cool_uses_start_ac=True enables the same "trust what was
        # last requested" disambiguation those profiles rely on for reading
        # remoteClimateStatus=2 back correctly (climate_mode_from_status).
        # AC On (HEAT_COOL) reuses climate_mode_cool, the same as every other
        # mode_select car -- offered automatically, no extra mapping needed.
        #
        # NOTE on mode 4: unlike AH4EM, this car has a genuinely distinct,
        # unambiguous max-heat mode (byte 4, setpoint ignored) -- the same
        # shape as climate_mode_max_cool (byte 3). climate_mode_max_heat
        # (added alongside this profile) lets the HIGH preset use it directly
        # instead of falling back to the ordinary/ambiguous climate_mode_heat
        # pinned to max_temp, so HIGH here matches the app's own HIGH button
        # exactly rather than approximating it.
        #
        # Return code 8 ("vehicle not locked" vs the real command limit) is
        # not a profile concern -- fixed globally in api.py (#374 item 2),
        # confirmed working on this car on 1.2.9-beta10.
        #
        # Battery capacity: CONFIRMED 2026-09-14 (stfvrg, #374) at 69.9 kWh.
        # totalBatteryCapacity=725 is still the known-bogus SAIC placeholder
        # (correctly rejected regardless). The earlier "leave unset" call was
        # itself withdrawn -- the ~1.5-1.8x energy/SoC disagreement that
        # originally held this back turned out to be a slip in the reporter's
        # own testing, not a real problem with the car or this figure.
        "min_temp": 16,
        "max_temp": 28,
        "temp_offset": 2,
        "battery_capacity_kwh": 69.9,
        "fuel_tank_litres": None,  # BEV — no fuel (mirrors DEFAULT)
        "temp_idx_inverted": False,
        "supports_target_soc": True,
        # Not supported (#533, Luckyboy1975, Nov 2026): the iSmart app has no
        # charge current setting, bmsAltngChrgCrntDspCmd reads 0 ("ignore")
        # on every poll, and a set limit (8A) is accepted by the cloud but
        # never applied, with the car still reporting 0 and charging at 16 A,
        # with or without scheduled charging. Target SOC, through the same
        # request, works. Hides the select and the status sensor, as for the
        # HS PHEV.
        "supports_charging_current_limit": False,
        "reliable_fuel_range_elec": True,
        "charging_capacity_correction": None,
        "model_year_override": None,
        "has_rear_doors": True,
        "has_rear_windows": True,
        # --- mode_select climate scheme ---
        "climate_control_scheme": "mode_select",
        "climate_mode_fan_only": 1,
        "climate_mode_cool": 2,        # auto/normal -- follows requested temp
        "climate_mode_heat": 2,        # same mode; direction set by temp alone
        "climate_mode_max_cool": 3,    # confirmed cool-only, ignores temp
        "climate_mode_max_heat": 4,    # confirmed heat-only, ignores temp (app "HIGH")
        "climate_mode_defrost": 5,
        "cool_uses_start_ac": True,    # mode 2 is ambiguous -- see notes above
        "climate_status_fan_only": {1},
        "climate_status_cool": {3},    # only the UNAMBIGUOUS cool-only mode
        "climate_status_heat": {2},    # gates whether Heat is offered at all;
        # the actual mode-2 resolution goes through requested_hvac_mode, not
        # this set -- see climate_mode_from_status.
        "climate_status_defrost": {5},
        # Unused under mode_select (no FAN_MODE feature is exposed — see
        # climate.py), but kept for consistency with MIS3E/MZS3E/P12L and as
        # a safe fallback should the scheme ever need revisiting.
        "fan_speed_low": 1,
        "fan_speed_medium": 2,
        "fan_speed_high": 3,
    },
}

# Fallback profile used when the vehicle's series does not match any entry
# in VEHICLE_PROFILES above (e.g. MG5, ZS EV, or any model not yet profiled).
# Values match the original integration behaviour so existing users are unaffected.
DEFAULT_VEHICLE_PROFILE = {
    "min_temp": 16,
    "max_temp": 28,
    "temp_offset": 2,
    "battery_capacity_kwh": None,
    # Usable fuel-tank size in litres, for the ICE/PHEV per-trip fuel stats
    # (#301). None -> the trip sensor reports fuel % used but not litres or
    # L/100km. Populate per combustion model as tank sizes are confirmed
    # (same approach as battery_capacity_kwh).
    "fuel_tank_litres": None,
    "climate_status_cool": {3},
    "climate_status_fan_only": {2},
    # Fan byte values 4 and 5 are unsafe on the SAIC climate protocol — on
    # MG-family cars they trigger heating/front-defrost rather than a faster
    # fan. Selecting "High" previously sent 5, which put unprofiled MG4-family
    # cars (e.g. the MG4 EV URBAN, series AH4EM) into front defrost and made
    # them report remoteClimateStatus=5 — read by the integration as defrost,
    # not cooling. Keep the slider within the safe 1/2/3 range. See #243.
    "fan_speed_low": 1,
    "fan_speed_medium": 2,
    "fan_speed_high": 3,
    "temp_idx_inverted": False,
    # Default: assume Target SOC is supported (safe for BEV/PHEV unless known otherwise).
    "supports_target_soc": True,
    # Default: assume Charging Current Limit is supported (correct for most BEV/PHEV).
    "supports_charging_current_limit": True,
    # Default: assume the fuelRangeElec field is reliable (correct for most BEVs).
    "reliable_fuel_range_elec": True,
    # Default: no capacity correction needed (API value is correct for most models).
    "charging_capacity_correction": None,
    # Default: no model year override (API value is correct for most models).
    "model_year_override": None,
    # Default: assume the car has rear doors and rear windows (true for the
    # vast majority of models — 4-door cars). Only override to False for
    # models confirmed to genuinely lack them, e.g. EC32 (Cyberster).
    # See issue #203 for why this is a profile flag rather than read from
    # the API's own DOOR/WINDOW vehicleModelConfiguration bitmask.
    "has_rear_doors": True,
    "has_rear_windows": True,
    # Default climate control scheme: "fan_speed" — HA shows a Low/Med/High
    # fan slider. Only override to "mode_select" for models where the API's
    # fan_speed byte is really a mode selector (see IS31P). The mode_select
    # value keys (climate_mode_*, climate_status_heat/defrost) are only read
    # when the scheme is "mode_select", so they don't need to appear here.
    "climate_control_scheme": "fan_speed",
}

# Base update intervals
# UPDATE_INTERVAL is the idle/parked background refresh — a safety net to keep
# data from going completely stale.  Now that the SAICMGAccountPoller triggers
# an immediate refresh on engine-start, shutdown, and charging events, this
# interval only matters when the car is genuinely sitting idle with nothing
# happening.  30 minutes is a good balance: fresh enough to be useful, infrequent
# enough not to drain the 12V battery or hit API rate limits.
# Users can still override this lower via the integration options if they prefer.
UPDATE_INTERVAL = timedelta(minutes=30)
UPDATE_INTERVAL_CHARGING = timedelta(minutes=5)
UPDATE_INTERVAL_DC_CHARGING = timedelta(minutes=5)
# V2L / V2X (from 1.5.0-beta12), for every car, whatever the Has V2L option.
# Charging status 11 (V2L adapter in, nothing flowing, on an MGS6) used to get
# the DC charging interval and 13 (discharging) the AC charging one, so a car
# was polled every 5 minutes with an adapter left in or while it powered
# something. Neither needs it: 30 minutes, like a parked car.
UPDATE_INTERVAL_V2L_ADAPTER = timedelta(minutes=30)
UPDATE_INTERVAL_V2X_DISCHARGING = timedelta(minutes=30)

UPDATE_INTERVAL_POWERED = timedelta(minutes=15)

# Additional Update Intervals
UPDATE_INTERVAL_AFTER_SHUTDOWN = timedelta(minutes=2)
UPDATE_INTERVAL_GRACE_PERIOD = timedelta(minutes=10)

# When an update cycle fails outright (e.g. a transient "return code 4" that
# exhausts its retries), the interval-selection step never runs, so the
# coordinator would otherwise keep whatever interval the last *successful* cycle
# chose — which can be a multi-hour idle interval. If that failed poll happened
# to be the first of a charging session, the car's charge would go completely
# unpolled until the next idle wake-up (#238, MG HS PHEV). To avoid that, a
# failed cycle retries after this shorter interval instead — but only for a
# bounded number of consecutive failures, so a car that is genuinely away or
# asleep for a long time is not polled every few minutes indefinitely.
UPDATE_INTERVAL_AFTER_FAILURE = timedelta(minutes=5)
MAX_FAST_RETRIES_AFTER_FAILURE = 3

# After action immediate and refresh intervals
AFTER_ACTION_UPDATE_INTERVAL_DELAY = timedelta(seconds=15)

# Default additional long-interval updates after actions
DEFAULT_ALARM_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_AC_LONG_INTERVAL = timedelta(minutes=15)
DEFAULT_FRONT_DEFROST_LONG_INTERVAL = timedelta(minutes=15)
DEFAULT_REAR_WINDOW_HEAT_LONG_INTERVAL = timedelta(minutes=15)
DEFAULT_LOCK_UNLOCK_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_CHARGING_PORT_LOCK_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_HEATED_SEATS_LONG_INTERVAL = timedelta(minutes=15)
DEFAULT_BATTERY_HEATING_LONG_INTERVAL = timedelta(minutes=15)
DEFAULT_CHARGING_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_SUNROOF_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_TAILGATE_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_TARGET_SOC_LONG_INTERVAL = timedelta(minutes=5)
DEFAULT_CHARGING_CURRENT_LONG_INTERVAL = timedelta(minutes=5)

# Configuration Options
CONF_HAS_SUNROOF = "has_sunroof"
CONF_HAS_HEATED_SEATS = "has_heated_seats"
CONF_HAS_REAR_HEATED_SEATS = "has_rear_heated_seats"
CONF_HAS_BATTERY_HEATING = "has_battery_heating"
CONF_HAS_STEERING_WHEEL_HEAT = "has_steering_wheel_heat"
# Holiday Mode extras (#460), kept in the options by the device's controls
# like holiday_mode itself: when it turns itself off (ISO date and time, or
# absent), and Fully Quiet (no live polls at all while it's on).
CONF_HOLIDAY_MODE_UNTIL = "holiday_mode_until"
CONF_HOLIDAY_FULLY_QUIET = "holiday_fully_quiet"
CONF_HAS_WINDOW_CONTROL = "has_window_control"
# Power tailgate: Open Boot opens it with mg-saic-client's control_tailgate
# (0.9.8+, from iSmart app traffic on an MG S6 EV, 7 Nov 2026) and a Close Boot
# button is added. Without it, Open Boot sends open_tailgate, which unlocks the
# tailgate (lock 2) and so releases its latch.
CONF_HAS_POWER_TAILGATE = "has_power_tailgate"
# V2L (vehicle-to-load): adds the V2L sensors (remaining time, range at the
# discharge limit, output voltage/current/power). From iSmart app traffic on an
# MG S6 EV, 8 Nov 2026. Polling during V2L doesn't depend on it (see
# UPDATE_INTERVAL_V2L_ADAPTER).
CONF_HAS_V2L = "has_v2l"

# Window control (rvcReqType=3) WINDOW_OPEN_CLOSE (paramId 13) values.
# Confirmed by decrypting iSmart app traffic on the MGS6 EV (MIS3E) and
# cross-checking the resulting window status in the response. Command values:
#   0 = close all four door windows
#   1 = ventilate (crack all four open a few cm — the app's "Ventilation")
#   2 = fully open all four door windows
# (Verified against a timestamped capture where the ventilate button was pressed
#  and the outgoing command carried paramId 13 = 1.)
#
# NOTE: the car's window *status* fields (driverWindow, passengerWindow,
# rearLeftWindow, rearRightWindow) are binary (0=closed, 1=open) and do NOT
# distinguish ventilated from fully open — both report as open (1). Confirmed
# across multiple captures: no third window-position value was ever observed.
#
# These commands act on all four door windows together; the car does not accept
# single-window control via this API. The sunroof (paramId 8) is always left
# untouched (0).
# Other models are unconfirmed; the same values are used on the assumption the
# command set is shared, and users can report back if their car differs.
# The command itself (and these 0/1/2 values) now lives in mg-saic-client
# 0.9.5+: control_door_windows with DoorWindowsAction.CLOSE/VENTILATE/OPEN.

# Vehicle window status field names (basicVehicleStatus), each 0=closed / 1=open.
WINDOW_STATUS_FIELDS = (
    "driverWindow",
    "passengerWindow",
    "rearLeftWindow",
    "rearRightWindow",
)

# remoteClimateStatus is a "climate mode" enum. Under the mode_select scheme the
# value SENT in paramId 19 is echoed back verbatim in this field, so the mode
# values and the status values are the same number. Values confirmed from
# decrypted MGS6 (MIS3E) captures:
#   0 = off
#   2 = cool / A/C running (remote session; car off)
#   5 = front defrost (confirmed: app sends rvcReqType=6 paramId 19=5 with
#       paramId 20=8, i.e. a bundled 22°C; status then reads 5, and the car
#       auto-cancels it after ~10 minutes)
#   6 = climate running under LOCAL (in-car) control — see below
#
# On value 6 — the control SOURCE, not a separate mode. CONFIRMED by test.
# Across all captures every remoteClimateStatus=2 observation had the car OFF
# (engineStatus=0, powerMode=0), i.e. a genuine remote session, while the =6
# observation had the car ON and being driven (engineStatus=1, powerMode=2,
# 12V at 13.9V with the DC-DC running, new journey ID, key seen, alarm
# disarmed). So 6 means "the climate is on, but the driver is operating it
# locally in the car", not a remote command.
#
# The decisive control test (2026-07-17): car powered ON (engineStatus=1,
# powerMode=2, 12V=13.9V) with the climate switched OFF reads
# remoteClimateStatus = 0 — NOT 6. This rules out the alternative reading that
# 6 is merely a "car is on / local-control mode" flag that would appear
# regardless of the HVAC. 6 therefore requires the climate to actually be
# running, under local control.
#   (An earlier comment here attributed 6 to "a sunroof session". That was
#   wrong: the capture in question contained no control commands at all, and
#   this vehicle has no sunroof (S35 Sunroof itemValue='0'). What it actually
#   recorded was the owner getting in and driving away with the climate on.)
#
# IMPORTANT — ventilation is NOT reliably represented here. An earlier
# assumption that remoteClimateStatus=2 covered ventilation was DISPROVEN by a
# live log: ventilating from cold (no A/C running) left remoteClimateStatus=0
# while the windows opened. The =2 seen in an earlier test was the A/C, which
# had been started before ventilating. Combined with the fact that the window
# status cannot distinguish "ventilated" from "fully open", there is no
# reliable status field for "is ventilating". The Ventilation binary sensor
# therefore uses OPTIMISTIC state tracked in the coordinator (see
# coordinator.ventilation_active), reflecting the last ventilate command sent
# from Home Assistant. Ventilation triggered from the iSmart app is not
# reflected — a known, documented gap.
# Front defrost always runs at a fixed 22°C. Both MG's iSmart app and the
# saic-ismart-client-ng library hardcode this: the app sends rvcReqType=6 with
# paramId 19=5 (defrost) AND paramId 20=8 (temperature index 8 = 22°C), and the
# library's start_front_defrost() does the same (fan_speed=5, temperature_idx=8).
# The integration therefore forces 22°C for front defrost on BOTH paths — the
# Front Defrost switch and the climate "Defrost" preset — rather than sending
# whatever target temperature the user happens to have on the slider. This keeps
# the two paths byte-identical to each other and to the app, and avoids sending
# the car a defrost/temperature pairing that has never been observed in the
# wild (it is unconfirmed whether the car honours defrost at other temps).
FRONT_DEFROST_TEMP_C = 22


# Holiday mode: a runtime override that slows idle polling right down to reduce
# wake-ups (and, on PHEVs, 12V parasitic drain) while the car is left for long
# periods — without the user having to edit and later restore their configured
# intervals. It is a switch (on/off), overrides the configured intervals at
# runtime only, and is deliberately NOT written back to the config options.
DEFAULT_HOLIDAY_UPDATE_INTERVAL_HOURS = 12
CONF_HOLIDAY_UPDATE_INTERVAL = "holiday_update_interval"

# Deep-sleep / reachability sensor.
# The API has no "asleep" field, so the state is inferred:
#   awake         — car powered on, or a recent successful live contact
#   likely_asleep — car idle beyond the staleness threshold (data may be stale)
#   unreachable   — a live command OR a status poll recently failed with return
#                   code 4 (the car itself confirming it can't be reached);
#                   cleared again when the car answers with a fresh statusTime
# The idle basis is the vehicle's OWN reported activity (last_vehicle_activity /
# powerMode), NOT the time since we last polled — so slowing polling (e.g.
# holiday mode) does not falsely flip the sensor to asleep.
#
# Battery voltage is DELIBERATELY NOT used to drive the state. Field evidence
# (issue #235) shows the vehicle mis-reports its own aux voltage — HA showed
# 11.7V while a calibrated external monitor read 12.13V at the same moment —
# so a fixed voltage threshold would act on an unreliable number. Instead the
# reported voltage is exposed as a sensor ATTRIBUTE (early-warning evidence,
# labelled as vehicle-reported and possibly inaccurate) alongside inactivity
# hours, last command result, and data age.
VEHICLE_REACHABILITY_AWAKE = "awake"
VEHICLE_REACHABILITY_LIKELY_ASLEEP = "likely_asleep"
VEHICLE_REACHABILITY_UNREACHABLE = "unreachable"

# Data Freshness sensor (#238): how current the data from the last poll was.
# A separate axis from reachability — the car can be "awake" while the poll
# still returned "cached" data. Values stay lowercase snake_case so
# automations/templates match on them; translations provide display labels.
DATA_FRESHNESS_LIVE = "live"
DATA_FRESHNESS_CACHED = "cached"
DATA_FRESHNESS_FAILED = "failed"
# Hours of vehicle inactivity after which data is treated as possibly stale.
# Configurable; default sits comfortably inside the observed ~1-day sleep onset.
DEFAULT_STALE_DATA_THRESHOLD_HOURS = 12
CONF_STALE_DATA_THRESHOLD = "stale_data_threshold_hours"
# User-supplied usable battery capacity (kWh). Overrides both our per-model
# profile value and the API-reported totalBatteryCapacity. Empty/0 = no override.
CONF_BATTERY_CAPACITY_OVERRIDE = "battery_capacity_override_kwh"
# Negative Charging Power / Current while the car reports a charging status
# (#442). Some cars discharging through a two-way DC charger report
# "Charging (DC)" (10) rather than "V2X Discharging" (13). The option adds the
# Negative Charging Values switch; the switch's state is kept in the options
# under CONF_NEGATIVE_CHARGING_VALUES.
# Charging statuses (bmsChrgSts) meaning a V2L/V2X adapter is in the port, not
# a charger: 11 V2L Adapter Connected, 13 V2X Discharging, 14 V2X Discharge
# Stopped. Confirmed on an MGS6 (Nov 2026) and an MG4 (#484, Nov 2026).
V2L_ADAPTER_CHARGING_STATUSES = frozenset({11, 13, 14})
# V2X discharge limits the client can send (TargetBatteryCode), as % -- the
# same table as the charge target. Not yet confirmed on a car (#484).
V2X_LIMIT_PCTS = (40, 50, 60, 70, 80, 90, 100)
CONF_NEGATIVE_CHARGING_SWITCH = "negative_charging_switch"
# Adds the Last Charge Energy (Measured) sensor, off by default: the energy of
# the charges since the car was last driven, measured rather than estimated
# from the battery %, for the Spritmonitor integration's charging log.
CONF_MEASURED_CHARGE_ENERGY = "measured_charge_energy_sensor"
CONF_NEGATIVE_CHARGING_VALUES = "negative_charging_values"
CONF_FUEL_TANK_OVERRIDE = "fuel_tank_override_litres"
# Battery Health (Estimated): an official battery health %, from a dealer or
# battery test, for the sensor to start from instead of 100%. Blank = none.
CONF_OFFICIAL_BATTERY_HEALTH = "official_battery_health_pct"
# Tyre Pressure Low (#497): the pressure below which a tyre counts as low.
# Text, so it can be typed in the owner's own unit: "34", "34 psi", "2.3 bar",
# "235 kPa". Blank = the default.
CONF_TYRE_LOW_THRESHOLD = "tyre_low_threshold"
# Real-time push notifications from SAIC (Firebase Cloud Messaging). On for
# new installs; an existing entry that has no value for it stays off until the
# owner switches it on, so nothing changes under people who upgrade.
CONF_PUSH_NOTIFICATIONS = "push_notifications"
# What follows "###" in the deviceId when logging in with push. The EU iSmart
# app's is "europecar"; each regional app has its own, so it can be changed to
# try one that isn't known yet.
CONF_PUSH_DEVICE_SUFFIX = "push_device_suffix"
# Blank = automatic: the library uses the region's own app suffix
# (europecar for EU, au for Australia, sacar for Brazil, israel for Israel,
# turkey for Turkey, AndroidThaiBom3 for Thailand).
DEFAULT_PUSH_DEVICE_SUFFIX = ""
# The default saved by 2.0.1-beta04. It's what automatic gives except where the
# region has its own app, and there it never worked, so a saved europecar
# counts as automatic.
LEGACY_PUSH_DEVICE_SUFFIX = "europecar"
# Home Assistant event fired for every push received for a car with push on.
EVENT_PUSH_RECEIVED = "mg_saic_push"

# remoteClimateStatus value meaning "the climate is running, under the
# driver's own local control" (see the evidence note further down this file).
# SAIC-wide, not per-profile.
CLIMATE_STATUS_LOCAL_CONTROL = 6

# rvsChargeStatus.chargingDuration is reported in SECONDS. Confirmed twice:
# @HarryFlatter's HS PHEV (raw 25085 = 6h58m, matching the car) and James's
# MGS6, where the raw value advanced exactly 308 per poll against a 5m08s
# poll interval. Converting to the minutes the sensor declares is /60 -- it
# was previously multiplied by 0.01, which under-reported every charge by a
# factor of 0.6 and drifted further the longer the charge ran (#262).
SECONDS_TO_MINUTES = 1.0 / 60.0


def parse_capacity_override(raw):
    """Parse a user battery-capacity override option into kWh, or None.

    Blank (""/None), non-numeric, or non-positive all mean 'no override' — fall
    through to our per-model value, then the API value.
    """
    try:
        value = float(raw) if raw not in (None, "") else 0.0
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


# Tyre Pressure Low (#497). 34 psi is James's own threshold, which caught a
# nail in his MGS6's rear tyre at 33 psi (normally 37-39) when neither the car
# nor iSmart warned.
TYRE_LOW_DEFAULT = "34 psi"
PSI_PER_BAR = 14.5038
_TYRE_UNIT_TO_BAR = {"bar": 1.0, "psi": 1.0 / PSI_PER_BAR, "kpa": 0.01}
# Accepted range, in bar (about 15-65 psi): wide enough for any car tyre,
# narrow enough to catch a typo or the wrong unit.
TYRE_LOW_MIN_BAR = 1.0
TYRE_LOW_MAX_BAR = 4.5


def parse_tyre_threshold(raw):
    """Parse the Tyre Pressure Low option into (bar, text), or None if invalid.

    Blank means the default (34 psi). A unit may be typed after the number
    (psi, bar or kPa). A bare number is read by its size, since the three
    ranges don't overlap for tyres: under 10 is bar, under 100 is psi, and
    anything bigger is kPa. ``text`` is the value as stored and shown back,
    e.g. "34 psi" or "2.3 bar".
    """
    text = str(raw).strip() if raw is not None else ""
    if not text:
        text = TYRE_LOW_DEFAULT
    lowered = text.lower().replace(" ", "")
    unit = None
    for name in ("psi", "bar", "kpa"):
        if lowered.endswith(name):
            unit = name
            lowered = lowered[: -len(name)]
            break
    try:
        value = float(lowered.replace(",", "."))
    except ValueError:
        return None
    if value <= 0:
        return None
    if unit is None:
        unit = "bar" if value < 10 else "psi" if value < 100 else "kpa"
    bar = value * _TYRE_UNIT_TO_BAR[unit]
    if not TYRE_LOW_MIN_BAR <= bar <= TYRE_LOW_MAX_BAR:
        return None
    shown = {"bar": "bar", "psi": "psi", "kpa": "kPa"}[unit]
    return round(bar, 3), f"{value:g} {shown}"


def parse_official_health(raw):
    """Parse the official battery health option into a %, or None.

    Blank, non-numeric or outside 1-100 all mean 'no official reading'.
    """
    try:
        value = float(raw) if raw not in (None, "") else 0.0
    except (TypeError, ValueError):
        return None
    return value if 0 < value <= 100 else None
# Remote-command return code that means "can't reach the car right now".
SAIC_RETURN_CODE_UNREACHABLE = 4

# --- A Better Route Planner (ABRP) integration -----------------------------
# Pushes this vehicle's telemetry (SoC, range, position, charging state, ...)
# to ABRP's live-data API so it can plan routes without an OBD dongle.
# Iternio uses two credentials, and the USER supplies BOTH:
#   * an API KEY that identifies the application sending data — the user
#     obtains their own from the Iternio developer portal (see ABRP_DOC_URL);
#   * a per-vehicle USER TOKEN that the user generates in the ABRP app
#     (Settings -> the car -> Live Data -> "Generic"/MQTT source).
# Both are pasted in the options flow and stored per VIN (each config entry is a
# single vehicle). ABRP is enabled for a vehicle only when BOTH are provided;
# leaving either blank keeps ABRP disabled for that vehicle. The integration
# ships no default/shared API key.
ABRP_BASE_URL = "https://api.iternio.com/1"
ABRP_ME_URL = f"{ABRP_BASE_URL}/oauth/me"
ABRP_SEND_URL = f"{ABRP_BASE_URL}/tlm/send"
# Where users obtain their token / API key / read about the API (shown in the UI).
ABRP_DOC_URL = "https://www.iternio.com/api"

CONF_ABRP_USER_TOKEN = "abrp_user_token"
CONF_ABRP_API_KEY = "abrp_api_key"

REMOTE_CLIMATE_STATUS_OFF = 0
REMOTE_CLIMATE_STATUS_ACTIVE = 2  # reports A/C / HVAC (NOT a ventilation flag)
REMOTE_CLIMATE_STATUS_DEFROST = 5  # front defrost (mode value echoed back)
REMOTE_CLIMATE_STATUS_LOCAL = 6  # climate RUNNING under local (in-car) control

# Heated seat control: sent per seat by mg-saic-client 0.9.5+
# (control_heated_seat). Left/right are PHYSICAL sides on both RHD and LHD
# cars (confirmed on a RHD MGS6: the app's front-left seat is paramId 17) --
# unlike doors/windows, no RHD swap is needed.
# Front seats: 0=off, 1=low, 2=medium, 3=high.
# Rear seats are on/off only; we send level 3 for "on" (mg-saic-client's
# REAR_HEATED_SEAT_ON_LEVEL) and 0 for off, and the car reports an active rear
# seat as 1. Confirmed on James's UK MGS6 EV, 7 Nov 2026: on (paramId 25,
# level 3) was accepted, the seat's light came on and it warmed, and the next
# status showed secondRowLeftSeatHeatLevel=1; off (0) was accepted too and the
# status went back to 0.
REAR_SEAT_ON_LEVEL = 3  # value the app sends for rear-seat "on"

# Heated steering wheel: sent by mg-saic-client 0.9.5+
# (control_heated_steering_wheel). Captured from decrypted MGS6 traffic:
# rvcReqType=8, paramId 24, value 1=on / 0=off.

# Generic response tresholds
GENERIC_RESPONSE_SOC_THRESHOLD = 1000
GENERIC_RESPONSE_STATUS_THRESHOLD = 0
GENERIC_RESPONSE_TEMPERATURE = -40
GENERIC_RESPONSE_EXTREME_TEMPERATURE = -128

# Sanity bounds for the API's statusTime field. A response whose timestamp
# falls outside these bounds relative to "now" is treated as untrustworthy
# and discarded (see SAICMGDataUpdateCoordinator._is_status_timestamp_valid).
STATUS_TIMESTAMP_FUTURE_TOLERANCE = timedelta(minutes=5)
STATUS_TIMESTAMP_MAX_AGE = timedelta(hours=24)

# How long the car may be treated as powered on without a status we've accepted
# confirming it (powerMode 2 or 3). After that the fast powered-on polling
# stops and the normal idle intervals apply, until a status shows it on again
# (#472: a Marvel R's statuses were all rejected after a 12 V battery swap reset
# its clock to 2019, so the power-on from a Vehicle Start message was never
# cleared and the parked car was woken every 15 minutes for about 3 hours).
# Two powered-on polls at the default 15-minute interval.
POWER_ON_UNCONFIRMED_LIMIT = timedelta(minutes=30)

# Retry configuration
RETRY_LIMIT = 5
RETRY_BACKOFF_FACTOR = 15

# How long to wait before checking whether a "failed" stop_ac command
# actually took effect anyway. SAIC's server can report an error (commonly
# "return code: 500") for a command that genuinely reached the vehicle --
# confirmed directly from a user's log (#262, Harry): the same error every
# time, yet remoteClimateStatus reliably transitioned to 0 a short while
# later. This delay gives the vehicle a realistic window to have actually
# processed the command before the verification check runs.
STOP_AC_VERIFY_DELAY_SECONDS = 10

# Maximum seconds to wait for the very first API fetch during HA startup.
# If the SAIC server is unreachable and we exceed this, we raise
# ConfigEntryNotReady so HA can finish booting and retry in the background
# rather than blocking startup for up to RETRY_LIMIT × RETRY_BACKOFF_FACTOR
# seconds (75 s) before failing.
#
# Set to 30 s (raised from 15 s). SAIC's API response times have increased over
# time, and the previous 15 s ceiling frequently cancelled requests that would
# have succeeded a few seconds later when SAIC was slow-but-alive (issue #216).
# Because the integration is declared iot_class=cloud_polling and raises
# ConfigEntryNotReady on timeout, waiting 30 s here only delays THIS entry
# becoming ready — it does NOT block Home Assistant's overall startup or any
# other integration. The only cost of the higher value is a slightly longer
# give-up time per retry when SAIC is fully down, which happens in the
# background and is never user-visible.
# HA retries automatically with exponential backoff once ConfigEntryNotReady
# is raised.
STARTUP_API_TIMEOUT = 30

# During initial setup only, cap the charging-info fetch to this many seconds.
# Charging is the SAIC endpoint most prone to being slow/degraded (issue #216),
# and it is NOT required for the integration to load — info + status are enough
# (option 1). If charging doesn't return within this inner cap at startup, we
# abandon just that fetch and let setup complete, leaving charging sensors to
# populate on the next scheduled refresh. This keeps one slow endpoint from
# eating the whole STARTUP_API_TIMEOUT budget.
STARTUP_CHARGING_TIMEOUT = 12
# How long the first refresh waits for the car's status before carrying on
# without it (#425). A car that's asleep doesn't answer, and SAIC keeps
# trying it for about 30 s per request (@SteveMSJ's log, 10 Oct: 09:13:00 to
# 09:13:30), so waiting for it used up the whole STARTUP_API_TIMEOUT and
# setup failed every time until the car woke. The vehicle list comes from
# SAIC's server, so setup can always finish without the car. Leaves room in
# the 30 s for the vehicle list and the charging request.
#
# 25 s since 1.4.0-beta12 (15 s in beta8-beta11). A car that's waking up can
# take over 20 s to answer (@HarryFlatter's HS PHEV, 14 Oct: 24 s), and at
# 15 s such a car lost its status at startup until the next poll, up to 30
# minutes later. Every startup wait is now taken from what's left of
# STARTUP_API_TIMEOUT (see STARTUP_SAFETY_MARGIN), so the first refresh never
# runs past it however the time is shared out.
STARTUP_STATUS_TIMEOUT = 25
# Kept back from STARTUP_API_TIMEOUT when sharing out the startup waits, so
# the first refresh always finishes inside it.
STARTUP_SAFETY_MARGIN = 2
# The charging request at startup is skipped when less than this is left.
STARTUP_CHARGING_MIN = 4

# On routine (non-startup) refreshes, cap the charging-info fetch too. The
# charging endpoint can fail for long stretches independently of everything
# else (SAIC-side, return code 4). Without a cap it runs the full retry ladder
# (RETRY_LIMIT x RETRY_BACKOFF_FACTOR) and then aborts the whole cycle, holding
# up / failing the entire refresh — including a user's manual refresh
# (reported by @HarryFlatter, #262). Charging is non-essential (status is the
# core payload), so we bound it and proceed without it on failure.
RUNTIME_CHARGING_TIMEOUT = 20

# Transient temperature-spike guard (#277). Some status refreshes — especially
# a wake-from-idle or the refresh right after a climate command — briefly report
# bad temperature values (e.g. two readings 15 ms apart, 19°C then 13°C). We
# reject a reading whose change from the last accepted value is physically
# implausible *for the time elapsed*: allowed change = BASE_TOLERANCE +
# MAX_RATE * seconds. This is rate-based rather than a fixed jump, so it also
# catches a small delta over a tiny interval (a 6°C move in 15 ms is impossible
# even though 6°C < any fixed threshold) — the original fixed-threshold guard
# let those walk through in the same poll. Only ONE reading is ever skipped;
# the next is always accepted, so a genuine change is delayed at most one poll
# and never permanently hidden. Air temperature can't plausibly move faster
# than a few °C/min even with the A/C flat out, so 0.1 °C/s (6 °C/min) is a
# generous ceiling; BASE_TOLERANCE absorbs sensor noise on near-simultaneous
# readings.
TEMP_SPIKE_BASE_TOLERANCE_C = 3.0
TEMP_SPIKE_MAX_RATE_C_PER_S = 0.1

# basicVehicleStatus.mileage is a 16-bit field, so once the odometer passes
# 6553.5 km it saturates at the uint16 maximum (65535) and stays there (#280).
# Treat that exact value as invalid so the mileage sensor falls back to the
# wider ChrgMgmtData.mileage field, which holds the true odometer.
MILEAGE_UINT16_SATURATION = 65535

# Charging status codes indicating that the vehicle is actively using the
# charging/discharging system.  Used by the coordinator to select the
# charging update interval and keep the session alive.
# 13 = V2X_DISCHARGING — included so V2X export sessions get the same
# frequent refresh cadence as AC/DC charging sessions.
CHARGING_STATUS_CODES = {1, 3, 10, 12, 13}

# Release India's operational charging flag after a prolonged gap in advancing
# charge frames. This does not establish a measured charge-stop or end a session.
INDIA_CHARGING_FLAG_MAX_AGE = timedelta(minutes=30)

# Statuses that count as energy going INTO the battery, for the Last Charge
# Energy session tracking (#262). Deliberately excludes 13 (V2X_DISCHARGING):
# that is energy flowing the other way, so it must never open a charge session.
CHARGE_SESSION_STATUS_CODES = {1, 3, 10, 12}

# Not charging, but not over either, while the cable is still connected:
# 5 Connecting, 6 Unrecognized Connection, 7 Plugged In, 8 Charging Stopped,
# 9 Scheduled Charging.
#
# None of these says a charge is about to start. Which one a waiting car
# reports depends on the car and the charger: on a Zappi, @SteveMSJ's cars
# and an MG HS PHEV sit in 5 (Connecting) for hours -- before the first
# burst and between the bursts of a smart-tariff night. An MGS6 on an Ohme
# showed 8 when first plugged in and then, once charged, spent the night
# going between 5 and 2 (Charging Finished), an hour or more at a time.
# 1.3.0-beta12 polled again a minute later, three times,
# whenever 5 was first seen, on the strength of one DC charge where it
# lasted two minutes (#407). On a waiting car those polls cannot catch
# anything, so they were removed in beta13. Don't speed up polling on any
# of these states. A charge in progress that drops to one of these is
# treated as paused (trip_stats.CHARGE_PAUSE_MAX_SECONDS) rather than ended.
# 2 (Charging Finished) and 0 (Unplugged) end it at once; so does anything
# not listed here.
CHARGE_PAUSED_STATUS_CODES = {5, 6, 7, 8, 9}

# Platforms
PLATFORMS = [
    "binary_sensor",
    "button",
    "climate",
    "datetime",
    "device_tracker",
    "event",
    "lock",
    "number",
    "select",
    "sensor",
    "switch",
    "time",
]


# Battery SOC
class BatterySoc(Enum):
    """Enum for Battery SOC identification"""

    SOC_40 = 1
    SOC_50 = 2
    SOC_60 = 3
    SOC_70 = 4
    SOC_80 = 5
    SOC_90 = 6
    SOC_100 = 7


# Charge Current Limit
class ChargeCurrentLimitOption(Enum):
    C_IGNORE = 0
    C_6A = 1
    C_8A = 2
    C_16A = 3
    C_MAX = 4

    @staticmethod
    def to_code(limit: Union[str, "ChargeCurrentLimitOption"]):
        LOGGER.debug(f"Converting limit: {limit} (type: {type(limit)}) to code")
        if isinstance(limit, ChargeCurrentLimitOption):
            return limit
        if isinstance(limit, str):
            limit_upper = limit.upper()
            match limit_upper:
                case "6A":
                    return ChargeCurrentLimitOption.C_6A
                case "8A":
                    return ChargeCurrentLimitOption.C_8A
                case "16A":
                    return ChargeCurrentLimitOption.C_16A
                case "MAX":
                    return ChargeCurrentLimitOption.C_MAX
                case "0A (IGNORE)":
                    return ChargeCurrentLimitOption.C_IGNORE
                case "0A":
                    return ChargeCurrentLimitOption.C_IGNORE
                case _:
                    LOGGER.error(f"Unknown charge current limit: {limit}")
                    raise ValueError(f"Unknown charge current limit: {limit}")
        LOGGER.error(f"Invalid type for limit: {type(limit)}")
        raise TypeError(f"Invalid type for limit: {type(limit)}")

    @property
    def limit(self) -> str:
        match self:
            case ChargeCurrentLimitOption.C_6A:
                return "6A"
            case ChargeCurrentLimitOption.C_8A:
                return "8A"
            case ChargeCurrentLimitOption.C_16A:
                return "16A"
            case ChargeCurrentLimitOption.C_MAX:
                return "Max"
            case ChargeCurrentLimitOption.C_IGNORE:
                return "0A (Ignore)"
            case _:
                raise ValueError(f"Unknown charge current limit code: {self}")


# Windows List
class VehicleWindowId(Enum):
    """Enum for identifying vehicle windows."""

    DRIVER = "driver"
    WINDOW_2 = "window_2"
    WINDOW_3 = "window_3"
    WINDOW_4 = "window_4"
    SUNROOF = "sunroof"
