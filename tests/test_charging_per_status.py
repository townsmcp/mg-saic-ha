"""Mid-charge, with the charging request failing (#520).

@paulfcarney-ship-it's HS PHEV, 27 Nov 2026 (UTC), Quiet Charging 18:00-07:00
(off from 07:00), charging and default intervals both 15 minutes:

    07:01-07:46  charging data answers: Charging (AC), 4.00 A, 405.25 V,
                 177 min left; status charging flag 1
    08:02-10:31  every charging request gets return code 4 until the 20 s
                 limit; the status answers every poll, flag 1, SOC 75% -> 97%
    10:46        status flag 0 at 100%; charging data still missing

Charging Status kept "Charging (AC)" and the live figures their 07:46
values all morning, and from 08:12 the interval dropped to the idle one
("No recent activity").
"""

import sys
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as NS
import unittest.mock
from unittest.mock import MagicMock

import test_setup_and_config_flow  # noqa: F401 - loads the stubbed mg_saic package
from test_erac_fallback import SENSOR
from test_data_refresh_sensor import BINARY
from test_charging_controls_dropout import MODS

COORD_MOD = sys.modules["mg_saic.coordinator"]
COORD_CLS = COORD_MOD.SAICMGDataUpdateCoordinator
LOGIC = sys.modules["mg_saic.logic"]
TRIP = sys.modules["mg_saic.trip_stats"]

ENTRY = NS(entry_id="entry1")


def _status(flag, soc):
    return NS(basicVehicleStatus=NS(extendedData1=soc, extendedData2=flag, powerMode=0))


def _charging_0746():
    # 4.00 A at 405.25 V: 1.62 kW, 177 minutes left.
    return NS(
        chrgMgmtData=NS(
            bmsChrgSts=1, bmsPackCrnt=19920, bmsPackVol=1621, chrgngRmnngTime=177,
            chrgngRmnngTimeV=0, bmsPackSOCDsp=732, bmsOnBdChrgTrgtSOCDspCmd=0,
            bmsEstdElecRng=118,
        ),
        rvsChargeStatus=NS(chargingGunState=1, chrgngAddedElecRng=0, chargingType=6),
    )


def _coordinator(trusted=True):
    c = COORD_CLS.__new__(COORD_CLS)
    c.vin = "TESTVIN"
    c.is_charging = False
    c.data = {"status": None, "charging": None}
    c.vin_info = NS(vin="VIN1", brandName="MG", modelName="HS")
    c.last_update_success = True
    c.charging_capacity_correction = None
    c._charging_flag_seen = trusted
    return c


class LogicTests(unittest.TestCase):
    def test_only_a_trusted_flag_of_1(self):
        self.assertTrue(LOGIC.status_says_charging(_status(1, 75), flag_trusted=True))
        self.assertFalse(LOGIC.status_says_charging(_status(1, 75), flag_trusted=False))
        self.assertFalse(LOGIC.status_says_charging(_status(0, 100), flag_trusted=True))
        self.assertFalse(LOGIC.status_says_charging(_status(None, 75), flag_trusted=True))
        self.assertFalse(LOGIC.status_says_charging(None, flag_trusted=True))


class CoordinatorPropertyTests(unittest.TestCase):
    def test_pauls_morning(self):
        c = _coordinator()
        c.data = {"status": _status(1, 75), "charging": None}
        self.assertTrue(c.charging_per_status)
        self.assertFalse(c.charging_stopped_per_status)

    def test_the_end_of_the_charge_is_the_other_way(self):
        c = _coordinator()
        c.data = {"status": _status(0, 100), "charging": None}
        self.assertFalse(c.charging_per_status)
        self.assertTrue(c.charging_stopped_per_status)

    def test_not_while_the_charging_data_answers(self):
        c = _coordinator()
        c.data = {"status": _status(1, 73), "charging": _charging_0746()}
        self.assertFalse(c.charging_per_status)

    def test_not_on_a_car_whose_flag_was_never_seen(self):
        c = _coordinator(trusted=False)
        c.data = {"status": _status(1, 75), "charging": None}
        self.assertFalse(c.charging_per_status)

    def test_not_on_the_india_backend(self):
        c = _coordinator()
        c.data = {"status": _status(1, 75), "charging": None}
        with unittest.mock.patch.object(COORD_MOD, "is_india_backend", lambda _client: True):
            self.assertFalse(c.charging_per_status)


