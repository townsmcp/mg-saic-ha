# File: tests/test_vehicle_profiles.py
#
# Unit tests for the per-series VEHICLE_PROFILES table in const.py, focused on
# the battery-capacity override that corrects the SAIC API's unreliable
# totalBatteryCapacity field.
#
# These tests run in plain CPython (no Home Assistant installed), matching the
# python-tests.yaml CI workflow.  const.py imports voluptuous and a Home
# Assistant helper at module level, so those are stubbed before it is loaded,
# and the mg_saic package is registered manually so importing const does NOT
# execute __init__.py (which needs a full Home Assistant runtime).  This mirrors
# tests/test_backends.py.
#
# Guarded invariants:
#   * The recurring bogus SAIC placeholder totalBatteryCapacity=725 (→ 72.5 kWh)
#     must be corrected for the IM6 (series S12L, Discussion #53): the profile
#     forces 100 kWh for the confirmed Platinum/Performance pack.
#   * Series matching is a substring test (VinInfo.series is e.g. 'S12L'), so
#     the profile must resolve for the real-world series string.
#   * The IM6 profile changes ONLY the battery capacity relative to the default
#     profile — every other (climate/feature) field must stay identical, so the
#     fix cannot regress the car's untested climate behaviour.

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock

REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = REPO_ROOT / "custom_components" / "mg_saic"


def _stub(name):
    """Register a MagicMock module stub if *name* is not importable."""
    if name in sys.modules:
        return
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = MagicMock()


def _load(name, path):
    """Load a module from *path* under *name* without touching __init__.py."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


for _name in (
    "voluptuous",
    "homeassistant",
    "homeassistant.helpers",
    "homeassistant.helpers.config_validation",
):
    _stub(_name)

if "mg_saic" not in sys.modules:
    _pkg = types.ModuleType("mg_saic")
    _pkg.__path__ = [str(PKG_DIR)]
    sys.modules["mg_saic"] = _pkg

const = _load("mg_saic.const", PKG_DIR / "const.py")


def _resolve_profile(series):
    """Reproduce the coordinator's substring match against VEHICLE_PROFILES.

    Mirrors MGSAICDataUpdateCoordinator._process_vehicle_info: iterate the
    profiles in order and return the first whose key is a substring of the
    upper-cased series, else the default profile.
    """
    series = (series or "").upper()
    for key, profile in const.VEHICLE_PROFILES.items():
        if key in series:
            return key, profile
    return None, const.DEFAULT_VEHICLE_PROFILE


class TestIM6BatteryCapacity(unittest.TestCase):
    """IM6 (series S12L) — Discussion #53: correct the bogus 72.5 kWh reading."""

    def test_s12l_profile_exists(self):
        self.assertIn("S12L", const.VEHICLE_PROFILES)

    def test_s12l_overrides_capacity_to_100(self):
        # The API reports totalBatteryCapacity=725 (→ 72.5 kWh); the profile must
        # override it with the real 100 kWh Platinum/Performance pack.
        self.assertEqual(
            const.VEHICLE_PROFILES["S12L"]["battery_capacity_kwh"], 96.5
        )

    def test_s12l_does_not_reuse_the_bogus_value(self):
        # Guard against anyone "trusting the API" (None) or pinning the placeholder.
        capacity = const.VEHICLE_PROFILES["S12L"]["battery_capacity_kwh"]
        self.assertIsNotNone(capacity)
        self.assertNotAlmostEqual(capacity, 72.5, places=3)

    def test_real_world_series_string_resolves_to_the_profile(self):
        # VinInfo.series in the wild is exactly 'S12L' (see #53 log).
        key, profile = _resolve_profile("S12L")
        self.assertEqual(key, "S12L")
        self.assertEqual(profile["battery_capacity_kwh"], 96.5)

    def test_match_is_case_insensitive_substring(self):
        # The coordinator upper-cases the series before matching; make sure a
        # decorated/lower-case series string still resolves.
        key, profile = _resolve_profile("s12l l")
        self.assertEqual(key, "S12L")
        self.assertEqual(profile["battery_capacity_kwh"], 96.5)

    def test_only_battery_capacity_differs_from_default(self):
        # The fix must be surgical: relative to the default profile the IM6 used
        # while unprofiled, the ONLY field that may differ is battery_capacity_kwh.
        # Any other divergence would silently change the car's (untested) climate
        # or feature behaviour.
        s12l = const.VEHICLE_PROFILES["S12L"]
        default = const.DEFAULT_VEHICLE_PROFILE
        for field, default_value in default.items():
            if field == "battery_capacity_kwh":
                continue
            self.assertIn(
                field,
                s12l,
                msg=f"S12L is missing default field {field!r}",
            )
            self.assertEqual(
                s12l[field],
                default_value,
                msg=f"S12L unexpectedly changes {field!r} vs the default profile",
            )


