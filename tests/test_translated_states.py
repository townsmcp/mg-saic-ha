"""State values and select options are translation keys (2.0.0, #537).

Home Assistant only translates a state or select option that is a key, so the
values that were English words ("Charging (AC)", "Low") became keys
("charging_ac", "low"), with the words in translations/<lang>.json. These
tests pin:

- every key is one hassfest accepts, and has a label in every language;
- the English labels are the words the entities showed before, so an English
  dashboard reads the same;
- the sensors only report values in their options (an unknown code reads
  "unknown" and is logged once, rather than "Unknown (11)");
- the selects offer and report keys;
- the old words still work where they can still turn up: a heated seat level
  saved before the upgrade, and set_charging_current_limit called with the
  old wording.
"""

import asyncio
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
import unittest.mock
from unittest.mock import MagicMock

import test_setup_and_config_flow  # noqa: F401 - loads the stubbed mg_saic package
from test_erac_fallback import SENSOR
from test_charging_controls_dropout import MODS

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "mg_saic"
_spec = importlib.util.spec_from_file_location("state_keys_under_test", PKG / "state_keys.py")
K = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(K)

LANGUAGES = ("en", "nl", "es", "fr", "pt", "th")
TRANSLATIONS = {
    lang: json.loads((PKG / "translations" / f"{lang}.json").read_text(encoding="utf-8"))
    for lang in LANGUAGES
}
# hassfest's rule for translation keys.
KEY_RE = re.compile(r"^(?!.+[_-]{2})(?![_-])[a-z0-9-_]+(?<![_-])$")

# (platform, translation key) -> the options the entity can report.
ENTITIES = {
    ("sensor", "power_mode"): K.POWER_MODE_OPTIONS,
    ("sensor", "charging_status"): K.CHARGING_STATUS_OPTIONS,
    ("sensor", "battery_heating_status"): K.ON_OFF_OPTIONS,
    ("sensor", "charging_current_limit"): K.CURRENT_LIMIT_SENSOR_OPTIONS,
    ("sensor", "front_left_heated_seat_level"): K.SEAT_LEVEL_SENSOR_OPTIONS,
    ("sensor", "front_right_heated_seat_level"): K.SEAT_LEVEL_SENSOR_OPTIONS,
    ("sensor", "rear_left_heated_seat_status"): K.ON_OFF_OPTIONS,
    ("sensor", "rear_right_heated_seat_status"): K.ON_OFF_OPTIONS,
    ("sensor", "steering_wheel_heat"): K.ON_OFF_OPTIONS,
    ("select", "charging_current_limit"): K.CURRENT_LIMIT_OPTIONS,
    ("select", "climate_mode"): ["off", "cool", "fan_only", "heat_cool", "heat"],
    ("select", "heated_seat_front_left_level"): K.SEAT_LEVEL_OPTIONS,
    ("select", "heated_seat_front_right_level"): K.SEAT_LEVEL_OPTIONS,
    ("select", "scheduled_charging_mode"): list(K.SCHEDULED_CHARGING_MODES),
}

# What each entity showed before 2.0.0, by key: the English labels must match.
OLD_ENGLISH = {
    "power_mode": {0: "Off", 1: "Accessory", 2: "On", 3: "Start"},
    "charging_status": {
        0: "Unplugged", 1: "Charging (AC)", 2: "Charging Finished", 3: "Charging",
        4: "Fault Charging", 5: "Connecting", 6: "Unrecognized Connection",
        7: "Plugged In", 8: "Charging Stopped", 9: "Scheduled Charging",
        10: "Charging (DC)", 11: "V2L Adapter Connected", 12: "Charging",
        13: "V2X Discharging", 14: "V2X Discharge Stopped",
    },
    "charging_current_limit": {0: "0A (Ignore)", 1: "6A", 2: "8A", 3: "16A", 4: "Max"},
    "seat_level": {0: "Off", 1: "Low", 2: "Medium", 3: "High"},
}

ENTRY = NS(entry_id="e")


def _coordinator(**data):
    return NS(
        data=data,
        vin_info=NS(vin="VIN1", brandName="MG", modelName="Test"),
        last_update_success=True,
        charging_capacity_correction=None,
    )


