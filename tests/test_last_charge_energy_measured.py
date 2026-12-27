"""Last Charge Energy (Measured), for the Spritmonitor integration (2.0.1-beta03).

The Spritmonitor integration's charging log (matbott/home_assistant_Spritmonitor,
#38) can take a car's "energy of the last charge" for charges a wallbox didn't
measure, but not one worked out from the battery %: Last Charge Energy is
exactly that (% added x battery size). This one is the power readings taken
through each charge, added up:

- the on-board charger's AC input (wall side) where the car reports it (MG4,
  MGS6), otherwise the battery's;
- the charges since the car was last driven, added up, as Spritmonitor counts
  everything while parked as one charge and reads the car's figure when it
  drives off;
- unknown when a charge in it couldn't be measured.

James's MGS6 against his Ohme's meter, Dec 2026: the battery's figure 9-13 %
under on every home charge (10 Dec: Ohme 21.33 kWh, battery 19.24), the car's
charger input about 3 % (3.46 kW beside the Ohme's 3.56 kW).
"""

import asyncio
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from test_charge_stats import CSnap, ts as TRIP
from test_erac_fallback import LOGIC, SENSOR
from test_charge_reload import _loaded, _saved

UTC = timezone.utc
T0 = datetime(2026, 12, 10, 18, 30, tzinfo=UTC)
START = int(T0.timestamp())
PKG = Path(TRIP.__file__).parent


