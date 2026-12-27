"""Entity names come from the translation files (#535).

@mirkin-pixel (who added the Dutch translation) pointed out that entity names
stayed English whatever the language: every entity set a hard-coded
"<brand> <model> <name>", which Home Assistant uses as-is. Entities now use
``has_entity_name`` with a translation key, and Home Assistant puts the device
name (brand and model) in front, so:

* English names are exactly what they were: "MG MGS6 EV Battery Heating";
* every other language shows its own;
* entity IDs and unique IDs don't change (unique IDs aren't built from the
  translated names, and existing entity IDs live in the entity registry).

ENGLISH_NAMES are the names every entity had in 2.0.0-beta17.
"""

import asyncio
import re
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import test_setup_and_config_flow  # noqa: F401 - loads the stubbed mg_saic package
from test_erac_fallback import SENSOR
from test_data_refresh_sensor import BINARY
from test_charging_controls_dropout import MODS
from test_power_tailgate import BUTTON
from test_controls_after_failed_poll import LOCK
from test_device_tracker import DEVICE_TRACKER
from test_holiday_mode_until_quiet import DATETIME
from test_climate_presets_and_local_control import CLIMATE
from entity_names import PKG_DIR, load

sys.path.insert(0, str(PKG_DIR))
import naming  # noqa: E402

EVENT = sys.modules["mg_saic.event"]
PLATFORM_MODULES = {
    "sensor": SENSOR, "binary_sensor": BINARY, "button": BUTTON, "lock": LOCK,
    "device_tracker": DEVICE_TRACKER, "datetime": DATETIME, "climate": CLIMATE,
    "event": EVENT, **MODS,
}
LANGUAGES = ("en", "nl", "es", "fr", "pt", "th")
# Kept from before #535: it already translated this sensor's states.
KEY_OVERRIDES = {("sensor", "Reachability"): "vehicle_reachability"}
# hassfest's rule for translation keys.
HASSFEST_KEY = re.compile(r"^(?!.+[_-]{2})(?![_-])[a-z0-9-_]+(?<![_-])$")

ENGLISH_NAMES = {
    "binary_sensor": (
        "Bonnet Status", "Boot Status", "Charging Gun State", "Data Refresh",
        "Dipped Beam Status", "Door Front Left", "Door Front Right", "Door Rear Left",
        "Door Rear Right", "Engine Status", "HVAC Status", "Handbrake", "Lock Status",
        "Main Beam Status", "Side Light Status", "Sunroof Status", "Tyre Pressure Low",
        "Ventilation", "Wheel Tyre Monitor Status", "Window Front Left",
        "Window Front Right", "Window Rear Left", "Window Rear Right",
    ),
    "button": (
        "Close Boot", "Close Windows", "Open Boot", "Open Windows", "Trigger Alarm",
        "Update Vehicle Data", "Ventilate Windows",
    ),
    "climate": (
        "Climate",
    ),
    "datetime": (
        "Holiday Mode Until",
    ),
    "device_tracker": (
        "GPS Location",
    ),
    "event": (
        "Command Errors",
    ),
    "lock": (
        "Lock",
    ),
    "number": (
        "Climate Target Temperature", "Target SOC",
    ),
    "select": (
        "Charging Current Limit", "Climate Mode", "Heated Seat Front Left Level",
        "Heated Seat Front Right Level", "Scheduled Charging Mode",
    ),
    "sensor": (
        "Added Electric Range", "Ancillary Battery Voltage",
        "Battery Capacity (Measured Over Time)", "Battery Energy",
        "Battery Health (Estimated)", "Battery Heating Status", "Brand",
        "Charge Session Duration", "Charger Input Current", "Charger Input Power",
        "Charger Input Voltage", "Charging Completion Time", "Charging Current",
        "Charging Current Limit", "Charging Data Freshness",
        "Charging Data Last Updated", "Charging Duration", "Charging Power",
        "Charging Status", "Charging Voltage", "Climate Mode", "Colour",
        "Data Freshness", "Efficiency Since Charge (SOC)",
        "Efficiency Since Last Charge (Driving Only)",
        "Efficiency Since Last Charge (Driving and Parked)", "Electric Range",
        "Estimated Range After Charging", "Exterior Temperature",
        "Front Left Heated Seat Level", "Front Right Heated Seat Level", "Fuel Level",
        "Fuel Range", "Instant Power", "Interior Temperature", "Journey Distance",
        "Last Charge Duration", "Last Charge Energy", "Last Charge Range Added",
        "Last Charging Stopped Push", "Last Key Seen", "Last Powered Off",
        "Last Powered On", "Last Push Received", "Last Start Push",
        "Last Trip Distance", "Last Trip Efficiency", "Last Trip Fuel Economy",
        "Last Update Time", "Last Vehicle Activity", "Mileage",
        "Mileage Since Last Charge", "Model", "Model Year", "Next Update Time",
        "Parked Energy Since Last Charge", "Power Mode",
        "Power Usage Since Last Charge", "Push Status", "Reachability",
        "Rear Left Heated Seat Status", "Rear Right Heated Seat Status",
        "Remaining Charging Time", "Requested Charging Current", "Series", "Speed",
        "State of Charge", "Steering Wheel Heat", "Target SOC",
        "Total Battery Capacity", "Tyre Pressure Front Left",
        "Tyre Pressure Front Right", "Tyre Pressure Rear Left",
        "Tyre Pressure Rear Right", "V2L Discharge Remaining Time",
        "V2L Output Current", "V2L Output Power", "V2L Output Voltage",
        "V2L Range At Discharge Limit", "VIN",
    ),
    "switch": (
        "Air Conditioning", "Battery Heating", "Battery Heating Schedule", "Charging",
        "Charging Port Lock", "Front Defrost", "Heated Seat Front Left",
        "Heated Seat Front Right", "Heated Seat Rear Left", "Heated Seat Rear Right",
        "Heated Steering Wheel", "Holiday Mode", "Holiday Mode Fully Quiet",
        "Negative Charging Values", "Quiet Charging", "Rear Window Defrost", "Sunroof",
    ),
    "time": (
        "Battery Heating Schedule Time", "Quiet Charging End", "Quiet Charging Start",
        "Scheduled Charging End", "Scheduled Charging Start",
    ),
}


