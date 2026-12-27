# File: tests/test_setup_and_config_flow.py
#
# Regression tests for issue #230 (login-failure exception path in
# async_setup_entry) and issue #229 (India vehicle selector labels).
#
# Uses the same technique as tests/test_backends.py — Home Assistant and
# third-party modules are stubbed so the integration modules load in plain
# CPython — but with functional stub classes (rather than MagicMocks) where
# the code under test subclasses or raises them.  Stubs are installed
# unconditionally because tests/test_backends.py may already have installed
# MagicMock versions in the same process; ours must win for these tests.

import asyncio
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = REPO_ROOT / "custom_components" / "mg_saic"


# ── Functional Home Assistant stubs ──────────────────────────────────────────

class _ConfigEntryNotReady(Exception):
    """Stub of homeassistant.config_entries.ConfigEntryNotReady."""


class _ConfigEntryAuthFailed(Exception):
    """Stub of homeassistant.config_entries.ConfigEntryAuthFailed."""


class _ConfigFlow:
    def __init_subclass__(cls, **kwargs):
        pass

    def async_show_form(self, step_id=None, data_schema=None, errors=None, **kw):
        return {
            "type": "form",
            "step_id": step_id,
            "data_schema": data_schema,
            "errors": errors or {},
        }

    def async_abort(self, reason=None):
        return {"type": "abort", "reason": reason}

    def async_create_entry(self, title=None, data=None, options=None):
        return {"type": "create_entry", "title": title, "data": data}


class _OptionsFlow:
    def __init_subclass__(cls, **kwargs):
        pass


class _DataUpdateCoordinator:
    def __init_subclass__(cls, **kwargs):
        pass

    def __init__(self, *args, **kwargs):
        pass


def _install_stubs():
    for name in (
        "saic_ismart_client_ng",
        "saic_ismart_client_ng.model",
        "saic_ismart_client_ng.api",
        "saic_ismart_client_ng.api.vehicle_charging",
        "homeassistant.helpers",
        "homeassistant.helpers.aiohttp_client",
        "homeassistant.helpers.config_validation",
        "homeassistant.helpers.event",
        "homeassistant.util",
        "homeassistant.util.dt",
        "homeassistant.exceptions",
    ):
        sys.modules[name] = MagicMock()

    ha = types.ModuleType("homeassistant")
    ha.__path__ = []
    sys.modules["homeassistant"] = ha

    ce = types.ModuleType("homeassistant.config_entries")
    ce.ConfigFlow = _ConfigFlow
    ce.OptionsFlow = _OptionsFlow
    ce.ConfigEntry = object
    ce.ConfigEntryNotReady = _ConfigEntryNotReady
    ce.ConfigEntryAuthFailed = _ConfigEntryAuthFailed
    sys.modules["homeassistant.config_entries"] = ce

    # Real (non-MagicMock) saic exceptions module: __init__ imports
    # SaicLogoutException and uses it in isinstance() checks, which requires a
    # genuine class rather than a MagicMock attribute.
    saic_exc = types.ModuleType("saic_ismart_client_ng.exceptions")

    class _SaicApiException(Exception):
        def __init__(self, msg="", return_code=None):
            super().__init__(msg)
            self.message = msg
            self.return_code = return_code

    class _SaicLogoutException(_SaicApiException):
        pass

    class _SaicApiRetryException(_SaicApiException):
        pass

    saic_exc.SaicApiException = _SaicApiException
    saic_exc.SaicLogoutException = _SaicLogoutException
    saic_exc.SaicApiRetryException = _SaicApiRetryException
    sys.modules["saic_ismart_client_ng.exceptions"] = saic_exc

    core = types.ModuleType("homeassistant.core")
    core.callback = lambda f: f
    core.HomeAssistant = object
    core.ServiceCall = object
    core.SupportsResponse = types.SimpleNamespace(
        NONE="none", OPTIONAL="optional", ONLY="only"
    )
    sys.modules["homeassistant.core"] = core

    uc = types.ModuleType("homeassistant.helpers.update_coordinator")
    uc.DataUpdateCoordinator = _DataUpdateCoordinator
    uc.UpdateFailed = type("UpdateFailed", (Exception,), {})
    uc.CoordinatorEntity = _DataUpdateCoordinator
    sys.modules["homeassistant.helpers.update_coordinator"] = uc

    ev = types.ModuleType("homeassistant.components.event")
    ev.EventEntity = object
    sys.modules["homeassistant.components.event"] = ev

    # Minimal voluptuous stand-in: enough for schema construction at import
    # and step execution time.
    vol = types.ModuleType("voluptuous")

    class _Marker(str):
        def __new__(cls, key, **kw):
            return super().__new__(cls, key)

    vol.Required = _Marker
    vol.Optional = _Marker
    vol.Schema = lambda d, **kw: d
    vol.In = lambda x: x
    vol.All = lambda *a: a
    vol.Any = lambda *a: a
    vol.Coerce = lambda t: t
    vol.Range = lambda **kw: kw
    sys.modules["voluptuous"] = vol


def _load(name, path, force=False):
    if name in sys.modules and not force:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_install_stubs()

if "mg_saic" not in sys.modules or not hasattr(sys.modules["mg_saic"], "__path__"):
    _pkg = types.ModuleType("mg_saic")
    _pkg.__path__ = [str(PKG_DIR)]
    sys.modules["mg_saic"] = _pkg

_load("mg_saic.const", PKG_DIR / "const.py")
_load("mg_saic.logic", PKG_DIR / "logic.py")
_load("mg_saic.api", PKG_DIR / "api.py")
_load("mg_saic.backends", PKG_DIR / "backends" / "__init__.py")
sys.modules["mg_saic.backends"].__path__ = [str(PKG_DIR / "backends")]
_load("mg_saic.backends.india", PKG_DIR / "backends" / "india.py")
_load("mg_saic.utils", PKG_DIR / "utils.py")
EVENT = _load("mg_saic.event", PKG_DIR / "event.py")
_load("mg_saic.coordinator", PKG_DIR / "coordinator.py", force=True)
_load("mg_saic.message_poller", PKG_DIR / "message_poller.py", force=True)
_load("mg_saic.services", PKG_DIR / "services.py", force=True)
CF = _load("mg_saic.config_flow", PKG_DIR / "config_flow.py", force=True)
SETUP = _load("mg_saic.setup_module", PKG_DIR / "__init__.py")



class _FakeHass:
    def __init__(self):
        self.data = {}


class _FakeEntry:
    def __init__(self, data):
        self.data = data
        self.entry_id = "test_entry"
        self.options = {}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()




class _FakeIndiaVehicle:
    def __init__(self, vin, model=None, series=None):
        self.vin = vin
        if model is not None:
            self.modelName = model
        if series is not None:
            self.series = series


class _FakeIndiaBackend:
    def __init__(self, vehicles):
        self._vehicles = vehicles

    def set_api_lock(self, lock):
        self._api_lock = lock

    async def login(self):
        return True

    async def get_vehicle_info(self):
        return self._vehicles

    async def close(self):
        pass