class KeysAndLabelsTests(unittest.TestCase):
    def test_every_key_is_valid(self):
        for (platform, key), options in ENTITIES.items():
            for option in options:
                self.assertRegex(option, KEY_RE, f"{platform}.{key}: {option}")

    def test_every_option_has_a_label_in_every_language(self):
        for lang, tr in TRANSLATIONS.items():
            for (platform, key), options in ENTITIES.items():
                states = tr["entity"][platform][key].get("state", {})
                self.assertEqual(sorted(states), sorted(options), f"{lang} {platform}.{key}")
                for option, label in states.items():
                    self.assertTrue(label.strip(), f"{lang} {platform}.{key}.{option}")

    def test_action_selectors_have_labels(self):
        services = (PKG / "services.yaml").read_text()
        self.assertIn("translation_key: current_limit", services)
        self.assertIn("translation_key: scheduled_charging_mode", services)
        for lang, tr in TRANSLATIONS.items():
            self.assertEqual(
                list(tr["selector"]["current_limit"]["options"]), K.CURRENT_LIMIT_OPTIONS, lang
            )
            self.assertEqual(
                list(tr["selector"]["scheduled_charging_mode"]["options"]),
                list(K.SCHEDULED_CHARGING_MODES),
                lang,
            )

    def test_english_reads_as_before(self):
        sensor = TRANSLATIONS["en"]["entity"]["sensor"]
        select = TRANSLATIONS["en"]["entity"]["select"]
        for code, old in OLD_ENGLISH["power_mode"].items():
            self.assertEqual(sensor["power_mode"]["state"][K.POWER_MODE_BY_CODE[code]], old)
        for code, old in OLD_ENGLISH["charging_status"].items():
            self.assertEqual(
                sensor["charging_status"]["state"][K.CHARGING_STATUS_BY_CODE[code]], old
            )
        self.assertEqual(sensor["charging_status"]["state"]["not_charging"], "Not Charging")
        for code, old in OLD_ENGLISH["charging_current_limit"].items():
            key = K.CURRENT_LIMIT_BY_CODE[code]
            self.assertEqual(sensor["charging_current_limit"]["state"][key], old)
            self.assertEqual(select["charging_current_limit"]["state"][key], old)
        for code, old in OLD_ENGLISH["seat_level"].items():
            key = K.SEAT_LEVEL_BY_CODE[code]
            self.assertEqual(sensor["front_left_heated_seat_level"]["state"][key], old)
            self.assertEqual(select["heated_seat_front_left_level"]["state"][key], old)
        self.assertEqual(
            select["climate_mode"]["state"],
            {"off": "Off", "cool": "Cool", "fan_only": "Fan only",
             "heat_cool": "Heat/cool", "heat": "Heat"},
        )
        self.assertEqual(
            select["scheduled_charging_mode"]["state"],
            {"disabled": "Disabled", "until_target_soc": "Until Target SOC",
             "until_scheduled_time": "Until Scheduled Time"},
        )
        for key in ("battery_heating_status", "steering_wheel_heat", "rear_left_heated_seat_status"):
            self.assertEqual(sensor[key]["state"]["on"], "On")
            self.assertEqual(sensor[key]["state"]["off"], "Off")

    def test_every_old_word_maps_to_a_key_with_that_english_label(self):
        en = TRANSLATIONS["en"]["entity"]
        labels = {}
        for platform in ("sensor", "select"):
            for key in {k for p, k in ENTITIES if p == platform}:
                for option, label in en[platform][key]["state"].items():
                    labels.setdefault(label, set()).add(option)
        for old, key in K.LEGACY_VALUES.items():
            self.assertIn(key, labels.get(old, set()), old)
            self.assertEqual(K.to_key(old), key)
            self.assertEqual(K.to_key(key), key)

    def test_no_unknown_with_a_code_in_the_value(self):
        source = (PKG / "sensor.py").read_text()
        self.assertNotIn('f"Unknown (', source)