# Names changed on purpose since, by key: the old English name above still
# gives the key, so entity IDs don't change.
RENAMED = {
    # 2.0.1-beta03: it's an estimate (battery % x capacity), beside the new
    # Last Charge Energy (Measured).
    ("sensor", "last_charge_energy"): "Last Charge Energy (Estimated)",
}
# Entities added since 2.0.0-beta17.
ADDED_NAMES = {
    # 2.0.1-beta03, an option (for the Spritmonitor integration).
    "sensor": ("Last Charge Energy (Measured)",),
}


def _name(platform, key, name):
    return RENAMED.get((platform, key), name)


def _key(platform, name):
    return KEY_OVERRIDES.get((platform, name)) or naming.entity_translation_key(name)


def _expected_keys():
    return {
        (platform, _key(platform, name))
        for names_by_platform in (ENGLISH_NAMES, ADDED_NAMES)
        for platform, names in names_by_platform.items()
        for name in names
    }


class HelperTests(unittest.TestCase):
    def test_keys_from_names(self):
        self.assertEqual(naming.entity_translation_key("Battery Heating"), "battery_heating")
        self.assertEqual(
            naming.entity_translation_key("Battery Health (Estimated)"),
            "battery_health_estimated",
        )
        self.assertEqual(naming.entity_translation_key("V2L Output Power"), "v2l_output_power")
        self.assertEqual(naming.entity_translation_key("HVAC Status"), "hvac_status")

    def test_use_translated_name(self):
        entity = NS()
        naming.use_translated_name(entity, "Heated Seat Front Left Level")
        self.assertIs(entity._attr_has_entity_name, True)
        self.assertEqual(entity._attr_translation_key, "heated_seat_front_left_level")
        naming.use_translated_name(entity, "Reachability", key="vehicle_reachability")
        self.assertEqual(entity._attr_translation_key, "vehicle_reachability")


class TranslationFileTests(unittest.TestCase):
    def test_english_names_are_unchanged(self):
        entities = load("en")["entity"]
        for platform, names in ENGLISH_NAMES.items():
            for name in names:
                with self.subTest(platform=platform, name=name):
                    key = _key(platform, name)
                    self.assertEqual(entities[platform][key]["name"], _name(platform, key, name))

    def test_added_names(self):
        entities = load("en")["entity"]
        for platform, names in ADDED_NAMES.items():
            for name in names:
                self.assertEqual(entities[platform][_key(platform, name)]["name"], name)

    def test_no_other_names_in_english(self):
        entities = load("en")["entity"]
        named = {
            (platform, key)
            for platform, keys in entities.items()
            for key, entry in keys.items()
            if "name" in entry
        }
        self.assertEqual(named, _expected_keys())

    def test_every_language_names_every_entity(self):
        for lang in LANGUAGES[1:]:
            entities = load(lang)["entity"]
            for platform, key in _expected_keys():
                with self.subTest(lang=lang, platform=platform, key=key):
                    name = entities[platform][key]["name"]
                    self.assertIsInstance(name, str)
                    self.assertEqual(name, name.strip())
                    self.assertTrue(name)
                    self.assertNotIn("{", name)

    def test_translated_names_are_not_left_in_english(self):
        # Names that read the same in every language are fine (VIN, Model...).
        same_everywhere = {"VIN", "Model", "Ventilation"}
        english = load("en")["entity"]
        for lang in LANGUAGES[1:]:
            entities = load(lang)["entity"]
            left = sorted(
                key
                for platform, key in _expected_keys()
                if entities[platform][key]["name"] == english[platform][key]["name"]
                and english[platform][key]["name"] not in same_everywhere
            )
            with self.subTest(lang=lang):
                self.assertEqual(left, [])

    def test_keys_suit_hassfest(self):
        for platform, key in _expected_keys():
            with self.subTest(key=key):
                self.assertRegex(key, HASSFEST_KEY)

    def test_existing_state_translations_kept(self):
        for lang in LANGUAGES:
            entities = load(lang)["entity"]
            with self.subTest(lang=lang):
                self.assertIn("awake", entities["sensor"]["vehicle_reachability"]["state"])
                self.assertIn("live", entities["sensor"]["data_freshness"]["state"])
                self.assertIn("push", entities["sensor"]["push_status"]["state"])
                self.assertIn("preset_mode", entities["climate"]["climate"]["state_attributes"])