class TestIndiaVehicleLabels(unittest.TestCase):
    """Issue #229: the India selector shows model labels, stores VINs."""

    def _flow_after_pin(self, vehicles, backend=_FakeIndiaBackend):
        flow = CF.SAICMGConfigFlow()
        flow.login_type = "email"
        flow.username = "user@example.com"
        flow.password = "pw"
        flow.region = "India"
        flow.hass = MagicMock()
        flow.hass.data = {}
        flow.hass.async_create_task = asyncio.create_task
        flow.hass.config_entries.async_entries.return_value = []
        original = CF.create_backend
        CF.create_backend = lambda data: backend(vehicles)
        try:
            result = _run(flow.async_step_india_pin({"pin": "1234"}))
        finally:
            CF.create_backend = original
        return flow, result

    def test_model_labels_shown_and_vins_stored(self):
        flow, result = self._flow_after_pin(
            [
                _FakeIndiaVehicle("VININDIA0001", model="MG Comet EV"),
                _FakeIndiaVehicle("VININDIA0002", model="MG Comet EV"),
            ]
        )
        self.assertEqual(result["type"], "form")
        self.assertEqual(result["step_id"], "select_vehicle")
        # Option values are still the VINs…
        self.assertEqual(flow.vehicles, ["VININDIA0001", "VININDIA0002"])
        # …and both labels carry the model plus a masked, distinguishing
        # VIN suffix (no full VIN in the label).
        self.assertEqual(flow.vehicle_options["VININDIA0001"], "MG Comet EV (…A0001)")
        self.assertEqual(flow.vehicle_options["VININDIA0002"], "MG Comet EV (…A0002)")
        self.assertNotEqual(
            flow.vehicle_options["VININDIA0001"],
            flow.vehicle_options["VININDIA0002"],
        )

    def test_series_used_when_model_missing(self):
        flow, _ = self._flow_after_pin(
            [_FakeIndiaVehicle("VININDIA0003", series="Comet")]
        )
        self.assertEqual(flow.vehicle_options["VININDIA0003"], "Comet (…A0003)")

    def test_metadata_free_vehicle_falls_back_to_vin(self):
        flow, result = self._flow_after_pin([_FakeIndiaVehicle("VININDIA0004")])
        self.assertEqual(result["step_id"], "select_vehicle")
        self.assertEqual(flow.vehicle_options["VININDIA0004"], "VININDIA0004")

    def test_plain_string_vins_still_accepted(self):
        # The backend contract tolerates plain VIN strings.
        flow, _ = self._flow_after_pin(["VININDIA0005"])
        self.assertEqual(flow.vehicles, ["VININDIA0005"])
        self.assertEqual(flow.vehicle_options["VININDIA0005"], "VININDIA0005")

    def test_mfa_login_aborts_with_india_mfa_enabled(self):
        from mg_ismart_india_client import MgIndiaMfaRequired

        class _MfaBackend(_FakeIndiaBackend):
            async def login(self):
                raise MgIndiaMfaRequired("MFA is on")

        _, result = self._flow_after_pin([], _MfaBackend)
        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "india_mfa_enabled")


if __name__ == "__main__":
    unittest.main()


# ── Issue #233 / #234 regression tests ───────────────────────────────────────

import logging as _logging

from mg_saic.api import SAICMGAPIClient


class _FakeHttpxClient:
    """Stand-in for httpx.AsyncClient with the attributes close() inspects."""

    def __init__(self):
        self.is_closed = False

    async def aclose(self):
        self.is_closed = True


class _FakeSaicApi:
    """Stand-in for mg-saic-client's SaicApi with its public close method."""

    def __init__(self, http_client):
        self.http_client = http_client

    async def close(self):
        await self.http_client.aclose()


class TestGlobalClientClose(unittest.TestCase):
    """Issue #233: close() must actually close the underlying httpx transport."""

    def _make_client(self, http_client):
        client = SAICMGAPIClient.__new__(SAICMGAPIClient)
        client.saic_api = _FakeSaicApi(http_client)
        return client

    def test_close_closes_public_transport(self):
        http = _FakeHttpxClient()
        client = self._make_client(http)
        _run(client.close())
        # The public client contract closes the real transport.
        self.assertTrue(http.is_closed)
        # Reference is dropped so a second close() is a safe no-op.
        self.assertIsNone(client.saic_api)

    def test_close_is_idempotent(self):
        http = _FakeHttpxClient()
        client = self._make_client(http)
        _run(client.close())
        _run(client.close())  # must not raise
        self.assertTrue(http.is_closed)

    def test_close_prefers_public_method_when_present(self):
        calls = []

        class _WithPublicClose:
            async def close(self):
                calls.append("public")

        client = SAICMGAPIClient.__new__(SAICMGAPIClient)
        client.saic_api = _WithPublicClose()
        _run(client.close())
        self.assertEqual(calls, ["public"])
        self.assertIsNone(client.saic_api)

    def test_none_api_is_safe(self):
        client = SAICMGAPIClient.__new__(SAICMGAPIClient)
        client.saic_api = None
        _run(client.close())  # must not raise


class TestLoginFailureLogPrivacy(unittest.TestCase):
    """Issue #234: identifiers must not appear in the error-level log line."""

    def test_mask_helpers(self):
        self.assertEqual(SETUP._mask_vin("LSJW00000000A1234"), "…1234")
        self.assertEqual(SETUP._mask_vin("abc"), "****")
        self.assertEqual(SETUP._mask_vin(None), "****")
        self.assertEqual(
            SETUP._mask_account(("driver@example.com", "India")),
            "(d***@example.com, India)",
        )
        # No full username or VIN survives masking.
        masked = SETUP._mask_account(("john.smith@gmail.com", "EU"))
        self.assertNotIn("john.smith", masked)

    def test_error_log_excludes_identifiers_and_raw_exception(self):
        hass = _FakeHass()
        entry = _FakeEntry(
            {
                "username": "secretuser@example.com",
                "password": "wrong",
                "region": "EU",
                "vin": "LSJSECRETVIN12345",
            }
        )

        class _FailingClient:
            async def login(self):
                raise RuntimeError("server said: token=SUPERSECRET123")

            async def close(self):
                pass

        original = SETUP.create_backend
        SETUP.create_backend = lambda data: _FailingClient()
        records = []
        handler = _RecordingHandler(records)
        # Attach to the exact LOGGER object the module logs through, rather
        # than guessing its name (it is getLogger(__package__), which differs
        # under the test harness).
        setup_logger = SETUP.LOGGER
        setup_logger.addHandler(handler)
        setup_logger.setLevel(_logging.DEBUG)
        try:
            with self.assertRaises(_ConfigEntryNotReady):
                _run(SETUP.async_setup_entry(hass, entry))
        finally:
            SETUP.create_backend = original
            setup_logger.removeHandler(handler)

        error_text = " ".join(
            r.getMessage() for r in records if r.levelno >= _logging.ERROR
        )
        self.assertIn("Failed to log in", error_text)
        self.assertNotIn("secretuser@example.com", error_text)
        self.assertNotIn("LSJSECRETVIN12345", error_text)
        self.assertNotIn("SUPERSECRET123", error_text)  # raw exception text
        self.assertNotIn("server said", error_text)


class _RecordingHandler(_logging.Handler):
    def __init__(self, sink):
        super().__init__()
        self._sink = sink

    def emit(self, record):
        self._sink.append(record)