class TestP12LClimate(unittest.TestCase):
    """MG IM5 (series P12L) climate profile — #326.

    Guards against the actual failure reported: unprofiled P12L fell to
    DEFAULT's fan_speed scheme, which maps remoteClimateStatus=2 (the car's
    real cooling status) to "fan_only" — the same #277 (MGS5) signature.
    """

    def test_p12l_profile_exists(self):
        self.assertIn("P12L", const.VEHICLE_PROFILES)

    def test_real_world_series_string_resolves_to_the_profile(self):
        # VinInfo.series in the #326 log is exactly 'P12L'.
        key, profile = _resolve_profile("P12L")
        self.assertEqual(key, "P12L")
        self.assertEqual(profile["climate_control_scheme"], "mode_select")

    def test_match_is_case_insensitive_substring(self):
        key, profile = _resolve_profile("p12l")
        self.assertEqual(key, "P12L")

    def test_uses_mode_select_scheme_not_fan_speed(self):
        # The reported app has no fan-speed control (temperature + AC on/off
        # only), matching the MGS6/MGS5 mode_select scheme rather than a
        # fan slider.
        self.assertEqual(
            const.VEHICLE_PROFILES["P12L"]["climate_control_scheme"], "mode_select"
        )

    def test_status_2_does_not_map_to_fan_only(self):
        # This is the exact #326 bug: status 2 must never resolve to
        # fan-only on this model. It no longer needs to be a
        # climate_status_cool member to avoid that -- climate_mode_cool ==
        # climate_mode_heat == 2 (mirroring MIS3E, #374-style finding) means
        # it's caught by the ambiguous-mode disambiguation in
        # climate_mode_from_status before the status-set checks are ever
        # reached. Confirm both: the disambiguation is wired up, and 2 is
        # absent from the sets that could otherwise catch it wrong.
        p = const.VEHICLE_PROFILES["P12L"]
        self.assertEqual(p["climate_mode_cool"], p["climate_mode_heat"])
        self.assertEqual(p["climate_mode_cool"], 2)
        self.assertNotIn(2, p["climate_status_fan_only"])
        self.assertNotIn(2, p["climate_status_defrost"])

    def test_cool_and_fan_only_status_sets_are_disjoint(self):
        p = const.VEHICLE_PROFILES["P12L"]
        self.assertTrue(p["climate_status_cool"].isdisjoint(p["climate_status_fan_only"]))

    def test_climate_mode_cool_value_is_2(self):
        # Confirmed via #326 screenshot + logs: sending mode 2 is what the
        # app itself does to cool.
        self.assertEqual(const.VEHICLE_PROFILES["P12L"]["climate_mode_cool"], 2)

    def test_uses_usable_capacity_for_confirmed_long_range(self):
        # tabannis confirmed (#326) his P12L is the Long Range variant, i.e.
        # the 100 kWh NCM/800V pack — resolving the earlier variant ambiguity.
        # Profiles store USABLE capacity, not the nominal pack size (see
        # AS33P: 23.2 usable against a 24.7 nominal), because every energy
        # figure derived from it is energy you can actually use.
        self.assertEqual(
            const.VEHICLE_PROFILES["P12L"]["battery_capacity_kwh"], 96.5
        )

    def test_does_not_use_the_nominal_pack_size(self):
        # 100.0 would overstate every derived energy figure by ~3.5%.
        self.assertNotAlmostEqual(
            const.VEHICLE_PROFILES["P12L"]["battery_capacity_kwh"], 100.0, places=3
        )

    def test_does_not_reuse_the_bogus_value(self):
        # Guard against anyone "trusting the API" (None) or pinning the placeholder.
        capacity = const.VEHICLE_PROFILES["P12L"]["battery_capacity_kwh"]
        self.assertIsNotNone(capacity)
        self.assertNotAlmostEqual(capacity, 72.5, places=3)

    def test_no_energy_correction_capacity_override_only(self):
        # Mirrors S12L: this is a display-only capacity override, not an
        # energy-scaling correction (unlike AS33P, which needs both).
        self.assertIsNone(const.VEHICLE_PROFILES["P12L"]["charging_capacity_correction"])

    def test_only_declared_fields_differ_from_default(self):
        # Relative to the default profile P12L used while unprofiled, only the
        # fields this profile deliberately sets may differ — everything else
        # must stay identical so the fix cannot regress untested behaviour.
        p12l = const.VEHICLE_PROFILES["P12L"]
        default = const.DEFAULT_VEHICLE_PROFILE
        changed_fields = {
            "battery_capacity_kwh",
            "climate_control_scheme",
            "climate_mode_cool",
            "climate_mode_fan_only",
            "climate_mode_heat",
            "climate_mode_max_cool",
            "climate_mode_defrost",
            "climate_status_cool",
            "climate_status_fan_only",
            "climate_status_heat",
            "climate_status_defrost",
        }
        for field, default_value in default.items():
            if field in changed_fields:
                continue
            self.assertIn(field, p12l, msg=f"P12L is missing default field {field!r}")
            self.assertEqual(
                p12l[field],
                default_value,
                msg=f"P12L unexpectedly changes {field!r} vs the default profile",
            )

    def test_mirrors_mis3e_mode_values_as_best_effort(self):
        # Fan-only/heat/defrost/max-cool are unconfirmed on this model; they
        # should inherit the MIS3E values rather than invent new ones, so a
        # future confirmation only has to update this profile, not redesign it.
        # climate_status_cool/cool_uses_start_ac are included because they're
        # a direct, necessary consequence of climate_mode_heat mirroring
        # climate_mode_cool (the ambiguous-mode disambiguation mechanism),
        # not an independent claim. climate_mode_max_heat is deliberately
        # NOT mirrored -- P12L has no evidence mode 4 is a genuine dedicated
        # mode there at all, let alone a confirmed byte value for it.
        p12l = const.VEHICLE_PROFILES["P12L"]
        mis3e = const.VEHICLE_PROFILES["MIS3E"]
        self.assertNotIn("climate_mode_max_heat", p12l)
        for field in (
            "climate_mode_fan_only",
            "climate_mode_heat",
            "climate_mode_max_cool",
            "climate_mode_defrost",
            "climate_status_defrost",
            "climate_status_cool",
            "cool_uses_start_ac",
        ):
            self.assertEqual(p12l[field], mis3e[field], msg=f"{field} diverges from MIS3E")
        # climate_status_heat mirrors MIS3E's too, MINUS MIS3E's own confirmed
        # max-heat mode (4): status 4 only means "heating" on a car where mode
        # 4 is a real max-heat mode, and -- per the NotIn above -- P12L has no
        # evidence of that.
        self.assertEqual(
            p12l["climate_status_heat"],
            mis3e["climate_status_heat"] - {mis3e["climate_mode_max_heat"]},
        )
        # Nor does P12L inherit MIS3E's captured app HIGH command -- that's a
        # per-car capture, not a mirrored assumption.
        self.assertNotIn("climate_preset_high", p12l)


