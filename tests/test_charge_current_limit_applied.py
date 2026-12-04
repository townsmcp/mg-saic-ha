"""The car's reply to a charging current limit is checked (#533).

A Marvel R (EP21) has no charging current setting: setting 8A was accepted
by the cloud, but the reply came back with bmsAltngChrgCrntDspCmd 0, the car
kept charging at 16 A, and the integration said "set successfully". Cars
with the setting carry the new limit straight back (an MG4 setting Max came
back with 4, #137).
"""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import test_setup_and_config_flow  # noqa: F401 - stubs Home Assistant and voluptuous
from test_command_error_classification import API, CONST, _client, _run

Option = CONST.ChargeCurrentLimitOption
SOC_100 = object()


def _reply(reported):
    # The Marvel R's reply, 22:39:48 on 28 Nov 2026 (#533).
    return NS(
        bmsAltngChrgCrntResp=0, bmsPackCrnt=19462, bmsChrgTrgtSOCResp=0,
        rvcReqSts=3, bmsOnBdChrgTrgtSOCDspCmd=7,
        bmsAltngChrgCrntDspCmd=reported, bmsEstdElecRng=301,
    )


class ChargeCurrentLimitAppliedTests(unittest.TestCase):
    def _set(self, option, reply):
        client = _client()
        client._make_api_call = AsyncMock(return_value=reply)
        return _run(client.set_current_limit("VIN1", SOC_100, option))

    def test_marvel_r_reply_is_not_success(self):
        with self.assertRaises(API.ChargeCurrentLimitNotAppliedError) as caught:
            self._set(Option.C_8A, _reply(0))
        self.assertEqual(caught.exception.requested, "8A")
        self.assertEqual(caught.exception.reported, "0A (Ignore)")
        self.assertIn("didn't apply it", str(caught.exception))

    def test_a_car_that_applies_it(self):
        reply = _reply(2)
        self.assertIs(self._set(Option.C_8A, reply), reply)

    def test_mgs6_replies(self):
        # An MGS6, 28 Nov 2026 23:03 and 23:04: the new limit came straight
        # back, with bmsAltngChrgCrntResp 1 and rvcReqSts 2 (the Marvel R
        # got 0 and 3).
        for option, code in ((Option.C_16A, 3), (Option.C_MAX, 4)):
            with self.subTest(option=option):
                reply = NS(
                    bmsAltngChrgCrntDspCmd=code, bmsAltngChrgCrntResp=1,
                    bmsChrgTrgtSOCResp=1, bmsEstdElecRng=513,
                    bmsOnBdChrgTrgtSOCDspCmd=5, bmsPackCrnt=20000,
                    imcuDschrgTrgtSOCDspCmd=0, imcuDschrgTrgtSOCResp=0, rvcReqSts=2,
                )
                self.assertIs(self._set(option, reply), reply)

    def test_mg4_max_reply_from_137(self):
        reply = _reply(4)
        self.assertIs(self._set(Option.C_MAX, reply), reply)

    def test_a_different_limit_is_named(self):
        with self.assertRaises(API.ChargeCurrentLimitNotAppliedError) as caught:
            self._set(Option.C_6A, _reply(4))
        self.assertEqual(caught.exception.reported, "Max")

    def test_no_limit_in_the_reply_is_not_judged(self):
        for reply in (None, NS(), _reply(None)):
            with self.subTest(reply=reply):
                self.assertIs(self._set(Option.C_16A, reply), reply)


class MarvelRProfileTests(unittest.TestCase):
    def test_current_limit_off_for_ep21(self):
        self.assertIs(
            CONST.VEHICLE_PROFILES["EP21"]["supports_charging_current_limit"], False
        )

    def test_target_soc_still_on_for_ep21(self):
        self.assertIs(CONST.VEHICLE_PROFILES["EP21"]["supports_target_soc"], True)


if __name__ == "__main__":
    unittest.main()