class TestUnreachableCode4Propagation(unittest.TestCase):
    """Regression tests for issue #238.

    The Vehicle Reachability sensor stayed on 'Awake' after a failed status
    poll because api.get_vehicle_status / get_charging_info caught the SAIC
    'return code: 4' (car unreachable) exception and returned None. The
    coordinator then only ever saw a generic "status is None" error and never
    recognised the unreachable condition, so it never flagged reachability.

    These tests pin the corrected contract: a return-code-4 failure must
    propagate (so the coordinator's retry handler can flag it), while any
    other failure still degrades to None as before.
    """

    def setUp(self):
        api = sys.modules["mg_saic.api"]
        self.client = api.SAICMGAPIClient("user@example.com", "pw", vin="VINTEST123")
        # saic_api is referenced when building the call arguments; a bare mock
        # is enough since _make_api_call is replaced in each test.
        self.client.saic_api = MagicMock()

    @staticmethod
    def _run(coro):
        return asyncio.new_event_loop().run_until_complete(coro)

    def _patch_make_api_call(self, exc):
        async def _boom(*args, **kwargs):
            raise exc
        self.client._make_api_call = _boom

    def test_status_propagates_code_4(self):
        self._patch_make_api_call(
            Exception("return code: 4, message: The remote control instruction failed")
        )
        with self.assertRaises(Exception) as ctx:
            self._run(self.client.get_vehicle_status("VINTEST123"))
        self.assertIn("return code: 4", str(ctx.exception))

    def test_charging_propagates_code_4(self):
        self._patch_make_api_call(
            Exception("return code: 4, message: The remote control instruction failed")
        )
        with self.assertRaises(Exception) as ctx:
            self._run(self.client.get_charging_info("VINTEST123"))
        self.assertIn("return code: 4", str(ctx.exception))

    def test_status_other_error_returns_none(self):
        self._patch_make_api_call(Exception("some transient network blip"))
        self.assertIsNone(self._run(self.client.get_vehicle_status("VINTEST123")))

    def test_charging_other_error_returns_none(self):
        self._patch_make_api_call(Exception("some transient network blip"))
        self.assertIsNone(self._run(self.client.get_charging_info("VINTEST123")))

    def test_alarm_messages_error_is_raised_not_hidden(self):
        """Unlike status/charging, the message poller must tell a failed
        read from an EMPTY queue (which SAIC returns as no data -> None).
        Turning errors into None made them identical: an empty first poll
        never counted, and the next genuine start was discarded as backlog
        (1.3.0-beta2)."""
        self._patch_make_api_call(Exception("return code: 6, message: The service is not available"))
        with self.assertRaises(Exception):
            self._run(self.client.get_alarm_messages(page_num=1, page_size=1))

    def test_alarm_messages_empty_queue_is_none(self):
        async def _empty(*args, **kwargs):
            return None
        self.client._make_api_call = _empty
        self.assertIsNone(self._run(self.client.get_alarm_messages(page_num=1, page_size=1)))


class TestClimateFanSpeedSafeValues(unittest.TestCase):
    """Regression tests for issue #243.

    On the SAIC climate protocol the fan-speed byte values 4 and 5 are not
    higher fan speeds — on MG-family cars they trigger heating / front-defrost.
    Sending 5 as "High" put an unprofiled MG4 EV URBAN (series AH4EM, which
    falls back to DEFAULT_VEHICLE_PROFILE) into front defrost and made it report
    remoteClimateStatus=5, which the integration read as defrost rather than
    cooling. The fan-speed slider for the fixed profiles must therefore stay
    within the safe 1/2/3 range.
    """

    SAFE = {1, 2, 3}

    def _fan_values(self, profile):
        return [
            profile[k]
            for k in ("fan_speed_low", "fan_speed_medium", "fan_speed_high")
            if k in profile
        ]

    def test_default_profile_fan_speeds_are_safe(self):
        const = sys.modules["mg_saic.const"]
        vals = self._fan_values(const.DEFAULT_VEHICLE_PROFILE)
        self.assertTrue(vals, "default profile should define fan speeds")
        for v in vals:
            self.assertIn(v, self.SAFE, f"unsafe fan byte {v} in DEFAULT profile")

    def test_eh32_profile_fan_speeds_are_safe(self):
        const = sys.modules["mg_saic.const"]
        vals = self._fan_values(const.VEHICLE_PROFILES["EH32"])
        self.assertTrue(vals, "EH32 profile should define fan speeds")
        for v in vals:
            self.assertIn(v, self.SAFE, f"unsafe fan byte {v} in EH32 profile")


class TestMG4UrbanProfile(unittest.TestCase):
    """MG4 EV URBAN (series AH4EM) profile.

    #243 first confirmed the mode_select scheme and modes 1/3/5. #336 later
    confirmed mode 2, from @MarcThu's two-run test a day apart: temperature
    set LOW gave genuinely cold air, HIGH gave genuinely warm air, both under
    the SAME status code (2) -- proving it's a single general-purpose mode
    that follows requested temperature, not a fixed direction. Mode 3 remains
    a separate, stronger cool-only mode (unaffected by this change). Pin the
    confirmed value maps so a future edit can't silently revert either.
    """

    def _profile(self):
        return sys.modules["mg_saic.const"].VEHICLE_PROFILES["AH4EM"]

    def test_uses_mode_select_scheme(self):
        self.assertEqual(self._profile()["climate_control_scheme"], "mode_select")

    def test_confirmed_status_maps(self):
        p = self._profile()
        self.assertEqual(p["climate_status_fan_only"], {1})
        # Mode 3 is the confirmed cool-ONLY mode -- distinct from mode 2,
        # which is shared with heat and resolved via requested_hvac_mode
        # rather than this set (see climate_mode_from_status).
        self.assertEqual(p["climate_status_cool"], {3})
        self.assertEqual(p["climate_status_defrost"], {5})
        self.assertEqual(p["climate_status_heat"], {2})

    def test_confirmed_mode_values(self):
        p = self._profile()
        self.assertEqual(p["climate_mode_fan_only"], 1)
        self.assertEqual(p["climate_mode_cool"], 2)
        self.assertEqual(p["climate_mode_heat"], 2)
        self.assertEqual(p["climate_mode_max_cool"], 3)
        self.assertEqual(p["climate_mode_defrost"], 5)

    def test_cool_and_heat_share_mode_2_by_design(self):
        # The confirmed finding, made explicit: cool and heat are the SAME
        # mode value on this car, differing only in requested temperature.
        p = self._profile()
        self.assertEqual(p["climate_mode_cool"], p["climate_mode_heat"])

    def test_max_cool_is_genuinely_distinct_from_plain_cool(self):
        # Regression guard for the original #336 bug: plain Cool must not
        # collapse back onto the fixed, temperature-ignoring mode 3.
        p = self._profile()
        self.assertNotEqual(p["climate_mode_cool"], p["climate_mode_max_cool"])

    def test_status_resolution_is_marked_ambiguous(self):
        # cool_uses_start_ac tells the climate entity (and, via
        # requested_hvac_mode, the Climate Mode sensor) that this car's
        # status code can't distinguish cool from heat on its own.
        p = self._profile()
        self.assertTrue(p["cool_uses_start_ac"])


class TestMG4HeatProfile(unittest.TestCase):
    """MG4 (EH32) PTC heat support — ported from PR #173 (kindel0).

    The standard MG4 heats via a PTC resistive heater, triggered with the
    compressor off and the AUTO fan value. remoteClimateStatus 2 = heat,
    3 = cool (confirmed from decrypted iSmart traffic + live telemetry).
    """

    def _profile(self):
        return sys.modules["mg_saic.const"].VEHICLE_PROFILES["EH32"]

    def test_status_map(self):
        p = self._profile()
        self.assertEqual(p["climate_status_heat"], {2})
        self.assertEqual(p["climate_status_cool"], {3})
        self.assertEqual(p["climate_status_fan_only"], {4})

    def test_is_fan_speed_scheme(self):
        # EH32 stays a fan-speed car (not mode_select like the URBAN); the
        # heat command lives in the fan_speed path.
        p = self._profile()
        self.assertNotEqual(p.get("climate_control_scheme", "fan_speed"), "mode_select")

    def test_fan_speeds_still_safe(self):
        # Heat uses fan byte 2 with the compressor off; the cooling slider must
        # still avoid the unsafe 4/5 values (#243).
        p = self._profile()
        for k in ("fan_speed_low", "fan_speed_medium", "fan_speed_high"):
            self.assertIn(p[k], {1, 2, 3})


