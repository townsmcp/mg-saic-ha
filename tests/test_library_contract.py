"""What the integration now relies on mg-saic-client (0.9.5+) for.

Per-seat heated seats, the heated steering wheel, the door windows and
message times used to be
built or worked around inside the integration. They now come from the
library, so these tests check both sides of the hand-over:

- the integration calls the library the right way (in this process, where
  the shared harness stubs the library);
- the real pinned library does what the integration expects (in a clean
  subprocess, skipped if the installed library isn't the pinned version).
"""

import asyncio
import enum
import json
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import test_setup_and_config_flow  # noqa: F401 - loads the stubbed mg_saic package

API = sys.modules["mg_saic.api"]
REPO_ROOT = Path(__file__).resolve().parent.parent
PINNED = next(
    r
    for r in json.loads(
        (REPO_ROOT / "custom_components/mg_saic/manifest.json").read_text()
    )["requirements"]
    if r.startswith("mg-saic-client")
)


class _DoorWindowsAction(enum.Enum):  # the library's values, for the stub
    CLOSE = 0
    VENTILATE = 1
    OPEN = 2


class _HeatedSeat(enum.Enum):  # the library's names, for the stub
    FRONT_LEFT = 17
    FRONT_RIGHT = 18
    REAR_LEFT = 25
    REAR_RIGHT = 26


def _client():
    client = API.SAICMGAPIClient("user@example.com", "hunter2")
    client.saic_api = MagicMock(is_logged_in=True)
    return client


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class HeatedSeatTests(unittest.TestCase):
    def setUp(self):
        climate = types.ModuleType("saic_ismart_client_ng.api.vehicle.climate")
        climate.HeatedSeat = _HeatedSeat
        self._modules = patch.dict(
            sys.modules, {"saic_ismart_client_ng.api.vehicle.climate": climate}
        )
        self._modules.start()
        self.addCleanup(self._modules.stop)

    def test_each_seat_goes_through_the_library(self):
        for seat, expected, level in (
            ("front_left", _HeatedSeat.FRONT_LEFT, 2),
            ("front_right", _HeatedSeat.FRONT_RIGHT, 1),
            ("rear_left", _HeatedSeat.REAR_LEFT, 3),
            ("rear_right", _HeatedSeat.REAR_RIGHT, 0),
        ):
            client = _client()
            client.saic_api.control_heated_seat = AsyncMock()
            _run(client.control_heated_seat("VIN1", seat, level))
            client.saic_api.control_heated_seat.assert_awaited_once_with(
                "VIN1", seat=expected, level=level
            )

    def test_unknown_seat_sends_nothing(self):
        client = _client()
        client.saic_api.control_heated_seat = AsyncMock()
        with self.assertRaises(ValueError):
            _run(client.control_heated_seat("VIN1", "middle_rear", 1))
        client.saic_api.control_heated_seat.assert_not_awaited()


class SteeringWheelTests(unittest.TestCase):
    def test_on_and_off_go_through_the_library(self):
        for enable in (True, False):
            client = _client()
            client.saic_api.control_heated_steering_wheel = AsyncMock()
            _run(client.control_steering_wheel_heat("VIN1", enable))
            client.saic_api.control_heated_steering_wheel.assert_awaited_once_with(
                "VIN1", enable=enable
            )


class DoorWindowsTests(unittest.TestCase):
    def setUp(self):
        windows = types.ModuleType("saic_ismart_client_ng.api.vehicle.windows")
        windows.DoorWindowsAction = _DoorWindowsAction
        self._modules = patch.dict(
            sys.modules, {"saic_ismart_client_ng.api.vehicle.windows": windows}
        )
        self._modules.start()
        self.addCleanup(self._modules.stop)

    def test_each_action_maps_to_the_library_value(self):
        for action, expected in (
            ("close", _DoorWindowsAction.CLOSE),
            ("ventilate", _DoorWindowsAction.VENTILATE),
            ("open", _DoorWindowsAction.OPEN),
            ("OPEN", _DoorWindowsAction.OPEN),
        ):
            client = _client()
            client.saic_api.control_door_windows = AsyncMock()
            _run(client.control_windows("VIN1", action))
            client.saic_api.control_door_windows.assert_awaited_once_with(
                "VIN1", action=expected
            )

    def test_unknown_action_sends_nothing(self):
        client = _client()
        client.saic_api.control_door_windows = AsyncMock()
        with self.assertRaises(ValueError):
            _run(client.control_windows("VIN1", "half"))
        client.saic_api.control_door_windows.assert_not_awaited()