class FlagKeptAcrossRestartsTests(unittest.TestCase):
    def test_learning_it_is_saved(self):
        c = _coordinator(trusted=False)
        c.is_charging = True
        c.trip_stats = NS(charging_flag_seen=False)
        c._schedule_trip_save = MagicMock()
        c._note_charging_flag(_status(1, 67), _charging_0746())
        self.assertTrue(c._charging_flag_seen)
        self.assertTrue(c.trip_stats.charging_flag_seen)
        c._schedule_trip_save.assert_called_once()

        # Already known: no more saves.
        c._note_charging_flag(_status(1, 69), _charging_0746())
        c._schedule_trip_save.assert_called_once()

    def test_the_store_keeps_it(self):
        manager = TRIP.TripStatsManager.__new__(TRIP.TripStatsManager)
        manager.charging_flag_seen = False
        source = Path(TRIP.__file__).read_text()
        self.assertIn('"charging_flag_seen": self.charging_flag_seen is True', source)
        self.assertIn('data.get("charging_flag_seen") is True', source)

    def test_setup_restores_it(self):
        source = Path(COORD_MOD.__file__).read_text()
        block = source.split("await self.trip_stats.async_load()", 1)[1][:200]
        self.assertIn('charging_flag_seen", False) is True', block)
        self.assertIn("self._charging_flag_seen = True", block)


class SensorTests(unittest.TestCase):
    def setUp(self):
        self.c = c = _coordinator()
        self.sensors = {
            "power": SENSOR.SAICMGChargingPowerSensor(
                c, ENTRY, "Charging Power", None, None, None, None
            ),
            "current": SENSOR.SAICMGChargingCurrentSensor(
                c, ENTRY, "Charging Current", "bmsPackCrnt", None, None, None, None, 0.05
            ),
            "voltage": SENSOR.SAICMGChargingSensor(
                c, ENTRY, "Charging Voltage", "bmsPackVol", None, None, None, None, 0.25
            ),
            "remaining": SENSOR.SAICMGChargingSensor(
                c, ENTRY, "Remaining Charging Time", "chrgngRmnngTime",
                None, None, None, None, 1.0
            ),
            "status": SENSOR.SAICMGChargingSensor(
                c, ENTRY, "Charging Status", "bmsChrgSts", None, None, None, None, 1.0
            ),
        }
        self.added_range = SENSOR.SAICMGChargingSensor(
            c, ENTRY, "Added Electric Range", "chrgngAddedElecRng",
            None, None, None, "rvsChargeStatus", 0.1,
        )

    def _read(self):
        return {name: s.native_value for name, s in self.sensors.items()}

    def test_pauls_morning(self):
        self.c.data = {"status": _status(1, 73), "charging": _charging_0746()}
        at_0746 = self._read()
        self.assertEqual(at_0746["status"], "Charging (AC)")
        self.assertEqual(at_0746["current"], 4.0)
        self.assertEqual(at_0746["voltage"], 405.25)
        self.assertEqual(at_0746["power"], 1.62)

        # 08:02 to 10:31: code 4 on every charging request, flag 1.
        self.c.data = {"status": _status(1, 75), "charging": None}
        self.assertEqual(
            self._read(),
            {"power": None, "current": None, "voltage": None, "remaining": None,
             "status": "Charging"},
        )

        # 10:46: full, flag 0, still no charging data.
        self.c.data = {"status": _status(0, 100), "charging": None}
        self.assertEqual(
            self._read(),
            {"power": 0, "current": 0, "voltage": 0, "remaining": 0,
             "status": "Not Charging"},
        )

    def test_the_figures_come_back_with_the_charging_data(self):
        self.c.data = {"status": _status(1, 73), "charging": _charging_0746()}
        at_0746 = self._read()
        self.c.data = {"status": _status(1, 75), "charging": None}
        self._read()
        self.c.data = {"status": _status(1, 77), "charging": _charging_0746()}
        self.assertEqual(self._read(), at_0746)

    def test_not_a_live_figure_keeps_its_value(self):
        self.c.data = {"status": _status(1, 73), "charging": _charging_0746()}
        before = self.added_range.native_value
        self.c.data = {"status": _status(1, 75), "charging": None}
        self.assertEqual(self.added_range.native_value, before)

    def test_power_and_current_say_nothing_is_held(self):
        self.c.data = {"status": _status(1, 73), "charging": _charging_0746()}
        self._read()
        self.c.data = {"status": _status(1, 75), "charging": None}
        self._read()
        self.assertIsNone(self.sensors["power"].extra_state_attributes)
        self.assertIsNone(self.sensors["current"].extra_state_attributes)

    def test_without_the_flag_confirmed_the_figures_are_held(self):
        self.c._charging_flag_seen = False
        self.c.data = {"status": _status(1, 73), "charging": _charging_0746()}
        before = self._read()
        self.c.data = {"status": _status(1, 75), "charging": None}
        self.assertEqual(self._read(), before)


