"""The climate entity hands its temperatures over under the names each Home Assistant version uses.

Home Assistant 2026.11 renamed the climate temperature properties with a
native_ prefix (temperature_unit, current_temperature, target_temperature).
Older versions only know the old names; 2026.11 and later still accept them
until 2027.11, but log a deprecation warning on every start. We support Home
Assistant from 2025.12, so climate.py picks the names from the running
version (NATIVE_TEMPERATURE_NAMES). These tests load the climate entity as
both an older and a newer Home Assistant and check that each gets only its own
names, with the same temperatures behind them.
"""

import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import test_climate_presets_and_local_control as harness

OLD_NAMES = ("temperature_unit", "current_temperature", "target_temperature", "_attr_temperature_unit")
NEW_NAMES = (
    "_attr_native_temperature_unit",
    "native_current_temperature",
    "native_target_temperature",
)


def _climate_for(version):
    """climate.py loaded as Home Assistant ``version`` (major, minor) would load it."""
    harness._load_climate()  # fresh stubs, as the climate tests use
    ha_const = sys.modules["homeassistant.const"]
    if version is not None:
        ha_const.MAJOR_VERSION, ha_const.MINOR_VERSION = version
    return harness._load(
        f"{harness.PACKAGE}.climate", harness.PKG_DIR / "climate.py"
    )


class _Case(harness._Base):
    version = None

    def setUp(self):
        self.climate = _climate_for(self.version)
        patcher = mock.patch.object(harness, "CLIMATE", self.climate)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Leave the shared module as the climate tests expect it.
        self.addCleanup(harness._load_climate)

    def _entity_with_cabin(self, interior):
        entity = self._entity()
        entity.coordinator.data["status"].basicVehicleStatus.interiorTemperature = interior
        return entity

    def _defined(self, name):
        """True if the integration's class itself defines ``name``."""
        return name in vars(self.climate.SAICMGClimateEntity)


class NewerHomeAssistantTests(_Case):
    """2026.11 and later: only the native_ names, so no deprecation warning."""

    version = (2026, 11)

    def test_uses_the_native_names_only(self):
        self.assertTrue(self.climate.NATIVE_TEMPERATURE_NAMES)
        for name in NEW_NAMES:
            self.assertTrue(self._defined(name), name)
        for name in OLD_NAMES:
            self.assertFalse(self._defined(name), name)
        self.assertEqual(
            self.climate.SAICMGClimateEntity._attr_native_temperature_unit, "celsius"
        )

    def test_same_temperatures(self):
        entity = self._entity_with_cabin(19)
        self.assertEqual(entity.native_current_temperature, 19)
        self.assertEqual(entity.native_target_temperature, 22.0)

    def test_no_cabin_reading_is_none(self):
        # -128 is the car's "no reading".
        self.assertIsNone(self._entity_with_cabin(-128).native_current_temperature)

    def test_the_constructor_sets_no_old_name(self):
        entity = self._entity()
        self.assertNotIn("_attr_temperature_unit", vars(entity))


class LaterReleasesTests(_Case):
    version = (2027, 1)

    def test_later_versions_use_the_native_names_too(self):
        self.assertTrue(self.climate.NATIVE_TEMPERATURE_NAMES)
        self.assertTrue(self._defined("native_current_temperature"))
        self.assertFalse(self._defined("current_temperature"))


class OlderHomeAssistantTests(_Case):
    """Before 2026.11 (we support 2025.12 onwards): only the old names."""

    version = (2026, 10)

    def test_uses_the_old_names_only(self):
        self.assertFalse(self.climate.NATIVE_TEMPERATURE_NAMES)
        for name in ("_attr_temperature_unit", "current_temperature", "target_temperature"):
            self.assertTrue(self._defined(name), name)
        for name in NEW_NAMES:
            self.assertFalse(self._defined(name), name)
        self.assertEqual(self.climate.SAICMGClimateEntity._attr_temperature_unit, "celsius")

    def test_same_temperatures(self):
        entity = self._entity_with_cabin(19)
        self.assertEqual(entity.current_temperature, 19)
        self.assertEqual(entity.target_temperature, 22.0)

    def test_no_cabin_reading_is_none(self):
        self.assertIsNone(self._entity_with_cabin(-128).current_temperature)


class OldestSupportedTests(_Case):
    version = (2025, 12)

    def test_the_oldest_supported_version_uses_the_old_names(self):
        self.assertFalse(self.climate.NATIVE_TEMPERATURE_NAMES)
        self.assertTrue(self._defined("current_temperature"))
        self.assertEqual(self._entity_with_cabin(21).current_temperature, 21)


class TemperatureUnitTests(unittest.TestCase):
    def test_no_hand_written_temperature_unit_property(self):
        # The unit comes from the _attr_ name chosen at the end of the class,
        # not a temperature_unit property (which 2026.11 warns about).
        source = (harness.PKG_DIR / "climate.py").read_text()
        self.assertNotIn("def temperature_unit", source)
        self.assertNotIn("self._attr_temperature_unit", source)


if __name__ == "__main__":
    unittest.main()