class TestEP21Climate(unittest.TestCase):
    """MG Marvel R Electric (series EP21) climate profile — #374.

    Guards the mapping reported by stfvrg: mode_select with an ambiguous
    general mode (byte 2, follows requested temperature either direction) on
    top of two unambiguous extremes (byte 3 max-cool, byte 4 max-heat) — the
    same shape as the AH4EM (MG4 EV URBAN, #243/#336), so Cool and Heat share
    byte 2 and rely on the same requested-mode disambiguation.
    """

    def test_ep21_profile_exists(self):
        self.assertIn("EP21", const.VEHICLE_PROFILES)

    def test_real_world_series_string_resolves_to_the_profile(self):
        # VinInfo.series in the #374 log is exactly 'EP21'.
        key, profile = _resolve_profile("EP21")
        self.assertEqual(key, "EP21")
        self.assertEqual(profile["climate_control_scheme"], "mode_select")

    def test_match_is_case_insensitive_substring(self):
        key, profile = _resolve_profile("ep21")
        self.assertEqual(key, "EP21")

    def test_uses_mode_select_scheme_not_fan_speed(self):
        self.assertEqual(
            const.VEHICLE_PROFILES["EP21"]["climate_control_scheme"], "mode_select"
        )

    def test_cool_and_heat_share_the_same_ambiguous_byte(self):
        # This is the crux of the mapping: byte 2 genuinely heats or cools
        # depending on the requested temperature (confirmed both ways in the
        # report), so both HVAC modes send it and rely on
        # cool_uses_start_ac's "trust what was last requested" disambiguation
        # to read remoteClimateStatus back correctly.
        p = const.VEHICLE_PROFILES["EP21"]
        self.assertEqual(p["climate_mode_cool"], p["climate_mode_heat"])
        self.assertEqual(p["climate_mode_cool"], 2)
        self.assertTrue(p["cool_uses_start_ac"])

    def test_max_cool_is_a_separate_unambiguous_byte(self):
        # Byte 3 ("LOW" in the app) is distinct from the general mode 2.
        p = const.VEHICLE_PROFILES["EP21"]
        self.assertEqual(p["climate_mode_max_cool"], 3)
        self.assertIn(3, p["climate_status_cool"])
        self.assertNotIn(2, p["climate_status_cool"])

    def test_fan_only_and_defrost_bytes(self):
        p = const.VEHICLE_PROFILES["EP21"]
        self.assertEqual(p["climate_mode_fan_only"], 1)
        self.assertEqual(p["climate_status_fan_only"], {1})
        self.assertEqual(p["climate_mode_defrost"], 5)
        self.assertEqual(p["climate_status_defrost"], {5})

    def test_climate_status_heat_gates_heat_mode_being_offered(self):
        # Non-empty so HVACMode.HEAT is offered at all (see climate.py's
        # mode_select branch) -- the actual status-2 resolution goes through
        # requested_hvac_mode, not this set, since it's shadowed by the
        # ambiguous-byte check in climate_mode_from_status.
        p = const.VEHICLE_PROFILES["EP21"]
        self.assertTrue(p["climate_status_heat"])

    def test_capacity_confirmed(self):
        # CONFIRMED 2026-09-14 (#374): 69.9 kWh. Supersedes the earlier
        # deliberate None -- that was itself withdrawn by the reporter as a
        # slip in their own testing, not a real problem with the figure.
        self.assertEqual(const.VEHICLE_PROFILES["EP21"]["battery_capacity_kwh"], 69.9)

    def test_only_declared_fields_differ_from_default(self):
        ep21 = const.VEHICLE_PROFILES["EP21"]
        default = const.DEFAULT_VEHICLE_PROFILE
        changed_fields = {
            "climate_control_scheme",
            "climate_status_fan_only",
            "battery_capacity_kwh",
            # #533: no charging current setting on the Marvel R.
            "supports_charging_current_limit",
        }
        for field, default_value in default.items():
            if field in changed_fields:
                continue
            self.assertIn(field, ep21, msg=f"EP21 is missing default field {field!r}")
            self.assertEqual(
                ep21[field],
                default_value,
                msg=f"EP21 unexpectedly changes {field!r} vs the default profile",
            )