class TestReachabilityDebounce(unittest.TestCase):
    """Regression tests for #238.

    A single transient return code 4 must NOT flip Reachability to 'unreachable'
    (SteveMSJ's driving flip-flop). Only after several consecutive polls fail to
    bring fresh data is the car flagged — which also covers a car that stops in a
    no-signal spot right after a drive (is_powered_on still 'on', but fresh data
    stops arriving so the failures still accumulate).
    """

    def _coordinator(self):
        Coord = sys.modules["mg_saic.coordinator"].SAICMGDataUpdateCoordinator
        c = Coord.__new__(Coord)
        c._last_command_unreachable = False
        c._last_command_unreachable_time = None
        c._consecutive_unreachable_polls = 0
        c._code4_this_cycle = False
        c.vin = "TESTVIN"
        return c

    def _failed_poll(self, c):
        # Mimic a cycle: reset marker, note a code 4, evaluate with no fresh data.
        c._code4_this_cycle = False
        c.note_command_unreachable()
        c._update_reachability_after_poll(fresh_status=False)

    def _fresh_poll(self, c):
        c._code4_this_cycle = False
        c._update_reachability_after_poll(fresh_status=True)

    def test_single_transient_code4_does_not_flag(self):
        c = self._coordinator()
        self._failed_poll(c)  # one isolated failure
        self.assertFalse(c._last_command_unreachable)
        self._fresh_poll(c)  # next poll succeeds
        self.assertFalse(c._last_command_unreachable)
        self.assertEqual(c._consecutive_unreachable_polls, 0)

    def test_sustained_failures_flag_unreachable(self):
        c = self._coordinator()
        for _ in range(sys.modules["mg_saic.coordinator"].UNREACHABLE_CONSECUTIVE_POLL_THRESHOLD):
            self._failed_poll(c)
        self.assertTrue(c._last_command_unreachable)

    def test_fresh_status_clears_and_resets(self):
        c = self._coordinator()
        for _ in range(5):
            self._failed_poll(c)
        self.assertTrue(c._last_command_unreachable)
        self._fresh_poll(c)  # car reports again
        self.assertFalse(c._last_command_unreachable)
        self.assertEqual(c._consecutive_unreachable_polls, 0)

    def test_note_command_unreachable_does_not_flag_directly(self):
        c = self._coordinator()
        c.note_command_unreachable()
        self.assertFalse(c._last_command_unreachable)
        self.assertTrue(c._code4_this_cycle)


class PackEnergyAndDerivedCapacityTests(unittest.TestCase):
    """#302: a backend that knows its pack energy in real kWh short-circuits
    the global reconstruction, and can offer a capacity derived from it.

    Without this, Last Charge Energy was blank on every India car: the frame
    has no lastChargeEndingPower the global identity can use, and no
    totalBatteryCapacity for the SOC route to fall back on.
    """

    def _coordinator(self, rvs, correction=None):
        Coord = sys.modules["mg_saic.coordinator"].SAICMGDataUpdateCoordinator
        c = Coord.__new__(Coord)
        c.charging_capacity_correction = correction
        c.battery_capacity_override = None
        c._profile_battery_capacity_kwh = None
        c.data = {"charging": types.SimpleNamespace(rvsChargeStatus=rvs)}
        return c

    def test_direct_pack_energy_wins_over_the_reconstruction(self):
        # A backend that reports pack energy outright is authoritative, even
        # when the reconstruction inputs are also present and disagree.
        c = self._coordinator(
            types.SimpleNamespace(
                packEnergyKwh=23.4,
                lastChargeEndingPower=234,
                powerUsageSinceLastCharge=124,
            )
        )
        self.assertAlmostEqual(c._extract_pack_energy_kwh(c.data["charging"]), 23.4)

    def test_direct_pack_energy_skips_the_energy_correction(self):
        # packEnergyKwh never went through the global raw scales, so the ~3×
        # per-model correction must not be applied to it.
        c = self._coordinator(
            types.SimpleNamespace(packEnergyKwh=23.4), correction=1 / 3
        )
        self.assertAlmostEqual(c._extract_pack_energy_kwh(c.data["charging"]), 23.4)

    def test_global_reconstruction_is_unchanged_without_the_field(self):
        c = self._coordinator(
            types.SimpleNamespace(
                lastChargeEndingPower=600, powerUsageSinceLastCharge=100
            )
        )
        self.assertAlmostEqual(c._extract_pack_energy_kwh(c.data["charging"]), 50.0)

    def test_derived_capacity_resolves_when_the_api_reports_none(self):
        c = self._coordinator(
            types.SimpleNamespace(
                totalBatteryCapacity=None,
                packEnergyKwh=23.4,
                derivedBatteryCapacityKwh=37.1,
            )
        )
        self.assertEqual(c.battery_capacity_resolution, (37.1, "derived"))
        self.assertEqual(c.effective_battery_capacity_kwh, 37.1)

    def test_global_cars_keep_the_api_tier(self):
        # No backend-supplied derived value, so behaviour is exactly as before.
        c = self._coordinator(types.SimpleNamespace(totalBatteryCapacity=383))
        self.assertEqual(c.battery_capacity_resolution, (38.3, "api"))

    def test_profile_still_beats_a_derived_capacity(self):
        c = self._coordinator(
            types.SimpleNamespace(derivedBatteryCapacityKwh=37.1)
        )
        c._profile_battery_capacity_kwh = 38.0
        self.assertEqual(c.battery_capacity_resolution, (38.0, "profile"))


