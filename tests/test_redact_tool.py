"""tools/redact.py: what a shared app capture may and may not still contain.

The first version hid three headers only, so a posted capture still carried
the account's email, password, VIN, GPS position and digital key. On the Thai
app the password is base64, which anyone can turn back.
"""

import base64
import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("redact_tool", ROOT / "tools" / "redact.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

VIN = "LSJWX4095SN000001"
EMAIL = "some.one@example.com"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyIjoiMSJ9.c2lnbmF0dXJl"
FCM = "cXEVNQ7aTAGZwpWVILjR6T:APA91bH__J90zZh5Gv5jISi4HDn"
THAI_HEADER = "Basic dGhhaTp0aGFpX3NlY3JldA=="
USUAL = "Basic c3dvcmQ6c3dvcmRfc2VjcmV0"

CAPTURE = f"""\
[2026-12-23 10:00:00.000Z] ~~ CONNECT tunnel: my-bank.example:443
[2026-12-23 10:00:01.000Z] 
######################################################################
>> [OTHER] GET  https://maps.example/revgeocode?at=51.14,0.87
   Headers: {{'authorization': 'Bearer {JWT}'}}
   Body (40 chars): {{"items":[{{"title":"1 Example Street"
second line of the same body
[2026-12-23 10:00:02.000Z] 
######################################################################
@@ PUSH-REQUEST  POST  https://android.clients.google.com/c2dm/register3
   Headers: {{'authorization': 'AidLogin 123:456'}}
[2026-12-23 10:00:02.500Z]    PushReq Body: len=9
      base64[0:9]: c2VjcmV0cHVzaA==
[2026-12-23 10:00:03.000Z] 
----------------------------------------------------------------------
>> REQUEST  GET  https://gateway-mg-eu.soimt.com/api.app/v1/vehicle/status?vin={'ab' * 32}&vehStatusReqType=2
   Headers: {{'blade-auth': '{JWT}', 'cookie': '_ga=1', 'event-id': '77', 'x-new-header': 'who-knows', 'tenant-id': '459771', 'app-version': 'iOS##3.1.7'}}
[2026-12-23 10:00:04.000Z]    Body (DECRYPTED):
{{
  "vin": "{VIN}",
  "userAccount": "{EMAIL}",
  "userId": 10000000000001,
  "keyValue": "aGb9kLmQ2xYzWvU1",
  "aesKey": "ZxA9sK2lQ8wE4rT6",
  "btMacAddress": "00A1B2C3D4E5",
  "tboxSimNo": "8944000000000000001",
  "settingName": "PIN_{VIN}",
  "latitude": 51145678,
  "longitude": 871234,
  "sunrise": 1795591641,
  "content": "Your car {VIN} was started, account 10000000000001",
  "extra": "{{\\"mobile\\":\\"447700900123\\",\\"seat\\":2}}",
  "fuelRange": 2950,
  "engineStatus": 0,
  "userBirthdayGreeting": 1,
  "nickName": null,
  "tokenType": "bearer"
}}
[2026-12-23 10:00:05.000Z]    Body (encrypted hex, FULL): {'0f' * 400}
"""


def login(password, header=USUAL, suffix="israel"):
    device = FCM.replace(":", "%3A") + "%23%23%23" + suffix
    return (
        ">> REQUEST  POST  https://gateway-mg-th.soimt.com/api.app/v1/oauth/token\n"
        f"   Headers: {{'authorization': '{header}', 'app-brand': 'MG'}}\n"
        "[2026-12-23 10:00:00.000Z]    Body (DECRYPTED REQUEST):\n"
        f"grant_type=password&username={EMAIL.replace('@', '%40')}&password={password}"
        f"&deviceType=1&deviceId={device}&loginType=2&language=en\n"
    )


class RedactToolTests(unittest.TestCase):
    def setUp(self):
        self.out = tool.Redactor().redact(CAPTURE)

    def test_nothing_private_is_left(self):
        for secret in (
            VIN, EMAIL, JWT, "10000000000001", "aGb9kLmQ2xYzWvU1", "ZxA9sK2lQ8wE4rT6",
            "00A1B2C3D4E5", "8944000000000000001", "51145678", "871234", "1795591641",
            "447700900123", "who-knows", "_ga=1", "ab" * 32, "0f" * 60,
        ):  # fmt: skip
            with self.subTest(secret[:20]):
                self.assertNotIn(secret, self.out)

    def test_other_companies_are_removed_down_to_the_name(self):
        for trace in ("my-bank", "maps.example", "Example Street", "second line",
                      "google", "AidLogin", "c2VjcmV0cHVzaA"):
            with self.subTest(trace):
                self.assertNotIn(trace, self.out)

    def test_what_we_need_is_kept(self):
        for wanted in (
            "gateway-mg-eu.soimt.com/api.app/v1/vehicle/status", "vehStatusReqType=2",
            "2026-12-23 10:00:03.000Z", "'event-id': '77'", "'tenant-id': '459771'",
            '"fuelRange": 2950', '"engineStatus": 0', '"userBirthdayGreeting": 1',
            '"nickName": null', '"tokenType": "bearer"', '\\"seat\\":2',
            "[VIN …0001]", "was started",
        ):  # fmt: skip
            with self.subTest(wanted):
                self.assertIn(wanted, self.out)

    def test_the_login_keeps_the_suffix_and_the_password_format(self):
        sha1 = "8a7943787ae329fdaefa8131a1e0eac0dce7750f"
        out = tool.Redactor().redact(login(sha1))
        self.assertIn("deviceId=[REDACTED]###israel&loginType=2", out)
        self.assertIn("password=[REDACTED: SHA-1]", out)
        self.assertIn("deviceType=1", out)
        self.assertIn(USUAL, out)  # the same for every user, already public
        for secret in (sha1, "APA91", "some.one"):
            self.assertNotIn(secret, out)

    def test_a_thai_login(self):
        password = base64.b64encode(b"MyRealPassword1").decode()
        for sent in (password, password.replace("=", "%3D")):
            redactor = tool.Redactor()
            out = redactor.redact(login(sent, THAI_HEADER, "thai"))
            self.assertIn("password=[REDACTED: base64]", out)
            self.assertIn("###thai", out)
            self.assertNotIn(password.rstrip("="), out)
            self.assertNotIn(THAI_HEADER, out)
            self.assertTrue(redactor.unusual_app_header)

    def test_the_app_header_is_kept_only_when_asked(self):
        out = tool.Redactor(keep_app_header=True).redact(login("x", THAI_HEADER))
        self.assertIn(THAI_HEADER, out)
        out = tool.Redactor(keep_app_header=True).redact(
            login("x", f"Bearer {JWT}")
        )
        self.assertNotIn(JWT, out)  # a user's own token never is

    def test_a_plain_password_is_not_described_as_safe(self):
        self.assertIn("[REDACTED: not a hash]", tool.Redactor().redact(login("hunter2!")))

    def test_mg_traffic_mislabelled_by_old_capture_scripts_is_kept(self):
        out = tool.Redactor().redact(
            ">> [OTHER] GET  https://opt-svc.soimt.com/api.app/v1/user/region"
            f"?userName={'cd' * 32}&packageName=com.saicmotor.iov.au\n"
        )
        self.assertIn("packageName=com.saicmotor.iov.au", out)
        self.assertNotIn("cd" * 32, out)

    def test_running_it_twice_changes_nothing(self):
        self.assertEqual(tool.Redactor().redact(self.out), self.out)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            source, safe = Path(folder) / "in.log", Path(folder) / "out.log"
            for encoding in ("utf-8", "utf-16"):  # PowerShell's ">" gives UTF-16
                source.write_text(CAPTURE, encoding=encoding)
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors):
                    tool.main([str(source), str(safe)])
                self.assertEqual(safe.read_text(encoding="utf-8"), self.out)
                self.assertIn("Please read through the result", errors.getvalue())
                self.assertEqual(source.read_text(encoding=encoding), CAPTURE)
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                tool.main([str(source), str(source)])


if __name__ == "__main__":
    unittest.main()