class TestBatteryCapacityOverridesAreSane(unittest.TestCase):
    """Every declared battery override must be a plausible real capacity."""

    def test_no_profile_pins_the_bogus_placeholder(self):
        # 72.5 kWh is the ×0.1 decode of the SAIC placeholder 725 and must never
        # be hard-coded as a "known-good" capacity.
        for key, profile in const.VEHICLE_PROFILES.items():
            capacity = profile.get("battery_capacity_kwh")
            if capacity is not None:
                self.assertNotAlmostEqual(
                    capacity,
                    72.5,
                    places=3,
                    msg=f"{key} pins the bogus 72.5 kWh placeholder",
                )

    def test_declared_capacities_are_in_a_plausible_range(self):
        for key, profile in const.VEHICLE_PROFILES.items():
            capacity = profile.get("battery_capacity_kwh")
            if capacity is not None:
                self.assertGreater(capacity, 5.0, msg=f"{key} capacity too small")
                self.assertLess(capacity, 250.0, msg=f"{key} capacity too large")

    def test_mgs5_uses_usable_not_gross_capacity(self):
        # #301 (SteveMSJ): MGS5 EV Long Range is 64 kWh gross / 62.1 kWh usable.
        # The table's convention is usable, so it must be 62.1, not 64.0.
        self.assertEqual(const.VEHICLE_PROFILES["MZS3E"]["battery_capacity_kwh"], 62.1)


