"""A request that finds its session ended is retried on the new one.

SAIC keeps one session per account, so a login elsewhere ends ours. Every
login makes a new SaicApi, but the retry used to go to the old, logged-out
one: the first command after losing the session always failed. The old one's
HTTP client was also never closed.
"""

import asyncio
import unittest
from unittest.mock import patch

import test_setup_and_config_flow  # noqa: F401 - stubs Home Assistant and voluptuous
from test_command_error_classification import API, _run


class LoggedOut(Exception):
    return_code = 401
    saic_message = "Unauthorized"
    is_logged_out = True


class FakeCloud:
    """SAIC's side: only the most recent login is valid."""

    def __init__(self):
        self.sessions = []
        self.valid = None
        self.hold = None  # an Event that slow_command waits for
        self.refuse_logins = False

    def new_session(self, _config):
        session = FakeSaicApi(self)
        self.sessions.append(session)
        return session


class FakeSaicApi:
    def __init__(self, cloud):
        self.cloud = cloud
        self.is_logged_in = False
        self.closed = False
        self.calls = 0

    async def login(self):
        if self.cloud.refuse_logins:
            raise Exception("login refused")
        self.is_logged_in = True
        self.cloud.valid = self

    async def close(self):
        self.closed = True

    async def lock_vehicle(self, vin):
        self.calls += 1
        if self.cloud.valid is not self:
            self.is_logged_in = False
            raise LoggedOut()
        return vin

    async def slow_command(self):
        await self.cloud.hold.wait()
        if self.closed:
            raise RuntimeError("connection closed under a running request")
        return "done"


class ReloginTests(unittest.TestCase):
    def setUp(self):
        self.cloud = FakeCloud()
        patcher = patch.object(API, "SaicApi", self.cloud.new_session)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run_with_client(self, scenario):
        async def run():
            client = API.SAICMGAPIClient("user@example.com", "hunter2", region="EU")
            await client.login()
            return await scenario(client)

        return _run(run())

    def test_first_command_after_the_session_is_taken_succeeds(self):
        async def scenario(client):
            self.cloud.valid = None  # someone else logged in
            return await client._make_api_call(client.saic_api.lock_vehicle, "VIN1")

        self.assertEqual(self._run_with_client(scenario), "VIN1")
        old, new = self.cloud.sessions
        self.assertEqual((old.calls, new.calls), (1, 1))

    def test_first_command_after_the_token_expired_uses_the_new_session(self):
        async def scenario(client):
            client.saic_api.is_logged_in = False
            return await client._make_api_call(client.saic_api.lock_vehicle, "VIN1")

        self.assertEqual(self._run_with_client(scenario), "VIN1")
        old, new = self.cloud.sessions
        self.assertEqual((old.calls, new.calls), (0, 1))

    def test_replaced_sessions_are_closed(self):
        async def scenario(client):
            await client.login()
            await client.async_bind_push_token("token")

        self._run_with_client(scenario)
        self.assertEqual([s.closed for s in self.cloud.sessions], [True, True, False])

    def test_replaced_session_is_closed_when_the_new_login_fails(self):
        async def scenario(client):
            self.cloud.refuse_logins = True
            with self.assertRaises(Exception):
                await client.login()

        self._run_with_client(scenario)
        self.assertEqual([s.closed for s in self.cloud.sessions], [True, False])

    def test_a_login_does_not_cut_off_a_running_command(self):
        async def scenario(client):
            self.cloud.hold = asyncio.Event()
            old = client.saic_api
            command = asyncio.create_task(client._make_api_call(old.slow_command))
            await asyncio.sleep(0)
            await client.login()
            self.assertFalse(old.closed)
            self.cloud.hold.set()
            self.assertEqual(await command, "done")
            self.assertTrue(old.closed)

        self._run_with_client(scenario)


if __name__ == "__main__":
    unittest.main()