class SensorTests(unittest.TestCase):
    def test_charging_status_reports_keys(self):
        c = _coordinator(charging=None, status=None)
        sensor = SENSOR.SAICMGChargingSensor(
            c, ENTRY, "Charging Status", "bmsChrgSts", None, None, None, None, 1.0
        )
        self.assertEqual(sensor._attr_device_class, "enum")
        self.assertEqual(sensor._attr_options, K.CHARGING_STATUS_OPTIONS)
        for code, key in K.CHARGING_STATUS_BY_CODE.items():
            c.data["charging"] = NS(chrgMgmtData=NS(bmsChrgSts=code))
            self.assertEqual(sensor.native_value, key)
            self.assertIn(sensor.native_value, sensor._attr_options)

    def test_an_unknown_code_reads_unknown_and_is_logged_once(self):
        SENSOR._UNKNOWN_CODES_LOGGED.clear()
        c = _coordinator(charging=NS(chrgMgmtData=NS(bmsChrgSts=99)), status=None)
        sensor = SENSOR.SAICMGChargingSensor(
            c, ENTRY, "Charging Status", "bmsChrgSts", None, None, None, None, 1.0
        )
        with self.assertLogs(SENSOR.LOGGER, level="WARNING") as logs:
            self.assertEqual(sensor.native_value, "unknown")
            self.assertEqual(sensor.native_value, "unknown")
        self.assertEqual(len(logs.records), 1)
        self.assertIn("code 99", logs.output[0])

    def test_numeric_charging_sensors_are_not_enum(self):
        c = _coordinator(charging=None, status=None)
        sensor = SENSOR.SAICMGChargingSensor(
            c, ENTRY, "Charging Voltage", "bmsPackVol", "voltage", "V", None, "measurement", 0.25
        )
        self.assertEqual(sensor._attr_device_class, "voltage")
        self.assertFalse(hasattr(sensor, "_attr_options") and sensor._attr_options)

    def test_battery_heating_reports_on_off(self):
        c = _coordinator(charging=None, status=None)
        sensor = SENSOR.SAICMGChargingSensor(
            c, ENTRY, "Battery Heating Status", "bmsPTCHeatResp", None, None, None, None, 1.0
        )
        self.assertEqual(sensor._attr_options, K.ON_OFF_OPTIONS)
        for raw, key in ((1, "on"), (2, "off"), (0, "off")):
            c.data["charging"] = NS(chrgMgmtData=NS(bmsPTCHeatReqDspCmd=raw))
            self.assertEqual(sensor.native_value, key)

    def test_current_limit_reports_keys(self):
        c = _coordinator(charging=None, status=None)
        sensor = SENSOR.SAICMGChargingCurrentLimitSensor(
            c, ENTRY, "Charging Current Limit", "bmsAltngChrgCrntDspCmd",
            None, None, None, None, 1.0, "chrgMgmtData", "charging",
        )
        self.assertEqual(sensor._attr_device_class, "enum")
        for code, key in K.CURRENT_LIMIT_BY_CODE.items():
            c.data["charging"] = NS(chrgMgmtData=NS(bmsAltngChrgCrntDspCmd=code))
            self.assertEqual(sensor.native_value, key)
            self.assertIn(sensor.native_value, sensor._attr_options)

    def test_power_mode_reports_keys(self):
        c = _coordinator(status=None)
        sensor = SENSOR.SAICMGVehicleSensor(
            c, ENTRY, "Power Mode", "powerMode", "basicVehicleStatus",
            None, None, None, None, 1.0, "status",
        )
        self.assertEqual(sensor._attr_device_class, "enum")
        self.assertEqual(sensor._attr_options, K.POWER_MODE_OPTIONS)
        for code, key in K.POWER_MODE_BY_CODE.items():
            c.data["status"] = NS(basicVehicleStatus=NS(powerMode=code))
            self.assertEqual(sensor.native_value, key)

    def test_steering_wheel_reports_on_off(self):
        c = _coordinator(status=None)
        sensor = SENSOR.SAICMGSteeringWheelHeatSensor(
            c, ENTRY, "Steering Wheel Heat", "steeringHeatLevel",
            None, None, None, None,
        )
        self.assertEqual(sensor._attr_options, K.ON_OFF_OPTIONS)
        for raw, key in ((0, "off"), (1, "on"), (3, "on")):
            c.data["status"] = NS(basicVehicleStatus=NS(steeringHeatLevel=raw))
            self.assertEqual(sensor.native_value, key)


class SelectTests(unittest.TestCase):
    SELECT = MODS["select"]

    def test_current_limit_select(self):
        sel = self.SELECT.SAICMGChargingCurrentSelect(
            MagicMock(), MagicMock(), ENTRY, NS(vin="VIN1"), "VIN1", "mdi:current-ac"
        )
        self.assertEqual(sel._attr_options, ["0a", "6a", "8a", "16a", "max"])

    def test_seat_level_select(self):
        coordinator = MagicMock()
        coordinator.pending_seat_levels = {}
        sel = self.SELECT.SAICMGHeatedSeatLevelSelect(
            coordinator, MagicMock(spec=[]), ENTRY, NS(vin="VIN1"), "VIN1",
            "Front Left", "front_left", "frontLeftSeatHeatLevel", "mdi:car-seat-heater",
        )
        sel.async_write_ha_state = MagicMock()
        self.assertEqual(sel._attr_options, ["off", "low", "medium", "high"])
        asyncio.run(sel.async_select_option("medium"))
        self.assertEqual(coordinator.pending_seat_levels["front_left"], 2)
        self.assertEqual(sel.current_option, "medium")

    def test_scheduled_charging_options(self):
        for supports_soc, expected in (
            (True, ["disabled", "until_target_soc", "until_scheduled_time"]),
            (False, ["disabled", "until_scheduled_time"]),
        ):
            coordinator = MagicMock()
            coordinator.supports_target_soc = supports_soc
            sel = self.SELECT.SAICMGScheduledChargingModeSelect(
                coordinator, MagicMock(), ENTRY, NS(vin="VIN1"), "VIN1"
            )
            self.assertEqual(sel._attr_options, expected)

    def test_climate_mode_options_map_to_hvac_modes(self):
        mapping = self.SELECT.CLIMATE_MODE_OPTION_TO_HVAC
        self.assertEqual(sorted(mapping), sorted(["off", "cool", "fan_only", "heat", "heat_cool"]))