class TestFuelTankSizes(unittest.TestCase):
    """#301: per-model fuel-tank litres for the combustion (ICE/HEV/PHEV) profiles."""

    KNOWN = {
        "ZP22": 36.0,   # MG3 Hybrid+ (HEV)
        "ZS32": 41.0,   # MG ZS Hybrid+ (HEV, #441)
        "IS31P": 65.0,  # MG S9 PHEV
        "AS33P": 37.0,  # MG HS PHEV (UK/EU default; AU Super Hybrid is 55 L)
    }

    def test_known_tanks_populated(self):
        for series, litres in self.KNOWN.items():
            self.assertEqual(
                const.VEHICLE_PROFILES[series].get("fuel_tank_litres"),
                litres,
                msg=f"{series} fuel_tank_litres should be {litres}",
            )

    def test_default_profile_has_no_tank(self):
        # DEFAULT covers many unprofiled models, so it must not assume a size.
        self.assertIsNone(const.DEFAULT_VEHICLE_PROFILE.get("fuel_tank_litres"))

    def test_any_declared_tank_is_plausible(self):
        for series, profile in const.VEHICLE_PROFILES.items():
            litres = profile.get("fuel_tank_litres")
            if litres is not None:
                self.assertGreater(litres, 15.0, msg=f"{series} tank too small")
                self.assertLess(litres, 120.0, msg=f"{series} tank too large")


class TestAS33PClimate(unittest.TestCase):
    """MG HS PHEV (AS33P) climate profile — decoded from iSmart traffic (#262)."""

    def setUp(self):
        self.p = const.VEHICLE_PROFILES["AS33P"]

    def test_temp_range_reaches_30(self):
        # App slider runs 16–30 °C; the old cap of 28 made 29/30 unreachable.
        self.assertEqual(self.p["min_temp"], 16)
        self.assertEqual(self.p["max_temp"], 30)

    def test_linear_temp_index_matches_captured_wire_values(self):
        # temp_offset + (temp - min_temp) must reproduce the decoded paramId 20
        # values: 16→2, 23→9, 29→15 (so 30→16).
        off, lo = self.p["temp_offset"], self.p["min_temp"]
        idx = lambda t: off + (t - lo)
        self.assertEqual(idx(16), 2)
        self.assertEqual(idx(23), 9)
        self.assertEqual(idx(29), 15)
        self.assertEqual(idx(30), 16)

    def test_fixed_auto_fan_and_airflow_flags(self):
        # No remote fan control: fixed AUTO fan of 2, and Fan Only = AC Airflow.
        self.assertEqual(self.p["climate_fan_auto"], 2)
        self.assertTrue(self.p["climate_fan_only_airflow"])

    def test_cool_status_blocks_airflow(self):
        # The AC-Airflow guard treats any status outside {off, fan-only} as
        # "AC on, airflow blocked". So the cooling status must NOT be in the
        # fan-only set, or a running AC would fail to block airflow.
        cool = self.p["climate_status_cool"]
        fan_only = self.p["climate_status_fan_only"]
        self.assertTrue(cool.isdisjoint(fan_only))
        self.assertNotIn(0, cool)  # 0 is "off", never a cooling status

    def test_cool_status_matches_the_fixed_auto_fan_value(self):
        # CONFIRMED 2026-09-16 (Harry, #262): this is the exact bug -- every
        # active command (Cool, AC On) sends and echoes back climate_fan_auto
        # (2), since this car has no real per-speed fan control. Before this
        # fix, climate_status_cool was {3} (a value this car never actually
        # sends) and climate_status_fan_only was {2}, so a genuinely running
        # Cool command was caught by the fan-only set first and displayed as
        # "Fan Only" in Home Assistant. climate_status_cool must contain the
        # real fixed value, and climate_status_fan_only must not claim a
        # value it hasn't actually been confirmed to use.
        self.assertIn(self.p["climate_fan_auto"], self.p["climate_status_cool"])
        self.assertNotIn(
            self.p["climate_fan_auto"], self.p["climate_status_fan_only"]
        )
        self.assertEqual(self.p["climate_status_fan_only"], set())

    def test_usable_capacity_and_energy_correction(self):
        # HS PHEV pack: 24.7 kWh nominal / 23.2 kWh usable — display the usable.
        self.assertEqual(self.p["battery_capacity_kwh"], 23.2)
        # The API inflates energy fields (~3x); a correction must be present so
        # powerUsageSinceLastCharge / lastChargeEndingPower read as real kWh.
        correction = self.p["charging_capacity_correction"]
        self.assertIsNotNone(correction)
        # Sanity-check against the live report (#262/#301): the raw 41.9 kWh
        # Power Usage Since Last Charge must correct to roughly the real ~14 kWh
        # battery draw (57.9% of 24.7), not stay ~3x too high.
        self.assertAlmostEqual(41.9 * correction, 14.0, delta=0.6)