class CapacityFreshnessDuringAPollTests(unittest.TestCase):
    """Trip and charge maths must use the capacity implied by the poll being
    processed, not the previous one (#302 review).

    ``_update_state`` runs before Home Assistant publishes the new ``data``,
    so anything reading ``self.data`` during it still sees the previous poll.
    That was harmless while capacity came from a profile or a mostly-static
    API field, but a derived capacity is recomputed every poll and vanishes
    below the 25% SOC floor — so a trip or charge closing in this update
    would be valued against a pack size the car is no longer reporting.
    """

    class _RecordingTripStats:
        """Stands in for TripStatsManager, capturing the capacity handed to
        each call the coordinator makes while processing a poll."""

        def __init__(self):
            self.open_snapshot = object()
            self.last_parked_snapshot = None
            self.open_charge = None
            self.charge_capacity = "unset"
            self.trip_capacity = "unset"

        def note_since_charge(self, km, kwh):
            return False

        def note_soc_reset_baseline(self, soc_pct, odometer_km, ts, is_charging=None):
            return False

        def force_close_if_stale(self, now_iso, snapshot, **kwargs):
            return None

        def close(self, snapshot, *, capacity_kwh, **kwargs):
            self.trip_capacity = capacity_kwh
            return None

        def note_charge_state(self, is_charging, snapshot, *, capacity_kwh, **kwargs):
            self.charge_capacity = capacity_kwh
            return None, False

        def fire_charge_event(self, charge):
            pass

    @staticmethod
    def _charging_frame(derived, soc_tenths):
        return SimpleNamespace(
            rvsChargeStatus=SimpleNamespace(
                totalBatteryCapacity=None,
                packEnergyKwh=9.3,
                derivedBatteryCapacityKwh=derived,
                lastChargeEndingPower=None,
                powerUsageSinceLastCharge=0,
                mileageSinceLastCharge=0,
                fuelRangeElec=-128,
            ),
            chrgMgmtData=SimpleNamespace(
                bmsChrgSts=1,
                bmsPackSOCDsp=soc_tenths,
                bmsOnBdChrgTrgtSOCDspCmd=5,
                imcuVehElecRng=150,
                imcuChrgngEstdElecRng=0,
                imcuChrgngEstdElecRngV=1,
                chrgngAddedElecRng=0,
                chrgngAddedElecRngV=0,
            ),
        )

    def _coord(self, previous_derived, previous_soc_tenths):
        mod = sys.modules["mg_saic.coordinator"]
        c = mod.SAICMGDataUpdateCoordinator.__new__(mod.SAICMGDataUpdateCoordinator)
        c.vin = "TESTVIN"
        c.vehicle_type = "BEV"
        c.is_charging = False
        c.is_powered_on = False
        c._prev_is_powered_on = False
        c._prev_is_charging = False
        c.last_powered_on_time = None
        c.last_powered_off_time = None
        c.last_vehicle_activity = None
        c.enable_shutdown_refresh_sequence = False
        c._shutdown_refresh_task = None
        # No override and no profile, so the derived tier is what resolves.
        c.battery_capacity_override = None
        c._profile_battery_capacity_kwh = None
        c.fuel_tank_override = None
        c.known_fuel_tank_litres = None
        c.charging_capacity_correction = None
        c.data = {
            "charging": self._charging_frame(previous_derived, previous_soc_tenths)
        }
        c.trip_stats = self._RecordingTripStats()
        c._update_ventilation_from_status = MagicMock()
        c._detect_activity = MagicMock(return_value=False)
        c._start_shutdown_refresh_sequence = MagicMock()
        c._mark_reachable = MagicMock()
        c._schedule_trip_save = MagicMock()
        c.async_update_listeners = MagicMock()
        return c

    @staticmethod
    def _poll(charging_frame):
        # powerMode 0 = parked, so an open trip closes in this update.
        return {
            "status": SimpleNamespace(
                basicVehicleStatus=SimpleNamespace(
                    mileage=123456, extendedData1=None, powerMode=0
                )
            ),
            "charging": charging_frame,
        }

    def test_capacity_withheld_by_this_poll_is_not_taken_from_the_last(self):
        # 9.3 kWh at 25.0% derived 37.2 kWh last poll. This poll reads 24.9%,
        # below the floor, so no capacity is offered and none may be used.
        c = self._coord(37.2, 250)
        c._update_state(self._poll(self._charging_frame(None, 249)))

        self.assertIsNone(c.trip_stats.charge_capacity)
        self.assertIsNone(c.trip_stats.trip_capacity)

    def test_capacity_newly_offered_by_this_poll_is_used(self):
        # The reverse transition: nothing was derivable last poll, so a stale
        # read would value this trip and charge with no capacity at all.
        c = self._coord(None, 249)
        c._update_state(self._poll(self._charging_frame(37.2, 250)))

        self.assertEqual(c.trip_stats.charge_capacity, 37.2)
        self.assertEqual(c.trip_stats.trip_capacity, 37.2)


# ── Issue #250: in-place password update (reauth) ────────────────────────────


class TestAuthFailureClassifier(unittest.TestCase):
    """_is_auth_failure distinguishes credential rejection from transient."""

    def test_logout_exception_is_auth(self):
        exc = SETUP.SaicLogoutException("forbidden")
        self.assertTrue(SETUP._is_auth_failure(exc))

    def test_return_code_401_is_auth(self):
        exc = Exception("nope")
        exc.return_code = 401
        self.assertTrue(SETUP._is_auth_failure(exc))

    def test_status_code_403_is_auth(self):
        exc = Exception("nope")
        exc.status_code = 403
        self.assertTrue(SETUP._is_auth_failure(exc))

    def test_credentials_message_is_auth(self):
        exc = Exception(
            "Failed to get an access token, please check your credentials"
        )
        self.assertTrue(SETUP._is_auth_failure(exc))

    def test_the_thai_servers_wrong_password_is_auth(self):
        # Its wording differs from the European server's (#217).
        exc = Exception("return code: 12010, message: Wrong number or password.")
        exc.return_code = 12010
        self.assertTrue(SETUP._is_auth_failure(exc))

    def test_transient_500_is_not_auth(self):
        exc = Exception("Internal server error")
        exc.return_code = 500
        self.assertFalse(SETUP._is_auth_failure(exc))

    def test_network_error_is_not_auth(self):
        self.assertFalse(SETUP._is_auth_failure(Exception("Connection timed out")))


class TestClockSkewClassifier(unittest.TestCase):
    """A clock-skew 403 must not be mistaken for a bad password (issue #340).

    SAIC rejects signed requests when the host clock has drifted, using HTTP
    403 — the same status as a credential rejection. Treating it as one sends
    the user into a re-auth flow that cannot help (the password is correct)
    and stops the retries that would otherwise recover once NTP corrects.
    """

    SAIC_MESSAGE = (
        "return code: 403, message: {\"code\":403,\"message\":\"Your device's "
        "time setting is incorrect, which prevents the operation from being "
        "completed. Please adjust your device time to the correct settings "
        "and try again.\"}"
    )

    def test_reported_message_is_recognised(self):
        self.assertTrue(SETUP._is_clock_skew(Exception(self.SAIC_MESSAGE)))

    def test_clock_skew_is_not_an_auth_failure(self):
        self.assertFalse(SETUP._is_auth_failure(Exception(self.SAIC_MESSAGE)))

    def test_clock_skew_wins_over_the_403_status_rule(self):
        # The status-code rule alone would classify this as a credential
        # failure; the skew check must be tested first.
        exc = Exception(self.SAIC_MESSAGE)
        exc.status_code = 403
        self.assertFalse(SETUP._is_auth_failure(exc))

    def test_shorter_phrasings_are_recognised(self):
        for text in (
            "Your device time is wrong",
            "Please adjust your device time",
            "clock skew detected",
        ):
            with self.subTest(text=text):
                self.assertTrue(SETUP._is_clock_skew(Exception(text)))

    def test_genuine_credential_failure_is_unaffected(self):
        exc = Exception("please check your credentials")
        self.assertFalse(SETUP._is_clock_skew(exc))
        self.assertTrue(SETUP._is_auth_failure(exc))

    def test_unrelated_403_is_still_an_auth_failure(self):
        exc = Exception("forbidden")
        exc.status_code = 403
        self.assertTrue(SETUP._is_auth_failure(exc))


class TestSetupAuthVsTransient(unittest.TestCase):
    """async_setup_entry raises the right exception so HA either prompts for
    new credentials (auth) or keeps retrying quietly (transient)."""

    def _entry(self):
        return _FakeEntry(
            {
                "username": "u@example.com",
                "password": "wrong",
                "region": "EU",
                "vin": "LSJTESTVIN0000001",
            }
        )

    def _run_setup_with_login_error(self, error):
        class _FailingClient:
            async def login(self):
                raise error

            async def close(self):
                pass

        original = SETUP.create_backend
        SETUP.create_backend = lambda data: _FailingClient()
        try:
            _run(SETUP.async_setup_entry(_FakeHass(), self._entry()))
        finally:
            SETUP.create_backend = original

    def test_auth_error_raises_auth_failed(self):
        err = SETUP.SaicLogoutException("please check your credentials")
        with self.assertRaises(_ConfigEntryAuthFailed):
            self._run_setup_with_login_error(err)

    def test_transient_error_raises_not_ready(self):
        with self.assertRaises(_ConfigEntryNotReady):
            self._run_setup_with_login_error(Exception("Connection reset"))