_REAL_LIBRARY = """
import asyncio, base64, datetime, json
from importlib.metadata import version
from saic_ismart_client_ng import SaicApi
from saic_ismart_client_ng.api.message.schema import MessageEntity
from saic_ismart_client_ng.api.vehicle.climate import HeatedSeat, REAR_HEATED_SEAT_ON_LEVEL
from saic_ismart_client_ng.api.vehicle.schema import BasicVehicleStatus
from saic_ismart_client_ng.api.vehicle.windows import DoorWindowsAction
from saic_ismart_client_ng.model import SaicApiConfiguration
from saic_ismart_client_ng.push_binding import push_device_id_suffix

api = SaicApi(SaicApiConfiguration(username="offline@example.com", password="x"))
sent = []
async def capture(body, vin):
    sent.append([body.rvcReqType,
                 [[p.paramId, list(base64.b64decode(p.paramValue))] for p in body.rvcParams]])
api.send_vehicle_control_command = capture
asyncio.run(api.control_heated_steering_wheel("OFFLINE0000000000", enable=True))
asyncio.run(api.control_heated_steering_wheel("OFFLINE0000000000", enable=False))
for action in ("CLOSE", "VENTILATE", "OPEN"):
    asyncio.run(api.control_door_windows(
        "OFFLINE0000000000", action=DoorWindowsAction[action]))

for seat, level in (("FRONT_LEFT", 2), ("FRONT_RIGHT", 1),
                    ("REAR_LEFT", REAR_HEATED_SEAT_ON_LEVEL), ("REAR_RIGHT", 0)):
    asyncio.run(api.control_heated_seat(
        "OFFLINE0000000000", seat=HeatedSeat[seat], level=level))

dated = MessageEntity(messageTime="2026-09-25 18:57:38", createTime=1790359058000)
undated = MessageEntity()
push_regions = {}
for code in ("eu", "au", "br", "il", "use", "tr", "th", "cn", "gcc", "za", "id"):
    try:  # needs protobuf, which the integration's manifest brings in
        from saic_ismart_client_ng.push import push_app_for
        app = push_app_for(code, "459771")
        found = [app.package, app.device_suffix]
    except ImportError:
        found = [None, None]
    push_regions[code] = [*found, push_device_id_suffix(None, code, "459771")]

logins = {}
async def capture_login(method, path, *, form_body, out_type, headers):
    logins[code] = [form_body, headers["Authorization"]]
    return out_type(access_token="t", expires_in=3600)
for code in ("th", "tr", "eu"):  # built the way the integration does
    phone = SaicApi(SaicApiConfiguration(
        username="812345678", password="Test12345", region=code,
        base_uri=f"https://gateway-mg-{code}.soimt.com/api.app/v1/",
        tenant_id="459771", phone_country_code="66", username_is_email=False))
    phone.execute_api_call = capture_login
    asyncio.run(phone.login())

print(json.dumps({
    "logins": logins,
    "version": version("mg-saic-client"),
    "sent": sent,
    "actions": {a.name: a.value for a in DoorWindowsAction},
    "dated": [str(dated.message_time_or_none), str(dated.create_time_utc)],
    "undated": [undated.message_time_or_none, undated.create_time_utc],
    "seat_names": [s.name for s in HeatedSeat],
    "status_fields": sorted(BasicVehicleStatus.__dataclass_fields__),
    "push_regions": push_regions,
}))
"""


class RealLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(
            [sys.executable, "-c", _REAL_LIBRARY],
            capture_output=True, text=True, timeout=60,
        )
        cls.out = json.loads(result.stdout) if result.returncode == 0 else None
        cls.err = result.stderr

    def setUp(self):
        if self.out is None:
            if "No module named 'saic_ismart_client_ng'" in self.err:
                self.skipTest("mg-saic-client not installed")
            self.fail(f"library check failed (older than 0.9.5?):\n{self.err}")
        if f"mg-saic-client=={self.out['version']}" != PINNED:
            self.skipTest(f"installed {self.out['version']}, manifest pins {PINNED}")

    # mg-saic-client 0.12.0 (in line with upstream 0.16.2) ends these commands
    # with the end-of-parameters marker (255) like the other control
    # commands. The app sends them without it; both were tested on an MGS6
    # and both work (upstream #57).
    END = [255, [0, 0, 0, 0]]

    def test_steering_wheel_command_matches_the_app(self):
        # Type 8, param 24, as the integration used to build itself, plus the end marker.
        self.assertEqual(self.out["sent"][0], ["8", [[24, [1]], self.END]])
        self.assertEqual(self.out["sent"][1], ["8", [[24, [0]], self.END]])

    def test_door_window_commands_match_the_app(self):
        for sent, value in zip(self.out["sent"][2:], (0, 1, 2)):
            self.assertEqual(
                sent,
                ["3", [[8, [0]], [9, [1]], [10, [1]], [11, [1]], [12, [1]], [13, [value]]]],
            )
        self.assertEqual(self.out["actions"], {"CLOSE": 0, "VENTILATE": 1, "OPEN": 2})

    def test_heated_seat_commands_match_the_app(self):
        # One parameter per seat, as the integration used to build itself, plus the end marker.
        self.assertEqual(
            self.out["sent"][5:9],
            [
                ["5", [[17, [2]], self.END]],
                ["5", [[18, [1]], self.END]],
                ["5", [[25, [3]], self.END]],
                ["5", [[26, [0]], self.END]],
            ],
        )

    def test_integration_seat_keys_match_the_library(self):
        # api.control_heated_seat looks seats up by name ("rear_left" ->
        # REAR_LEFT), so the names must line up.
        self.assertEqual(
            self.out["seat_names"],
            ["FRONT_LEFT", "FRONT_RIGHT", "REAR_LEFT", "REAR_RIGHT"],
        )

    def test_status_fields_the_integration_reads(self):
        fields = set(self.out["status_fields"])
        for name in (
            "secondRowLeftSeatHeatLevel",
            "secondRowRightSeatHeatLevel",
            "rearLeftOSTyrePressure",
            "rearRightOSTyrePressure",
            "elecRangeStdA",
            "elecRangeStdB",
            "elecRangeDspMode",
        ):
            self.assertIn(name, fields)

    def test_each_region_code_gets_its_own_app(self):
        # The region codes the integration sends (const.REGION_API_CODES).
        # Registering as one app and logging in as another gets no pushes.
        eu = ("com.saicmotor.iov.europe", "europecar")
        expected = {
            "eu": eu,
            "au": ("com.saicmotor.iov.au", "au"),
            "br": ("com.saicmotor.iov.sa", "sacar"),
            "il": ("com.mgismart.israel", "israel"),
            "use": ("com.saicmotor.iov.sa", "sacar"),  # Mexico: LATAM app
            "tr": ("com.mgismart.turkeyapp", "turkey"),
            "th": ("com.saicmotor.ismartthai", "AndroidThaiBom3"),
            "cn": eu,  # the rest aren't known yet
            "gcc": eu,
            "za": eu,
            "id": eu,
        }
        for code, (package, suffix) in expected.items():
            with self.subTest(code):
                got_package, app_suffix, login_suffix = self.out["push_regions"][code]
                self.assertEqual(login_suffix, suffix)
                if got_package is not None:
                    self.assertEqual((got_package, app_suffix), (package, suffix))

    def test_thailand_logs_in_the_way_its_app_does(self):
        # Captured from the Thai app on 24 Dec 2026 with this made-up number
        # and password. Until 2.0.1-beta12 it got the EU app's login, which
        # MG answered with 12010, wrong number or password (#217).
        form, header = self.out["logins"]["th"]
        self.assertEqual(form["username"], "0812345678")
        self.assertEqual(form["password"], "VGVzdDEyMzQ1")
        self.assertEqual((form["loginType"], form["countryCode"]), ("1", "66"))
        self.assertNotIn("language", form)
        self.assertEqual(header, "Basic YXBwOmFwcF9zZWNyZXQ=")

    def test_other_regions_log_in_as_before(self):
        for code in ("eu", "tr"):
            with self.subTest(code):
                form, header = self.out["logins"][code]
                self.assertEqual(form["username"], "812345678")
                self.assertEqual(
                    form["password"], "f988c245b3c789a608b34cd1b7c1b612542dbd09"
                )
                self.assertEqual(form["language"], "EN")
                self.assertEqual(header, "Basic c3dvcmQ6c3dvcmRfc2VjcmV0")

    def test_message_times(self):
        self.assertEqual(
            self.out["dated"],
            ["2026-09-25 18:57:38", "2026-09-25 17:57:38+00:00"],
        )
        # No time means None -- not "now", which made undated messages look new.
        self.assertEqual(self.out["undated"], [None, None])


if __name__ == "__main__":
    unittest.main()
