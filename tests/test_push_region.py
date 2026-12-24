"""Push outside the EU backend (2.0.1-beta04, #506).

@halfcab1981's MG4 (2023) in Australia: Push Status "push", connected, start
alerts in the message queue (missed_pushes 5) and on the iSmart AU app, but
never a push. The registration was made under the EU iSmart app's Firebase
project (mg-ismart-eu); each SAIC backend pushes through its own app's
(Australia: mg-ismart-au), and Google only delivers to a registration made
under it. From mg-saic-client 0.11.0 the push app is chosen by region, and the
login suffix (europecar) can be changed to try others.
"""

import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from test_push_listener import FakeHass, pls

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "mg_saic"

EU = NS(name="eu")
AU = NS(name="au")
BR = NS(name="br")
IL = NS(name="il")
TR = NS(name="tr")
TH = NS(name="th")


def _apps(region):
    return {"au": AU, "br": BR, "il": IL, "tr": TR, "th": TH}.get(region, EU)


class FakeStore:
    def __init__(self, saved=None):
        self.saved = saved
        self.writes = []

    async def async_load(self):
        return self.saved

    async def async_save(self, data):
        self.writes.append(data)


class FakeCredentials:
    def __init__(self, token, app):
        self.token = token
        self.push_app = app
        self.app = app.name

    def as_dict(self):
        return {"token": self.token, "app": self.app}


def _push_client_class(new_credentials):
    made = []

    class _Client:
        def __init__(self, on_message, **kwargs):
            self.kwargs = kwargs
            self.credentials = kwargs.get("credentials")
            self.persistent_ids = []
            self.unregistered = False
            made.append(self)

        async def register(self):
            self.credentials = new_credentials
            return new_credentials

        async def unregister(self):
            self.unregistered = True
            return True

        async def stop(self):
            return None

    return _Client, made


class PreparingTests(unittest.IsolatedAsyncioTestCase):
    async def _prepare(
        self, region, saved_credentials, new_token="token-new", tenant=None, asked=None
    ):
        new = FakeCredentials(new_token, _apps(region))
        client_class, made = _push_client_class(new)
        listener = pls.PushListener(
            FakeHass(), ("halfcab@example.com", "Australia"), asyncio.Lock(),
            region_code=region, tenant_id=tenant,
        )

        def by_tenant_and_region(region_code, tenant_id):
            if asked is not None:
                asked.append((region_code, tenant_id))
            return _apps(region_code)

        store = FakeStore({"credentials": {"saved": True}} if saved_credentials else None)
        listener._store_instance = store
        listener._hass.async_create_task = (
            lambda coro: asyncio.get_running_loop().create_task(coro)
        )
        with (
            patch.object(pls, "PUSH_LIBRARY_AVAILABLE", True),
            patch.object(pls, "SaicPushClient", client_class),
            patch.object(pls, "push_app_for_region", _apps),
            patch.object(pls, "push_app_for", by_tenant_and_region),
            patch.object(
                pls, "PushCredentials",
                NS(from_dict=lambda _d: saved_credentials),
            ),
        ):
            token = await listener.async_prepare()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        return token, made, store

    async def test_australia_registers_with_the_au_app(self):
        token, made, _store = await self._prepare("au", None)
        self.assertEqual(token, "token-new")
        self.assertIs(made[0].kwargs["push_app"], AU)

    async def test_eu_registers_with_the_eu_app(self):
        _token, made, _store = await self._prepare("eu", None)
        self.assertIs(made[0].kwargs["push_app"], EU)

    async def test_an_eu_registration_on_the_au_backend_is_replaced(self):
        # Everyone in Australia who turned push on before this beta.
        old = FakeCredentials("token-old", EU)
        token, made, store = await self._prepare("au", old)
        self.assertEqual(token, "token-new")
        self.assertIsNone(made[0].kwargs["credentials"])
        # The old registration is removed with its own client.
        remover = made[1]
        self.assertIs(remover.credentials, old)
        self.assertTrue(remover.unregistered)
        self.assertEqual(store.writes[-1]["credentials"]["app"], "au")

    async def test_other_countries_move_off_the_eu_registration(self):
        # They registered as the EU app until 2.0.1-beta11 (Brazil, Israel) or
        # beta12 (Turkey, Thailand), so nothing arrived.
        for region, app in (("br", BR), ("il", IL), ("tr", TR), ("th", TH)):
            with self.subTest(region):
                old = FakeCredentials("token-old", EU)
                token, made, store = await self._prepare(region, old)
                self.assertEqual(token, "token-new")
                self.assertIs(made[0].kwargs["push_app"], app)
                self.assertTrue(made[1].unregistered)
                self.assertEqual(store.writes[-1]["credentials"]["app"], region)

    async def test_a_matching_registration_is_kept(self):
        saved = FakeCredentials("token-saved", EU)
        token, made, _store = await self._prepare("eu", saved)
        self.assertEqual(token, "token-saved")
        self.assertIs(made[0].kwargs["credentials"], saved)
        self.assertEqual(len(made), 1)

    async def test_an_older_library_is_left_alone(self):
        listener = pls.PushListener(FakeHass(), ("a", "EU"), asyncio.Lock(), region_code="au")
        listener._store_instance = FakeStore(None)
        client_class, made = _push_client_class(FakeCredentials("t", EU))
        with (
            patch.object(pls, "PUSH_LIBRARY_AVAILABLE", True),
            patch.object(pls, "SaicPushClient", client_class),
            patch.object(pls, "push_app_for_region", None),
            patch.object(pls, "push_app_for", None),
        ):
            await listener.async_prepare()
        self.assertNotIn("push_app", made[0].kwargs)

    async def test_the_app_is_chosen_by_tenant_and_region(self):
        asked = []
        await self._prepare("au", None, tenant="459771", asked=asked)
        self.assertEqual(asked, [("au", "459771")])

    async def test_a_0_11_library_still_chooses_by_region(self):
        listener = pls.PushListener(
            FakeHass(), ("a", "AU"), asyncio.Lock(), region_code="au", tenant_id="459771"
        )
        listener._store_instance = FakeStore(None)
        client_class, made = _push_client_class(FakeCredentials("t", AU))
        with (
            patch.object(pls, "PUSH_LIBRARY_AVAILABLE", True),
            patch.object(pls, "SaicPushClient", client_class),
            patch.object(pls, "push_app_for_region", _apps),
            patch.object(pls, "push_app_for", None),
        ):
            await listener.async_prepare()
        self.assertIs(made[0].kwargs["push_app"], AU)