def _iso(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat()


def _charge(battery=None, charger=None, odometer=7950.0, end="2026-12-11T00:30:04+00:00", **extra):
    charge = {"odometer_km": odometer, "charge_end_ts": end, "soc_added_pct": 25.1}
    for prefix, values in (("energy_measured_", battery), ("energy_input_measured_", charger)):
        for key, value in (values or {}).items():
            charge[prefix + key] = value
    charge.update(extra)
    return charge


TEN_DEC = _charge(
    battery={"kWh": 19.237, "estimated_kWh": 0.081, "samples": 73},
    charger={"kWh": 20.69, "estimated_kWh": 0.09, "samples": 73},
)


class FigureTests(unittest.TestCase):
    def test_charger_input_first(self):
        self.assertEqual(TRIP.measured_charge_figure(TEN_DEC), (20.69, "charger_input", None))

    def test_battery_when_there_is_no_charger_input(self):
        # A DC charge, or a car whose input scales aren't known.
        charge = _charge(battery={"kWh": 19.237, "estimated_kWh": 0.081})
        self.assertEqual(TRIP.measured_charge_figure(charge), (19.237, "battery", None))

    def test_over_an_hour_unseen_isnt_measured(self):
        charge = _charge(charger={"kWh": 12.0, "unseen_s": 4380})
        self.assertEqual(TRIP.measured_charge_figure(charge), (None, None, "gap_over_an_hour"))

    def test_mostly_filled_in_isnt_measured(self):
        charge = _charge(battery={"kWh": 1.705, "estimated_kWh": 0.562})
        self.assertEqual(TRIP.measured_charge_figure(charge), (None, None, "mostly_estimated"))

    def test_no_readings_isnt_measured(self):
        # The headline figure is there, but it's the estimate: never used.
        charge = _charge(energy_added_kWh=18.649, method="soc")
        self.assertEqual(TRIP.measured_charge_figure(charge), (None, None, "not_measured"))

    def test_a_blip_is_ignored(self):
        # James's MGS6, 4 Dec 02:03: 37 seconds, 0.1 %.
        charge = _charge(soc_added_pct=0.1, energy_added_kWh=0.1, method="counter")
        self.assertEqual(TRIP.measured_charge_figure(charge), (None, None, None))


def _manager():
    return TRIP.TripStatsManager(MagicMock(), "entry", "VIN")


class SinceDriveTests(unittest.TestCase):
    def test_one_charge(self):
        m = _manager()
        self.assertTrue(m.note_measured_charge(TEN_DEC))
        self.assertEqual(m.measured_since_drive["kWh"], 20.69)
        self.assertEqual(m.measured_since_drive["charges"], 1)
        self.assertEqual(m.measured_since_drive["sources"], ["charger_input"])

    def test_bursts_while_parked_add_up(self):
        # Octopus splitting a night into bursts more than 20 minutes apart.
        m = _manager()
        m.note_measured_charge(_charge(charger={"kWh": 6.5}, end="2026-12-10T22:30:00+00:00"))
        m.note_measured_charge(_charge(charger={"kWh": 4.25}, end="2026-12-11T01:00:00+00:00",
                                       odometer=7950.3))
        self.assertEqual(m.measured_since_drive["kWh"], 10.75)
        self.assertEqual(m.measured_since_drive["charges"], 2)
        self.assertEqual(m.measured_since_drive["last_charge_end"], "2026-12-11T01:00:00+00:00")

    def test_a_drive_starts_it_again(self):
        m = _manager()
        m.note_measured_charge(_charge(charger={"kWh": 6.5}))
        m.note_measured_charge(_charge(charger={"kWh": 4.25}, odometer=7985.0))
        self.assertEqual(m.measured_since_drive["kWh"], 4.25)
        self.assertEqual(m.measured_since_drive["charges"], 1)

    def test_an_unknown_odometer_starts_it_again(self):
        m = _manager()
        m.note_measured_charge(_charge(charger={"kWh": 6.5}))
        m.note_measured_charge(_charge(charger={"kWh": 4.25}, odometer=None))
        self.assertEqual(m.measured_since_drive["kWh"], 4.25)

    def test_one_unmeasured_charge_makes_it_unknown_until_the_next_drive(self):
        m = _manager()
        m.note_measured_charge(_charge(charger={"kWh": 6.5}))
        m.note_measured_charge(_charge(charger={"kWh": 3.0, "unseen_s": 5000}))
        m.note_measured_charge(_charge(charger={"kWh": 2.0}))
        self.assertEqual(m.measured_since_drive["not_measured"], "gap_over_an_hour")
        m.note_measured_charge(_charge(charger={"kWh": 9.0}, odometer=8000.0))
        self.assertIsNone(m.measured_since_drive["not_measured"])
        self.assertEqual(m.measured_since_drive["kWh"], 9.0)

    def test_a_blip_changes_nothing(self):
        m = _manager()
        m.note_measured_charge(TEN_DEC)
        before = dict(m.measured_since_drive)
        self.assertFalse(m.note_measured_charge(_charge(soc_added_pct=0.1)))
        self.assertEqual(m.measured_since_drive, before)

    def test_mixed_sources(self):
        m = _manager()
        m.note_measured_charge(_charge(charger={"kWh": 6.5}))
        m.note_measured_charge(_charge(battery={"kWh": 3.0}))
        self.assertEqual(m.measured_since_drive["sources"], ["charger_input", "battery"])
        self.assertEqual(m.measured_since_drive["kWh"], 9.5)

    def test_survives_a_restart(self):
        m = _manager()
        m.note_measured_charge(TEN_DEC)
        self.assertEqual(_loaded(_saved(m)).measured_since_drive, m.measured_since_drive)


def _snap(second, soc, record_start, record_end, odometer=7950.0):
    return CSnap(ts=_iso(second), soc_pct=soc, pack_energy_kwh=None, odometer_km=odometer,
                 range_km=None, record_start=record_start, record_end=record_end)


class WholeChargeTests(unittest.TestCase):
    """An AC charge polled every 5 minutes: 3.22 kW at the battery, 3.46 kW in."""

    PREVIOUS = (START - 90000, START - 86000)

    def _run(self, input_kw=3.46):
        m = _manager()

        def note(second, charging, soc, start, end, power, power_in):
            return m.note_charge_state(
                charging, _snap(second, soc, start, end), capacity_kwh=74.3,
                now_iso=_iso(second), is_plugged_in=True,
                power_kw=power, input_power_kw=power_in,
            )

        note(-60, False, 49.4, *self.PREVIOUS, 0.0, 0.0)
        for second in range(0, 3601, 300):
            note(second, True, 49.4 + second / 1000, START, self.PREVIOUS[1], 3.22, input_kw)
        charge, _ = note(3700, False, 53.0, START, START + 3600, 0.0, 0.0)
        return charge, m

    def test_both_figures_are_kept(self):
        charge, _m = self._run()
        self.assertAlmostEqual(charge["energy_measured_kWh"], 3.22, places=3)
        self.assertAlmostEqual(charge["energy_input_measured_kWh"], 3.46, places=3)
        self.assertEqual(charge["energy_input_measured_samples"], 13)

    def test_the_total_uses_the_charger_input(self):
        _charge_, m = self._run()
        self.assertAlmostEqual(m.measured_since_drive["kWh"], 3.46, places=3)
        self.assertEqual(m.measured_since_drive["sources"], ["charger_input"])

    def test_a_dc_charge_uses_the_battery(self):
        # The on-board charger isn't used on DC: its input reads 0.
        charge, m = self._run(input_kw=0.0)
        self.assertNotIn("energy_input_measured_kWh", charge)
        self.assertAlmostEqual(m.measured_since_drive["kWh"], 3.22, places=3)
        self.assertEqual(m.measured_since_drive["sources"], ["battery"])

    def test_a_car_without_input_scales_uses_the_battery(self):
        charge, m = self._run(input_kw=None)
        self.assertNotIn("energy_input_measured_kWh", charge)
        self.assertEqual(m.measured_since_drive["sources"], ["battery"])

    def test_the_estimate_is_unchanged(self):
        charge, _m = self._run()
        self.assertEqual(charge["method"], "soc")
        self.assertEqual(charge["energy_added_kWh"], round(3.6 / 100 * 74.3, 3))

    def test_nothing_is_left_over(self):
        _charge_, m = self._run()
        self.assertIsNone(m.open_charge_input_power)

    def test_an_open_charge_survives_a_restart(self):
        m = _manager()
        for second in (0, 300):
            m.note_charge_state(
                True, _snap(second, 50.0, START, self.PREVIOUS[1]), capacity_kwh=74.3,
                now_iso=_iso(second), is_plugged_in=True, power_kw=3.22, input_power_kw=3.46,
            )
        saved = {}

        class _Store:
            async def async_save(self, data):
                saved.update(data)

        m._store = _Store()
        asyncio.run(m.async_save())
        self.assertEqual(saved["open_charge_input_power"]["samples"], 2)


class AttributeTests(unittest.TestCase):
    def test_each_charges_charger_input_figures_reach_the_estimate(self):
        for key in ("energy_input_measured_kWh", "energy_input_measured_estimated_kWh",
                    "energy_input_measured_samples", "energy_input_measured_max_gap_s",
                    "energy_input_measured_unseen_s"):
            self.assertIn(key, SENSOR.SAICMGLastChargeEnergySensor._CHARGE_ATTR_KEYS)


class ChargerInputPowerTests(unittest.TestCase):
    def setUp(self):
        import test_setup_and_config_flow  # noqa: F401 - loads the stubbed package

        self.cls = sys.modules["mg_saic.coordinator"].SAICMGDataUpdateCoordinator

    def _coordinator(self, volts=2.0, amps=0.2):
        c = self.cls.__new__(self.cls)
        c.obc_input_voltage_factor = volts
        c.obc_input_current_factor = amps
        return c

    def test_the_same_sum_as_the_charger_input_power_sensor(self):
        # 115 x 2 = 230 V, 75 x 0.2 = 15 A.
        chrg = NS(onBdChrgrAltrCrntInptVol=115, onBdChrgrAltrCrntInptCrnt=75)
        self.assertEqual(self._coordinator()._charger_input_power_kw(chrg), 3.45)

    def test_three_phase(self):
        # An MG4 (#494): 404 V between phases, 9.0 A per phase.
        for status, power in ((1, 6.298), (10, 3.636), (13, 3.636)):
            chrg = NS(onBdChrgrAltrCrntInptVol=202, onBdChrgrAltrCrntInptCrnt=45,
                      bmsChrgSts=status)
            self.assertEqual(self._coordinator()._charger_input_power_kw(chrg), power)

    def test_none_without_the_cars_scales(self):
        chrg = NS(onBdChrgrAltrCrntInptVol=115, onBdChrgrAltrCrntInptCrnt=75)
        self.assertIsNone(self._coordinator(volts=None)._charger_input_power_kw(chrg))
        self.assertIsNone(self._coordinator(amps=None)._charger_input_power_kw(chrg))

    def test_missing_or_no_value(self):
        c = self._coordinator()
        self.assertIsNone(c._charger_input_power_kw(None))
        self.assertIsNone(c._charger_input_power_kw(NS()))
        self.assertIsNone(c._charger_input_power_kw(
            NS(onBdChrgrAltrCrntInptVol=-128, onBdChrgrAltrCrntInptCrnt=75)))

    def test_handed_to_the_tracker(self):
        c = self._coordinator()
        c.vin = "VIN"
        c.trip_stats = MagicMock()
        c.trip_stats.note_charge_state.return_value = (None, False)
        c._charge_snapshot = MagicMock(return_value="snapshot")
        c.resolve_battery_capacity_for = MagicMock(return_value=(74.3, "profile"))
        c._schedule_trip_save = MagicMock()
        charging = NS(
            chrgMgmtData=NS(bmsChrgSts=1, bmsPackCrnt=19900, bmsPackVol=1724,
                            onBdChrgrAltrCrntInptVol=115, onBdChrgrAltrCrntInptCrnt=75),
            rvsChargeStatus=NS(chargingGunState=1, chargingDuration=60),
        )
        self.cls._update_charge_state(c, NS(), charging)
        self.assertEqual(c.trip_stats.note_charge_state.call_args.kwargs["input_power_kw"], 3.45)


def _sensor(manager):
    coordinator = NS(
        vin_info=NS(vin="VIN1", brandName="MG", modelName="MGS6 EV"),
        trip_stats=manager,
    )
    return SENSOR.SAICMGMeasuredChargeEnergySensor(coordinator, NS(entry_id="e1"))


class SensorTests(unittest.TestCase):
    def test_the_entity(self):
        sensor = _sensor(_manager())
        self.assertEqual(sensor._attr_translation_key, "last_charge_energy_measured")
        self.assertEqual(str(sensor._attr_device_class).split(".")[-1].lower(), "energy")
        # The same unit and class as Last Charge Energy (Estimated).
        estimate = SENSOR.SAICMGLastChargeEnergySensor(
            NS(vin_info=NS(vin="VIN1", brandName="MG", modelName="MGS6 EV")), NS(entry_id="e1")
        )
        self.assertEqual(sensor._attr_native_unit_of_measurement, estimate._attr_native_unit_of_measurement)
        self.assertEqual(sensor._attr_device_class, estimate._attr_device_class)
        self.assertIsNone(sensor._attr_state_class)
        self.assertTrue(sensor._attr_unique_id.endswith("_VIN1_last_charge_energy_measured"))

    def test_nothing_before_a_charge(self):
        sensor = _sensor(_manager())
        self.assertIsNone(sensor.native_value)
        self.assertIsNone(sensor.extra_state_attributes)

    def test_value_and_attributes(self):
        m = _manager()
        m.note_measured_charge(TEN_DEC)
        sensor = _sensor(m)
        self.assertEqual(sensor.native_value, 20.69)
        self.assertEqual(sensor.extra_state_attributes, {
            "charges": 1,
            "measured_at": "charger_input",
            "last_charge_end": "2026-12-11T00:30:04+00:00",
        })

    def test_unknown_when_not_measured(self):
        m = _manager()
        m.note_measured_charge(_charge(battery={"kWh": 3.0, "unseen_s": 4000}))
        sensor = _sensor(m)
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.extra_state_attributes["not_measured"], "gap_over_an_hour")

    def test_mixed(self):
        m = _manager()
        m.note_measured_charge(_charge(charger={"kWh": 6.5}))
        m.note_measured_charge(_charge(battery={"kWh": 3.0}))
        self.assertEqual(_sensor(m).extra_state_attributes["measured_at"], "mixed")