class TestPasswordHygiene(unittest.TestCase):
    """Issue #250: pasted passwords are stripped of stray whitespace."""

    def test_login_data_strips_password(self):
        flow = CF.SAICMGConfigFlow()
        flow.login_type = "email"
        flow.hass = MagicMock()

        async def _boom(*a, **k):
            raise Exception("stop before network")

        flow.fetch_vehicle_data = _boom
        _run(
            flow.async_step_login_data(
                {
                    "username": "u@example.com",
                    "password": "  vujmeD4poqgof  ",
                    "region": "EU",
                }
            )
        )
        self.assertEqual(flow.password, "vujmeD4poqgof")

    def test_login_data_strips_email(self):
        # #545: a phone keyboard's space after an autocompleted address made
        # SAIC answer "The account is not registered" (1000036).
        flow = CF.SAICMGConfigFlow()
        flow.login_type = "email"
        flow.hass = MagicMock()

        async def _boom(*a, **k):
            raise Exception("stop before network")

        flow.fetch_vehicle_data = _boom
        _run(
            flow.async_step_login_data(
                {
                    "username": " Driver@Example.com \n",
                    "password": "vujmeD4poqgof",
                    "region": "EU",
                }
            )
        )
        # Trimmed only: SAIC may treat the case as part of the address.
        self.assertEqual(flow.username, "Driver@Example.com")


class TestEmailBox(unittest.TestCase):
    """#545: the email address gets an email-type box; a phone number doesn't."""

    def _forms(self):
        source = (PKG_DIR / "config_flow.py").read_text()
        form = source.split('        if self.login_type == "email":\n            data_schema', 1)[1]
        email, phone = form.split("        else:  # phone login", 1)
        return source, email, phone.split("return self.async_show_form", 1)[0]

    def test_email_login_uses_the_email_box(self):
        source, email, _phone = self._forms()
        self.assertIn('vol.Required("username"): EMAIL_SELECTOR', email)
        self.assertIn("TextSelectorConfig(type=TextSelectorType.EMAIL", source)

    def test_phone_login_keeps_its_plain_box(self):
        _source, _email, phone = self._forms()
        self.assertIn('vol.Required("username"): str', phone)
        self.assertNotIn("EMAIL_SELECTOR", phone)

    def test_falls_back_to_plain_text_without_selectors(self):
        source, _email, _phone = self._forms()
        self.assertIn("    EMAIL_SELECTOR = str", source)


class TestReauthPrefill(unittest.TestCase):
    """Reauth reuses the stored account details and only asks for a password."""

    def test_reauth_prefills_and_shows_confirm_form(self):
        flow = CF.SAICMGConfigFlow()
        entry = _FakeEntry(
            {
                "login_type": "email",
                "username": "driver@example.com",
                "region": "EU",
                "vin": "LSJTESTVIN0000002",
                "password": "old",
            }
        )
        hass = MagicMock()
        hass.config_entries.async_get_entry.return_value = entry
        flow.hass = hass
        flow.context = {"entry_id": "test_entry"}

        result = _run(flow.async_step_reauth())

        self.assertEqual(flow.username, "driver@example.com")
        self.assertEqual(flow.region, "EU")
        self.assertEqual(result["step_id"], "reauth_confirm")


# ── #238: a failed update cycle must not park on a long idle interval ─────────


class TestFailedCycleFastRetry(unittest.TestCase):
    """A failed cycle skips interval selection; the wrapper must shorten the
    next retry (bounded) so an active charge isn't missed for hours (#238)."""

    def _coord(self, update_interval, default_interval=None):
        from datetime import timedelta

        mod = sys.modules["mg_saic.coordinator"]
        c = mod.SAICMGDataUpdateCoordinator.__new__(mod.SAICMGDataUpdateCoordinator)
        c.vin = "TESTVIN"
        c.update_interval = update_interval
        c.default_update_interval = default_interval or timedelta(hours=6)
        c.failure_retry_interval = mod.UPDATE_INTERVAL_AFTER_FAILURE
        c._last_poll_result = None
        c._consecutive_update_failures = 0
        return c, mod

    def test_failure_caps_long_idle_interval(self):
        from datetime import timedelta

        c, mod = self._coord(timedelta(hours=6))

        async def _boom():
            raise Exception("return code 4")

        c._run_update_cycle = _boom
        with self.assertRaises(Exception):
            _run(c._async_update_data())
        self.assertEqual(c.update_interval, mod.UPDATE_INTERVAL_AFTER_FAILURE)
        self.assertEqual(c._consecutive_update_failures, 1)

    def test_failure_never_lengthens_a_short_interval(self):
        from datetime import timedelta

        short = timedelta(minutes=2)
        c, mod = self._coord(short)

        async def _boom():
            raise Exception("x")

        c._run_update_cycle = _boom
        with self.assertRaises(Exception):
            _run(c._async_update_data())
        # min(2min, 5min) == 2min — we don't slow down an already-fast cadence.
        self.assertEqual(c.update_interval, short)

    def test_success_resets_counter_and_preserves_interval(self):
        from datetime import timedelta

        c, mod = self._coord(timedelta(hours=6))
        c._consecutive_update_failures = 2

        async def _ok():
            return {"ok": True}

        c._run_update_cycle = _ok
        result = _run(c._async_update_data())
        self.assertEqual(result, {"ok": True})
        self.assertEqual(c._consecutive_update_failures, 0)
        self.assertEqual(c.update_interval, timedelta(hours=6))

    def test_sustained_failures_back_off_to_idle(self):
        from datetime import timedelta

        idle = timedelta(hours=6)
        c, mod = self._coord(idle)

        async def _boom():
            raise Exception("x")

        c._run_update_cycle = _boom
        max_fast = mod.MAX_FAST_RETRIES_AFTER_FAILURE
        for _ in range(max_fast):
            with self.assertRaises(Exception):
                _run(c._async_update_data())
        self.assertEqual(c.update_interval, mod.UPDATE_INTERVAL_AFTER_FAILURE)
        # One more failure crosses the bound → revert to the idle cadence.
        with self.assertRaises(Exception):
            _run(c._async_update_data())
        self.assertEqual(c.update_interval, idle)
        self.assertEqual(c._consecutive_update_failures, max_fast + 1)


# ── Coordinator update-cycle smoke test ──────────────────────────────────────
#
# Every bug found in the #262 charging-sensor thread (a NameError in beta8, a
# range extractor reading the wrong object, a SOC baseline that never
# rebased) lived inside the real call chain from _update_state ->
# _update_charge_state -> _charge_snapshot -> the logic.py helpers. Every
# other test around that code either exercises one helper function in
# isolation (test_logic.py, test_charge_stats.py) or, like
# TestFailedCycleFastRetry above, replaces _run_update_cycle with a stub and
# so never touches this chain at all. A missing import or a wrong attribute
# name several calls deep could — and once did — ship through a fully green
# suite.
#
# This runs the real, unmocked chain against a realistic charging poll and
# asserts only that it doesn't raise. It is not a substitute for the
# behavioural tests elsewhere, which check that the numbers are *correct* —
# this exists purely to catch "the code doesn't run at all", the class of
# bug none of those tests are positioned to see.