class SourceTests(unittest.TestCase):
    PLATFORM_FILES = (
        "binary_sensor", "button", "climate", "datetime", "device_tracker", "event",
        "lock", "number", "select", "sensor", "switch", "time",
    )

    def test_no_hard_coded_names_left(self):
        for module in self.PLATFORM_FILES:
            source = (PKG_DIR / f"{module}.py").read_text()
            with self.subTest(module=module):
                # A hard-coded name would win over the translation, and with
                # has_entity_name show the brand and model twice.
                self.assertNotRegex(source, r"self\._attr_name\s*=")
                self.assertNotRegex(source, r"def name\(self\)")
                self.assertNotIn("brandName} {", source)


def _coordinator(vehicle_type, backend):
    vin_info = MagicMock()
    vin_info.vin = "VIN1"
    vin_info.brandName = "MG"
    vin_info.modelName = "MGS6 EV"
    vin_info.modelYear = "2025"
    vin_info.series = "SERIES"
    vin_info.colorName = "Red"
    vin_info.vehicleModelConfiguration = []
    coordinator = MagicMock()
    coordinator.vin = "VIN1"
    coordinator.vin_info = vin_info
    coordinator.vehicle_type = vehicle_type
    coordinator.data = {"info": [vin_info], "status": MagicMock(), "charging": MagicMock()}
    coordinator.client = backend
    coordinator.last_update_success = True
    coordinator.backend_supports = lambda feature: True
    return coordinator


def _entities(vehicle_type, india=False):
    """Every entity each platform creates for this kind of car, all options on."""
    backend = MagicMock()
    backend._india_backend = india
    coordinator = _coordinator(vehicle_type, backend)
    entry = NS(
        entry_id="E",
        data={"vin": "VIN1", "username": "u", "region": SENSOR.REGION_INDIA if india else "EU"},
        options={},
    )
    hass = MagicMock()
    hass.data = {"mg_saic": {"E_coordinator": coordinator, "E": backend}}
    created = []
    for platform, module in PLATFORM_MODULES.items():
        added = []
        asyncio.run(
            module.async_setup_entry(
                hass, entry, lambda ents, update_before_add=False: added.extend(ents)
            )
        )
        created.extend((platform, entity) for entity in added)
    return coordinator, created


class EntityTests(unittest.TestCase):
    def test_every_entity_on_every_kind_of_car(self):
        english = load("en")["entity"]
        expected = _expected_keys()
        old_names = {
            f"MG MGS6 EV {_name(platform, _key(platform, name), name)}"
            for names_by_platform in (ENGLISH_NAMES, ADDED_NAMES)
            for platform, names in names_by_platform.items()
            for name in names
        }
        seen = set()
        for vehicle_type in ("BEV", "PHEV", "HEV", "ICE"):
            for india in (False, True):
                coordinator, created = _entities(vehicle_type, india)
                self.assertGreater(len(created), 50)
                for platform, entity in created:
                    attrs = entity.__dict__
                    key = attrs.get("_attr_translation_key") or getattr(
                        type(entity), "_attr_translation_key", None
                    )
                    with self.subTest(
                        car=vehicle_type, india=india, entity=type(entity).__name__, key=key
                    ):
                        self.assertIs(attrs.get("_attr_has_entity_name"), True)
                        self.assertNotIn("_attr_name", attrs)
                        self.assertIn((platform, key), expected)
                        device = f"{coordinator.vin_info.brandName} {coordinator.vin_info.modelName}"
                        self.assertIn(f"{device} {english[platform][key]['name']}", old_names)
                    seen.add((platform, key))
        # Only these two need something the test car doesn't have: a climate
        # control scheme for the Climate Mode select, and a car that reports
        # its journey distance.
        self.assertEqual(
            expected - seen, {("select", "climate_mode"), ("sensor", "journey_distance")}
        )


if __name__ == "__main__":
    unittest.main()