class TestBatteryCapacityOverride(unittest.TestCase):
    """User-supplied usable-capacity override (options flow)."""

    def test_parse_blank_and_none_mean_no_override(self):
        self.assertIsNone(const.parse_capacity_override(None))
        self.assertIsNone(const.parse_capacity_override(""))

    def test_parse_non_positive_means_no_override(self):
        self.assertIsNone(const.parse_capacity_override(0))
        self.assertIsNone(const.parse_capacity_override("0"))
        self.assertIsNone(const.parse_capacity_override(-5))

    def test_parse_non_numeric_means_no_override(self):
        self.assertIsNone(const.parse_capacity_override("abc"))

    def test_parse_valid_values(self):
        self.assertEqual(const.parse_capacity_override(61.7), 61.7)
        self.assertEqual(const.parse_capacity_override("62.1"), 62.1)

    def test_precedence_user_over_profile_over_api(self):
        # Mirror the coordinator's resolution: start from the profile value,
        # then let a user override win. API value only used when both are absent.
        def resolve(profile_val, user_override, api_val):
            known = profile_val  # profile (may be None -> API used downstream)
            override = const.parse_capacity_override(user_override)
            if override is not None:
                known = override
            return known if known is not None else api_val

        self.assertEqual(resolve(62.1, "61.7", 72.5), 61.7)   # user wins
        self.assertEqual(resolve(62.1, "", 72.5), 62.1)       # profile wins
        self.assertEqual(resolve(None, "", 72.5), 72.5)       # API fallback
        self.assertEqual(resolve(None, "61.7", 72.5), 61.7)   # user over API

    def test_recompute_on_options_save_without_reload(self):
        # Reproduces the reported bug (#301): a user set 61.7 for their MG4 but
        # Total Battery Capacity kept showing 72.5. Root cause was that
        # async_update_options (called on every options save) never re-read the
        # override or recomputed known_battery_capacity_kwh — only async_setup
        # (which runs once, at integration load) did. This mirrors the fixed
        # async_update_options formula and checks it responds to repeated saves
        # with no reload in between.
        profile_capacity = None  # e.g. EH32 (MG4) — capacity not profiled

        def recompute(raw_option):
            override = const.parse_capacity_override(raw_option)
            return override if override is not None else profile_capacity

        self.assertIsNone(recompute(""))            # nothing set yet
        self.assertEqual(recompute("61.7"), 61.7)    # user saves an override
        self.assertEqual(recompute("64"), 64.0)      # user changes it again
        self.assertIsNone(recompute(""))             # user clears it


if __name__ == "__main__":
    unittest.main()