class LoginSuffixTests(unittest.TestCase):
    def test_sent_with_the_push_token(self):
        source = (PKG / "api.py").read_text()
        self.assertIn(
            "            config.push_token = self.push_token\n"
            "            if self.push_device_suffix:\n"
            "                config.push_device_suffix = self.push_device_suffix\n",
            source,
        )

    def test_set_on_the_client_before_login(self):
        source = (PKG / "__init__.py").read_text()
        self.assertIn(
            "                client.push_device_suffix = _push_device_suffix(entry)\n"
            "                client.push_token = await push_listener.async_prepare()",
            source,
        )

    def test_changing_it_reloads(self):
        source = (PKG / "__init__.py").read_text()
        self.assertIn("client.push_device_suffix != _push_device_suffix(entry)", source)

    def test_in_configure_blank_by_default(self):
        source = (PKG / "config_flow.py").read_text()
        self.assertIn('"suggested_value": _shown_push_suffix(self.options)', source)
        const = (PKG / "const.py").read_text()
        self.assertIn('DEFAULT_PUSH_DEVICE_SUFFIX = ""', const)
        self.assertIn('LEGACY_PUSH_DEVICE_SUFFIX = "europecar"', const)

    def test_blank_is_dropped_on_save(self):
        source = (PKG / "config_flow.py").read_text()
        self.assertIn(
            'if not str(user_input.get(CONF_PUSH_DEVICE_SUFFIX) or "").strip():\n'
            "                user_input.pop(CONF_PUSH_DEVICE_SUFFIX, None)",
            source,
        )

    def test_text_in_every_language(self):
        for path in sorted((PKG / "translations").glob("*.json")):
            init = json.loads(path.read_text())["options"]["step"]["init"]
            self.assertIn("push_device_suffix", init["data"], path.name)
            text = init["data_description"]["push_device_suffix"]
            self.assertIn("europecar", text, path.name)
            for suffix in ("au ", "sacar", "israel", "turkey", "AndroidThaiBom3"):
                self.assertIn(suffix, text, path.name)


class HelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_setup

        cls.init = test_setup._load_integration_module(MagicMock())

    def _entry(self, data=None, options=None):
        return NS(data=data or {}, options=options or {})

    def test_region_code(self):
        self.assertEqual(self.init._region_code(self._entry({"region": "Australia"})), "au")
        self.assertEqual(self.init._region_code(self._entry({"region": "EU"})), "eu")
        self.assertEqual(self.init._region_code(self._entry({"region": "Somewhere"})), "eu")
        self.assertEqual(
            self.init._region_code(self._entry({"region": "Custom", "region_code": "au"})), "au"
        )

    def test_tenant(self):
        tenant = self.init._tenant_id
        self.assertEqual(tenant(self._entry({"region": "EU"})), "459771")
        self.assertEqual(tenant(self._entry({"region": "Custom", "tenant_id": " 590224 "})), "590224")
        self.assertEqual(tenant(self._entry({"region": "Custom", "tenant_id": ""})), "459771")

    def test_listener_gets_the_tenant(self):
        source = (PKG / "__init__.py").read_text()
        self.assertIn("tenant_id=_tenant_id(entry)", source)

    def test_suffix(self):
        suffix = self.init._push_device_suffix
        self.assertIsNone(suffix(self._entry()))
        self.assertIsNone(suffix(self._entry(options={"push_device_suffix": "  "})))
        self.assertEqual(suffix(self._entry(options={"push_device_suffix": " au car "})), "aucar")
        self.assertEqual(suffix(self._entry(options={"push_device_suffix": "au"})), "au")
        # beta04's saved default counts as automatic (Australia gets au).
        self.assertIsNone(suffix(self._entry(options={"push_device_suffix": "europecar"})))
        self.assertIsNone(suffix(self._entry(options={"push_device_suffix": " EuropeCar "})))

    def test_needs_the_library_with_push_apps(self):
        manifest = json.loads((PKG / "manifest.json").read_text())
        self.assertIn("mg-saic-client==0.15.0", manifest["requirements"])


if __name__ == "__main__":
    unittest.main()