class ActionTests(unittest.TestCase):
    def test_current_limit_takes_keys_and_old_words(self):
        # The schema runs the value through state_keys.to_key, then checks it's
        # an option (voluptuous is stubbed in this harness, so check the parts).
        source = (PKG / "services.py").read_text()
        self.assertIn(
            "cv.string, state_keys.to_key, vol.In(state_keys.CURRENT_LIMIT_OPTIONS)", source
        )
        const = sys.modules["mg_saic.const"]
        code_by_key = {v: k for k, v in K.CURRENT_LIMIT_BY_CODE.items()}
        for given, key in (
            ("16a", "16a"), ("16A", "16a"), ("0A (Ignore)", "0a"), ("0a", "0a"),
            ("Max", "max"), ("max", "max"), ("6A", "6a"), ("8a", "8a"),
        ):
            self.assertEqual(K.to_key(given), key, given)
            self.assertIn(K.to_key(given), K.CURRENT_LIMIT_OPTIONS)
            # And the command code it turns into.
            self.assertEqual(const.ChargeCurrentLimitOption.to_code(key).value, code_by_key[key])
        self.assertNotIn(K.to_key("10A"), K.CURRENT_LIMIT_OPTIONS)

if __name__ == "__main__":
    unittest.main()


class UpgradeNoticeTests(unittest.TestCase):
    """Cars set up before 2.0.0 are migrated once, which raises the Repair item."""

    def setUp(self):
        self.setup = sys.modules["mg_saic.setup_module"]
        self.hass = NS(config_entries=NS(async_update_entry=MagicMock()))

    def _migrate(self, version, minor):
        entry = NS(version=version, minor_version=minor, entry_id="e1")
        with unittest.mock.patch.object(
            self.setup, "async_create_state_values_issue"
        ) as notice:
            result = asyncio.run(self.setup.async_migrate_entry(self.hass, entry))
        return result, notice

    def test_a_car_from_before_2_0_0_gets_the_notice_once(self):
        result, notice = self._migrate(1, 1)
        self.assertTrue(result)
        notice.assert_called_once_with(self.hass)
        self.hass.config_entries.async_update_entry.assert_called_once()
        self.assertEqual(
            self.hass.config_entries.async_update_entry.call_args.kwargs, {"minor_version": 2}
        )

    def test_a_car_already_on_1_2_gets_nothing(self):
        result, notice = self._migrate(1, 2)
        self.assertTrue(result)
        notice.assert_not_called()
        self.hass.config_entries.async_update_entry.assert_not_called()

    def test_an_entry_from_a_newer_version_is_refused(self):
        result, notice = self._migrate(2, 1)
        self.assertFalse(result)
        notice.assert_not_called()

    def test_new_installs_start_at_1_2(self):
        flow = sys.modules["mg_saic.config_flow"].SAICMGConfigFlow
        self.assertEqual((flow.VERSION, flow.MINOR_VERSION), (1, 2))

    def test_the_notice_and_its_text(self):
        spec = importlib.util.spec_from_file_location(
            "mg_saic.state_values_issue", PKG / "state_values_issue.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        ir = MagicMock()
        ir.IssueSeverity.WARNING = "warning"
        helpers = sys.modules.get("homeassistant.helpers")
        with unittest.mock.patch.dict(sys.modules, {"homeassistant.helpers.issue_registry": ir}):
            if helpers is not None:
                with unittest.mock.patch.object(helpers, "issue_registry", ir, create=True):
                    module.async_create_state_values_issue("hass")
            else:
                module.async_create_state_values_issue("hass")
        args, kwargs = ir.async_create_issue.call_args
        self.assertEqual(args[1:], ("mg_saic", "state_values_changed"))
        self.assertTrue(kwargs["is_fixable"])
        self.assertTrue(kwargs["is_persistent"])
        self.assertEqual(kwargs["translation_key"], "state_values_changed")
        self.assertIn("#state-values-from-200", kwargs["translation_placeholders"]["docs_url"])
        for lang, tr in TRANSLATIONS.items():
            issue = tr["issues"]["state_values_changed"]
            self.assertTrue(issue["title"], lang)
            self.assertIn("{docs_url}", issue["fix_flow"]["step"]["confirm"]["description"], lang)
        docs = (PKG.parents[1] / "docs" / "sensors.md").read_text()
        self.assertIn("## State values from 2.0.0", docs)

    def test_the_fix_flow_routes_by_issue(self):
        source = (PKG / "repairs.py").read_text()
        self.assertIn("if issue_id_ == STATE_VALUES_ISSUE_ID:", source)
        self.assertIn("return StateValuesRepairFlow()", source)