class TestClimateModeFromStatusAmbiguity(unittest.TestCase):
    """climate_mode_from_status's cool/heat disambiguation (#336).

    AH4EM shares one status code (2) between Cool and Heat -- the code alone
    can't say which is running, so this must fall back to whatever was last
    actually requested. Exercised directly against the coordinator method
    the Climate Mode sensor calls, independent of the climate entity's own
    (already-covered) handling of the same ambiguity.
    """

    def _coord(self, *, cool=2, heat=2, requested="off", status=2):
        mod = sys.modules["mg_saic.coordinator"]
        c = mod.SAICMGDataUpdateCoordinator.__new__(mod.SAICMGDataUpdateCoordinator)
        c.climate_mode_cool = cool
        c.climate_mode_heat = heat
        c.climate_status_cool = {3}
        c.climate_status_heat = {2}
        c.climate_status_defrost = {5}
        c.climate_status_fan_only = {1}
        c.requested_hvac_mode = requested
        c.data = {"status": SimpleNamespace(
            basicVehicleStatus=SimpleNamespace(remoteClimateStatus=status)
        )}
        return c

    def test_resolves_to_whatever_was_last_requested(self):
        self.assertEqual(
            self._coord(requested="cool").climate_mode_from_status(), "cool"
        )
        self.assertEqual(
            self._coord(requested="heat").climate_mode_from_status(), "heat"
        )

    def test_never_requested_is_heat_cool(self):
        # Fresh install / restart, or a session started from the iSmart app:
        # nothing requested this session, so the direction is unknown --
        # reported as heat_cool rather than guessed as cool.
        self.assertEqual(
            self._coord(requested="off").climate_mode_from_status(), "heat_cool"
        )

    def test_unambiguous_statuses_still_resolve_normally(self):
        """The ambiguity is specific to status 2 -- fan-only, max-cool and
        defrost must not be swallowed by the same fallback."""
        self.assertEqual(
            self._coord(status=1, requested="heat").climate_mode_from_status(),
            "fan_only",
        )
        self.assertEqual(
            self._coord(status=3, requested="heat").climate_mode_from_status(),
            "cool",
        )
        self.assertEqual(
            self._coord(status=5, requested="heat").climate_mode_from_status(),
            "defrost",
        )

    def test_cars_with_distinct_cool_and_heat_modes_are_unaffected(self):
        """The ambiguity check only fires when cool and heat share a value.
        A car with genuinely distinct modes (e.g. EH32: 2=heat, 3=cool) must
        resolve status 2 to heat directly, the ordinary way -- not fall into
        the requested_hvac_mode branch meant for AH4EM."""
        c = self._coord(cool=3, heat=2, requested="cool", status=2)
        self.assertEqual(c.climate_mode_from_status(), "heat")


class TestUpdateStateSmoke(unittest.TestCase):
    """Runs the coordinator's real charge-state chain end to end."""

    def _coord(self, mod):
        c = mod.SAICMGDataUpdateCoordinator.__new__(mod.SAICMGDataUpdateCoordinator)
        c.vin = "TESTVIN"
        c.is_charging = False
        c.is_powered_on = False
        c._prev_is_powered_on = False
        c._prev_is_charging = False
        c.last_powered_on_time = None
        c.last_powered_off_time = None
        c.last_vehicle_activity = None
        c.enable_shutdown_refresh_sequence = False
        c._shutdown_refresh_task = None
        c.battery_capacity_override = None
        # Fixed profile capacity — keeps capacity resolution deterministic and
        # off the API tier, which isn't what this test is about.
        c._profile_battery_capacity_kwh = 64.0
        c.charging_capacity_correction = None
        c.data = {}

        # Real TripStatsManager: the object the charge-session logic actually
        # writes into. hass is only touched via bus.async_fire, which
        # MagicMock tolerates.
        c.trip_stats = mod.TripStatsManager(MagicMock(), "test_entry", "TESTVIN")

        # Peripheral to charge-state handling — stubbed so this test stays
        # about the charging chain, not trip/ventilation/reachability
        # tracking, which have their own coverage elsewhere.
        c._update_ventilation_from_status = MagicMock()
        c._detect_activity = MagicMock(return_value=False)
        c._update_trip_state = MagicMock()
        c._start_shutdown_refresh_sequence = MagicMock()
        c._mark_reachable = MagicMock()
        c._schedule_trip_save = MagicMock()
        c.async_update_listeners = MagicMock()
        return c

    @staticmethod
    def _poll(*, mileage, soc_tenths, target_code, charging, ending_power,
              used_since_charge, imcu_range, imcu_estimate, imcu_estimate_v,
              added_range, added_range_v):
        """A realistic status+charging poll pair, shaped like the real API."""
        rvs_charge_status = SimpleNamespace(
            fuelRangeElec=-128,  # sentinel: exercises the imcuVehElecRng fallback
            lastChargeEndingPower=ending_power,
            powerUsageSinceLastCharge=used_since_charge,
            mileageSinceLastCharge=0,
            totalBatteryCapacity=725,  # placeholder; irrelevant — profile tier wins
        )
        chrg_mgmt_data = SimpleNamespace(
            bmsChrgSts=charging,
            bmsPackSOCDsp=soc_tenths,
            bmsOnBdChrgTrgtSOCDspCmd=target_code,
            imcuVehElecRng=imcu_range,
            imcuChrgngEstdElecRng=imcu_estimate,
            imcuChrgngEstdElecRngV=imcu_estimate_v,
            chrgngAddedElecRng=added_range,
            chrgngAddedElecRngV=added_range_v,
        )
        charging_data = SimpleNamespace(
            rvsChargeStatus=rvs_charge_status, chrgMgmtData=chrg_mgmt_data
        )
        status_data = SimpleNamespace(
            basicVehicleStatus=SimpleNamespace(mileage=mileage, extendedData1=None)
        )
        return {"status": status_data, "charging": charging_data}

    def test_charge_open_and_close_runs_without_raising(self):
        mod = sys.modules["mg_saic.coordinator"]
        c = self._coord(mod)

        # Poll 1: mid-charge. Opens a session.
        opening = self._poll(
            mileage=123456, soc_tenths=500, target_code=5, charging=1,
            ending_power=700, used_since_charge=50, imcu_range=150,
            imcu_estimate=250, imcu_estimate_v=0, added_range=0, added_range_v=0,
        )
        c._update_state(opening)  # must not raise
        self.assertIsNotNone(c.trip_stats.open_charge, "charge session did not open")

        # Poll 2: charge finished, SOC risen. Closes the session.
        closing = self._poll(
            mileage=123456, soc_tenths=800, target_code=5, charging=0,
            ending_power=800, used_since_charge=0, imcu_range=180,
            imcu_estimate=0, imcu_estimate_v=0, added_range=0, added_range_v=0,
        )
        c._update_state(closing)  # must not raise

        self.assertIsNone(c.trip_stats.open_charge, "session did not close")
        self.assertIsNotNone(c.trip_stats.last_charge, "no completed charge recorded")
        self.assertIn("energy_added_kWh", c.trip_stats.last_charge)

    def test_single_poll_with_no_prior_state_runs_without_raising(self):
        """A cold-start poll — no prior session, no prior baseline — is the
        shape every entity sees straight after a restart."""
        mod = sys.modules["mg_saic.coordinator"]
        c = self._coord(mod)
        poll = self._poll(
            mileage=54321, soc_tenths=613, target_code=None, charging=1,
            ending_power=None, used_since_charge=0, imcu_range=90,
            imcu_estimate=0, imcu_estimate_v=1, added_range=0, added_range_v=0,
        )
        c._update_state(poll)  # must not raise


# ── #238: Data Freshness sensor state ────────────────────────────────────────


