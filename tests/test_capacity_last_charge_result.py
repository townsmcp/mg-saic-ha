"""Battery Capacity (Measured Over Time): why the last charge did or didn't count.

@mws1 on MGEVs, Nov 2026: a 41.8% charge on his IM6 didn't move Battery Health,
and nothing said why. It had to be worked out from Last Charge Energy's
attributes. From 2.0.1-beta01 the sensor's last_charge_result attribute says:
counted, adding up with other charges, or the check it missed.
"""

import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from test_charge_stats import ts as TRIP
from test_capacity_combined_charges import _charge, SAT_AM, SAT_PM, SUN

TRANSLATIONS = Path(TRIP.__file__).parent / "translations"


def _manager():
    return TRIP.TripStatsManager(MagicMock(), "entry", "VIN")


BIG = _charge("2026-11-28T20:00:00+00:00", 41.8, 40.3)


class LeftOutTests(unittest.TestCase):
    def test_a_good_big_charge_counts(self):
        self.assertIsNone(TRIP.capacity_left_out(BIG))

    def test_each_check(self):
        cases = {
            TRIP.CAPACITY_GAP: dict(BIG, energy_measured_unseen_s=4380),
            TRIP.CAPACITY_ESTIMATED: dict(BIG, energy_measured_estimated_kWh=11.0),
            TRIP.CAPACITY_UNDER_MIN: dict(BIG, soc_added_pct=12.0, energy_measured_kWh=11.4),
            TRIP.CAPACITY_FEW_READINGS: dict(BIG, energy_measured_samples=2),
            TRIP.CAPACITY_OUT_OF_RANGE: dict(BIG, energy_measured_kWh=1.0),
            TRIP.CAPACITY_NOT_MEASURED: dict(BIG, energy_measured_kWh=None),
        }
        for expected, charge in cases.items():
            self.assertEqual(TRIP.capacity_left_out(charge), expected, expected)
        self.assertEqual(TRIP.capacity_left_out(None), TRIP.CAPACITY_NOT_MEASURED)

    def test_the_gap_is_named_first(self):
        # Michael's case: big enough, but over an hour unseen (and slow).
        charge = dict(BIG, energy_measured_unseen_s=7200, energy_measured_samples=2)
        self.assertEqual(TRIP.capacity_left_out(charge), TRIP.CAPACITY_GAP)

    def test_agrees_with_capacity_sample(self):
        for charge in (BIG, SAT_AM, dict(BIG, energy_measured_unseen_s=60),
                       dict(BIG, energy_measured_samples=2), dict(BIG, soc_added_pct=29.9)):
            self.assertEqual(
                TRIP.capacity_sample(charge) is not None,
                TRIP.capacity_left_out(charge) is None,
                charge,
            )


class LastChargeTests(unittest.TestCase):
    def test_counted(self):
        m = _manager()
        self.assertTrue(m.note_capacity_sample(BIG))
        self.assertEqual(m.capacity_last_charge, {
            "charged_at": BIG["charge_end_ts"],
            "result": TRIP.CAPACITY_COUNTED,
            "soc_added_pct": 41.8,
        })

    def test_left_out_says_why(self):
        m = _manager()
        self.assertFalse(m.note_capacity_sample(dict(BIG, energy_measured_unseen_s=4380)))
        self.assertEqual(m.capacity_last_charge["result"], TRIP.CAPACITY_GAP)

    def test_smaller_charges_adding_up_then_counting(self):
        m = _manager()
        m.note_capacity_sample(SAT_AM)
        self.assertEqual(m.capacity_last_charge["result"], TRIP.CAPACITY_ADDING_UP)
        m.note_capacity_sample(SAT_PM)
        self.assertEqual(m.capacity_last_charge["result"], TRIP.CAPACITY_ADDING_UP)
        m.note_capacity_sample(SUN)
        self.assertEqual(m.capacity_last_charge["result"], TRIP.CAPACITY_COUNTED)

    def test_enough_percent_but_too_few_readings_between_them(self):
        m = _manager()
        m.note_capacity_sample(dict(SAT_AM, soc_added_pct=32.0, energy_measured_samples=2))
        self.assertEqual(m.capacity_last_charge["result"], TRIP.CAPACITY_FEW_READINGS)

    def test_survives_a_restart(self):
        from test_charge_reload import _loaded, _saved

        m = _manager()
        m.note_capacity_sample(dict(BIG, energy_measured_unseen_s=4380))
        reloaded = _loaded(_saved(m))
        self.assertEqual(reloaded.capacity_last_charge["result"], TRIP.CAPACITY_GAP)

    def test_a_bad_saved_value_is_dropped(self):
        from test_charge_reload import _loaded, _saved

        m = _manager()
        m.capacity_last_charge = {"result": "nonsense"}
        self.assertIsNone(_loaded(_saved(m)).capacity_last_charge)


class SensorTests(unittest.TestCase):
    def _attrs(self, manager):
        from types import SimpleNamespace as NS
        from test_erac_fallback import SENSOR

        coordinator = NS(
            vin_info=NS(vin="VIN1", brandName="MG", modelName="IM6"),
            trip_stats=manager,
            effective_battery_capacity_kwh=None,
        )
        return SENSOR.SAICMGMeasuredBatteryCapacitySensor(coordinator, NS(entry_id="e1")).extra_state_attributes

    def test_shown_with_no_charge_counted_yet(self):
        m = _manager()
        m.note_capacity_sample(dict(BIG, energy_measured_unseen_s=4380))
        self.assertEqual(self._attrs(m), {
            "last_charge_result": "gap_over_an_hour",
            "last_charge_at": BIG["charge_end_ts"],
            "last_charge_soc_added_pct": 41.8,
        })

    def test_shown_alongside_the_average(self):
        m = _manager()
        m.note_capacity_sample(BIG)
        later = dict(BIG, charge_end_ts="2026-11-30T20:00:00+00:00", energy_measured_samples=2)
        m.note_capacity_sample(later)
        attrs = self._attrs(m)
        self.assertEqual(attrs["charges_in_average"], 1)
        self.assertEqual(attrs["last_charge_result"], "too_few_readings")
        self.assertEqual(attrs["last_charge_at"], later["charge_end_ts"])

    def test_nothing_before_any_charge(self):
        self.assertIsNone(self._attrs(_manager()))


class TranslationTests(unittest.TestCase):
    def test_every_result_is_translated_in_every_language(self):
        for path in sorted(TRANSLATIONS.glob("*.json")):
            attrs = json.loads(path.read_text())["entity"]["sensor"][
                "battery_capacity_measured_over_time"
            ]["state_attributes"]["last_charge_result"]
            self.assertTrue(attrs["name"], path.name)
            self.assertEqual(set(attrs["state"]), set(TRIP.CAPACITY_RESULTS), path.name)


if __name__ == "__main__":
    unittest.main()