class CompletionTimeTests(unittest.TestCase):
    def test_unknown_while_charging_per_status(self):
        c = _coordinator()
        c.data = {"status": _status(1, 75), "charging": None}
        sensor = SENSOR.SAICMGChargingCompletionTimeSensor.__new__(
            SENSOR.SAICMGChargingCompletionTimeSensor
        )
        sensor.coordinator = c
        sensor._last_valid_value = "an old time"
        sensor._source = "car"
        sensor._charging = False
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.extra_state_attributes, {"charging": True, "source": "unknown"})
        # The old value is kept for when the charging data answers again.
        self.assertEqual(sensor._last_valid_value, "an old time")


class GunAndSwitchTests(unittest.TestCase):
    def _gun(self, c):
        return BINARY.SAICMGChargingBinarySensor(
            c, ENTRY, "Charging Gun State", "chargingGunState", None, None,
            "rvsChargeStatus", "charging",
        )

    def test_gun_in_while_charging_per_status(self):
        c = _coordinator()
        gun = self._gun(c)
        gun._last_valid_state = False  # unplugged the day before
        c.data = {"status": _status(1, 75), "charging": None}
        self.assertIs(gun.is_on, True)

    def test_gun_held_when_the_status_cannot_say(self):
        c = _coordinator(trusted=False)
        gun = self._gun(c)
        gun._last_valid_state = False
        c.data = {"status": _status(1, 75), "charging": None}
        self.assertIs(gun.is_on, False)

    def _switch(self, c):
        cls = MODS["switch"].SAICMGChargingSwitch
        switch = cls.__new__(cls)
        switch.coordinator = c
        return switch

    def test_charging_switch_on(self):
        c = _coordinator()
        c.data = {"status": _status(1, 75), "charging": None}
        self.assertIs(self._switch(c).is_on, True)

    def test_charging_switch_unknown_when_the_status_cannot_say(self):
        c = _coordinator(trusted=False)
        c.data = {"status": _status(1, 75), "charging": None}
        self.assertIsNone(self._switch(c).is_on)


class IntervalTests(unittest.TestCase):
    """08:12 onwards: "No recent activity. Using default update interval."."""

    def _coordinator(self, per_status):
        c = _coordinator()
        c._action_interval_active = False
        c.holiday_mode = False
        c.holiday_update_interval = None
        c.is_powered_on = False
        c.is_dc_charging = False
        c.is_v2x_discharging = False
        c.is_v2l_adapter = False
        c.last_powered_off_time = None
        c.last_vehicle_activity = None
        c.default_update_interval = timedelta(minutes=60)
        c.powered_update_interval = timedelta(minutes=1)
        c.charging_update_interval = timedelta(minutes=10)
        c.dc_charging_update_interval = timedelta(minutes=5)
        c.v2x_discharging_update_interval = None
        c.v2l_adapter_update_interval = None
        c.grace_period_update_interval = timedelta(minutes=3)
        c.after_shutdown_update_interval = timedelta(minutes=2)
        c.update_interval = timedelta(minutes=60)
        c.quiet_hours = False
        c.live_polling = True
        c._schedule_refresh = MagicMock()
        c._charging_per_status_now = per_status
        return c

    def _adjust(self, c):
        with unittest.mock.patch.object(COORD_CLS, "holiday_fully_quiet_active", False):
            c._adjust_update_interval()

    def test_polled_as_charging(self):
        c = self._coordinator(True)
        self._adjust(c)
        self.assertEqual(c.update_interval, timedelta(minutes=10))

    def test_otherwise_idle_as_before(self):
        c = self._coordinator(False)
        self._adjust(c)
        self.assertEqual(c.update_interval, timedelta(minutes=60))

    def test_update_state_works_it_out_each_poll(self):
        source = Path(COORD_MOD.__file__).read_text()
        block = source.split("def _update_state(self, data):", 1)[1]
        block = block.split("\n    def ", 1)[0]
        self.assertIn("self._charging_per_status_now = (", block)
        self.assertIn("not india", block.split("self._charging_per_status_now = (", 1)[1][:80])


if __name__ == "__main__":
    unittest.main()