class TestDataFreshness(unittest.TestCase):
    """coordinator.data_freshness reflects the last poll's outcome."""

    def _coord(self):
        from datetime import timedelta

        mod = sys.modules["mg_saic.coordinator"]
        c = mod.SAICMGDataUpdateCoordinator.__new__(mod.SAICMGDataUpdateCoordinator)
        c.vin = "TESTVIN"
        c.update_interval = timedelta(hours=6)
        c.default_update_interval = timedelta(hours=6)
        c.failure_retry_interval = mod.UPDATE_INTERVAL_AFTER_FAILURE
        c._consecutive_update_failures = 0
        c._last_poll_result = None
        return c, mod

    def test_property_reflects_last_poll_result(self):
        c, mod = self._coord()
        self.assertIsNone(c.data_freshness)
        c._last_poll_result = mod.DATA_FRESHNESS_LIVE
        self.assertEqual(c.data_freshness, "live")

    def test_failed_cycle_sets_freshness_failed(self):
        c, mod = self._coord()

        async def _boom():
            raise Exception("return code 4")

        c._run_update_cycle = _boom
        with self.assertRaises(Exception):
            _run(c._async_update_data())
        self.assertEqual(c.data_freshness, mod.DATA_FRESHNESS_FAILED)


# ── Command-error event: friendly, Logbook-ready text ────────────────────────


class TestCommandErrorHumanizer(unittest.TestCase):
    """Raw command failures are turned into readable action/reason/code."""

    def test_source_is_cleaned(self):
        h = EVENT._humanize_source
        self.assertEqual(h("Error setting HVAC mode"), "Setting HVAC mode")
        self.assertEqual(h("service.locking_vehicle"), "Locking vehicle")
        self.assertEqual(h("front_defrost"), "Front defrost")
        self.assertEqual(h(""), "Remote command")

    def test_code_4_is_unreachable(self):
        a = EVENT._humanize_command_error(
            "Error setting HVAC mode",
            "return code: 4, message: The remote control instruction failed",
        )
        self.assertEqual(a["code"], 4)
        self.assertIn("couldn't be reached", a["reason"])
        self.assertEqual(a["action"], "Setting HVAC mode")
        # Original keys preserved for backward compatibility.
        self.assertEqual(a["source"], "Error setting HVAC mode")
        self.assertIn("return code: 4", a["error"])

    def test_limit_reached_maps_to_code_8(self):
        a = EVENT._humanize_command_error(
            "climate", "return code: 8, message: Remote control limit reached"
        )
        self.assertEqual(a["code"], 8)
        self.assertIn("remote-command limit", a["reason"])

    def test_too_frequent_is_code_8_but_not_a_limit(self):
        # Same advice as the notification: wait, no key start.
        a = EVENT._humanize_command_error("climate", "operation too frequent")
        self.assertEqual(a["code"], 8)
        self.assertIn("too often", a["reason"])
        self.assertNotIn("key", a["reason"].lower())

    def test_timeout_reason(self):
        a = EVENT._humanize_command_error("lock", "Connection timed out")
        self.assertNotIn("code", a)
        self.assertIn("Timed out", a["reason"])

    def test_unknown_error_gets_generic_reason(self):
        a = EVENT._humanize_command_error("Error opening boot", "weird backend text")
        self.assertNotIn("code", a)
        self.assertIn("could not be completed", a["reason"])
        # Raw error still available under the original key.
        self.assertEqual(a["error"], "weird backend text")


# ── #294: "no vehicles on account" is distinct from bad credentials ───────────


class TestNoVehiclesSetupMessage(unittest.TestCase):
    """Issue #294: when login succeeds but the account has no vehicles, the
    config flow must show the dedicated 'no_vehicles' error, not the generic
    'auth' (check-your-credentials) one — the credentials are correct."""

    def _login_flow(self):
        flow = CF.SAICMGConfigFlow()
        flow.login_type = "email"
        flow.hass = MagicMock()
        return flow

    def _drive_login(self, side_effect):
        flow = self._login_flow()

        async def _fetch(*a, **k):
            raise side_effect

        flow.fetch_vehicle_data = _fetch
        return _run(
            flow.async_step_login_data(
                {
                    "username": "u@example.com",
                    "password": "correct-horse",
                    "region": "EU",
                }
            )
        )

    def test_no_vehicles_maps_to_no_vehicles_error(self):
        result = self._drive_login(
            CF.NoVehiclesFoundError("Vehicle list API returned no vehicles")
        )
        self.assertEqual(result["errors"]["base"], "no_vehicles")
        self.assertEqual(result["step_id"], "login_data")

    def test_other_failure_still_maps_to_auth(self):
        # A genuine credential/connection failure must remain 'auth' so the
        # two cases stay distinguishable.
        result = self._drive_login(Exception("invalid credentials"))
        self.assertEqual(result["errors"]["base"], "auth")

    def test_reauth_no_vehicles_maps_to_no_vehicles_error(self):
        flow = CF.SAICMGConfigFlow()
        flow.login_type = "email"
        flow.region = "EU"
        flow.username = "driver@example.com"
        flow.hass = MagicMock()
        flow._existing_entry = _FakeEntry(
            {"login_type": "email", "username": "driver@example.com", "region": "EU"}
        )

        async def _fetch(*a, **k):
            raise CF.NoVehiclesFoundError("Vehicle list API returned no vehicles")

        flow.fetch_vehicle_data = _fetch
        result = _run(flow.async_step_reauth_confirm({"password": "correct-horse"}))
        self.assertEqual(result["errors"]["base"], "no_vehicles")

    def test_no_vehicles_error_string_is_translated(self):
        # The error key the flow sets must exist in every shipped language file,
        # otherwise Home Assistant shows the raw key to the user.
        import json

        base = Path(CF.__file__).resolve().parent / "translations"
        for lang in ("en", "es", "fr", "pt", "nl", "th"):
            data = json.load(open(base / f"{lang}.json", encoding="utf-8"))
            self.assertIn(
                "no_vehicles",
                data["config"]["error"],
                msg=f"{lang}.json is missing config.error.no_vehicles",
            )

    def test_every_language_file_has_the_same_keys(self):
        """Generalises the check above to the whole file (#354).

        The fuel tank override shipped English-only on its first pass and
        only got caught by review — a user on another language would have
        seen a raw key like `fuel_tank_override_litres` as the field label.
        This makes that a test failure rather than something to spot by eye
        next time an option is added.
        """
        import json

        def keys(obj, prefix=""):
            found = set()
            if isinstance(obj, dict):
                for k, v in obj.items():
                    found.add(prefix + k)
                    found |= keys(v, prefix + k + ".")
            return found

        base = Path(CF.__file__).resolve().parent / "translations"
        english = keys(json.load(open(base / "en.json", encoding="utf-8")))
        for lang in ("es", "fr", "pt", "nl", "th"):
            other = keys(json.load(open(base / f"{lang}.json", encoding="utf-8")))
            self.assertEqual(
                english - other,
                set(),
                msg=f"{lang}.json is missing keys present in en.json",
            )
            self.assertEqual(
                other - english,
                set(),
                msg=f"{lang}.json has keys that en.json doesn't",
            )

    def test_every_language_keeps_the_placeholders(self):
        # Home Assistant fills these in: a missing or misspelt one shows the
        # user a raw {name}, or drops the detail altogether.
        import json
        import re

        def fields(obj, prefix=""):
            if isinstance(obj, dict):
                return {
                    path: found
                    for k, v in obj.items()
                    for path, found in fields(v, f"{prefix}.{k}").items()
                }
            return {prefix: sorted(set(re.findall(r"\{\w+\}", obj)))}

        base = Path(CF.__file__).resolve().parent / "translations"
        english = fields(json.loads((base / "en.json").read_text(encoding="utf-8")))
        for path in sorted(base.glob("*.json")):
            with self.subTest(path.name):
                other = fields(json.loads(path.read_text(encoding="utf-8")))
                self.assertEqual(other, english)


if __name__ == "__main__":
    unittest.main()