class SpritmonitorTests(unittest.TestCase):
    """What the Spritmonitor charging log sees: it opens a charge when the
    car's figure changes and takes the figure when the car drives off, if it
    changed from when the charge opened (its charging.py, PR #42)."""

    def test_one_value_per_stay_held_until_the_next(self):
        m = _manager()
        sensor = _sensor(m)
        seen = []
        for kwh, odometer in ((6.5, 7950.0), (4.25, 7950.0), (9.0, 7990.0)):
            m.note_measured_charge(_charge(charger={"kWh": kwh}, odometer=odometer))
            seen.append(sensor.native_value)
        # Parked: 6.5, then 10.75 for the night. After the drive: 9.0.
        self.assertEqual(seen, [6.5, 10.75, 9.0])


class OptionTests(unittest.TestCase):
    def test_off_by_default_in_configure(self):
        source = (PKG / "config_flow.py").read_text()
        self.assertIn(
            "CONF_MEASURED_CHARGE_ENERGY,\n                    default=self.options.get(CONF_MEASURED_CHARGE_ENERGY, False),",
            source,
        )

    def test_only_created_when_ticked(self):
        source = (PKG / "sensor.py").read_text()
        self.assertIn(
            'if getattr(coordinator, "measured_charge_energy_sensor", False):\n'
            "                    sensors.append(SAICMGMeasuredChargeEnergySensor(coordinator, entry))",
            source,
        )

    def test_changing_it_reloads(self):
        source = (PKG / "__init__.py").read_text()
        self.assertIn('"measured_charge_energy_sensor",\n)', source)

    def test_text_in_every_language(self):
        for path in sorted((PKG / "translations").glob("*.json")):
            data = json.loads(path.read_text())
            init = data["options"]["step"]["init"]
            self.assertIn("measured_charge_energy_sensor", init["data"], path.name)
            self.assertIn("Spritmonitor", init["data_description"]["measured_charge_energy_sensor"], path.name)
            sensor = data["entity"]["sensor"]["last_charge_energy_measured"]
            self.assertEqual(set(sensor["state_attributes"]["measured_at"]["state"]),
                             {"charger_input", "battery", "mixed"}, path.name)
            self.assertEqual(set(sensor["state_attributes"]["not_measured"]["state"]),
                             {"gap_over_an_hour", "mostly_estimated", "not_measured"}, path.name)

    def test_the_estimate_says_so(self):
        names = {
            path.stem: json.loads(path.read_text())["entity"]["sensor"]["last_charge_energy"]["name"]
            for path in (PKG / "translations").glob("*.json")
        }
        self.assertEqual(names["en"], "Last Charge Energy (Estimated)")
        for lang, name in names.items():
            self.assertTrue(name.endswith(")"), lang)


if __name__ == "__main__":
    unittest.main()
