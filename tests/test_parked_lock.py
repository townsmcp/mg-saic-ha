"""Parked cache checks through the coordinator's timer and refresh paths."""

import asyncio
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import test_setup_and_config_flow  # noqa: F401 - installs HA stubs

coord = sys.modules["mg_saic.coordinator"]
Coordinator = coord.SAICMGDataUpdateCoordinator
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
EPOCH = int(NOW.timestamp()) - 3600


def status(epoch, lock, *, door=0):
    return SimpleNamespace(
        statusTime=epoch,
        basicVehicleStatus=SimpleNamespace(
            lockStatus=lock, driverDoor=door, passengerDoor=0,
            rearLeftDoor=0, rearRightDoor=0, powerMode=0,
        ),
    )


class ParkedLockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = NOW
        self.timers = []
        clock = self

        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.now

        self.enterContext(patch.object(coord, "datetime", FakeDatetime))
        self.enterContext(patch.object(coord, "async_call_later", self.schedule))

    def schedule(self, _hass, delay, callback):
        cancel = MagicMock()
        self.timers.append((delay, callback, cancel))
        return cancel

    def car(self, *, enabled=True, lock=1, door=0, vin="TESTVIN"):
        car = Coordinator.__new__(Coordinator)
        car.hass = object()
        car.vin = vin
        car.client = SimpleNamespace(get_cached_vehicle_status=AsyncMock())
        car.config_entry = SimpleNamespace(
            async_create_background_task=lambda hass, coro, name: asyncio.create_task(coro),
        )
        car._api_lock = asyncio.Lock()
        car.is_powered_on = car.holiday_mode = car.quiet_hours = False
        car._shutdown_refresh_task = car._action_refresh_task = car._unsub_refresh = None
        car._action_refresh_generation = 0
        car.data = {"status": status(EPOCH, lock, door=door)}
        car._run_update_cycle = AsyncMock(return_value=car.data)
        car._remember_parked_status(car.data["status"])
        car._set_parked_lock_watch(enabled)
        self.addAsyncCleanup(car.async_shutdown)
        return car

    async def check(self, car, epoch, lock):
        self.now += timedelta(seconds=30)
        car.client.get_cached_vehicle_status.return_value = SimpleNamespace(
            statusTime=epoch, basicVehicleStatus={"lockStatus": lock},
        )
        car.request_parked_lock_check()
        if getattr(car, "_parked_lock_task", None):
            await car._parked_lock_task

    async def test_locked_car_is_checked_every_two_minutes_for_hours(self):
        car = self.car()
        for _ in range(90):
            delay, tick, _cancel = self.timers[-1]
            self.assertEqual(delay, 120)
            self.now += timedelta(seconds=delay)
            tick(self.now)
            await car._parked_lock_task
        self.assertEqual(car.client.get_cached_vehicle_status.await_count, 90)
        car._run_update_cycle.assert_not_awaited()

    async def test_startup_disagreement_and_both_lock_directions(self):
        car = self.car()
        await self.check(car, EPOCH + 1, 0)
        car._remember_parked_status(status(EPOCH + 1, 0))
        await self.check(car, EPOCH + 2, 1)
        self.assertEqual(car._run_update_cycle.await_count, 2)
        self.assertEqual(car.data["status"].basicVehicleStatus.lockStatus, 1)

    async def test_stale_full_does_not_repeat_conflict_even_as_cache_advances(self):
        car = self.car()
        for offset in (1, 1, 2, 3):
            await self.check(car, EPOCH + offset, 0)
            car._remember_parked_status(status(EPOCH + offset, 1))
        car._run_update_cycle.assert_awaited_once()
        await self.check(car, EPOCH + 4, 1)
        await self.check(car, EPOCH + 5, 0)
        self.assertEqual(car._run_update_cycle.await_count, 2)

    async def test_open_door_confirmation_is_once_per_episode(self):
        car = self.car(lock=0, door=1)
        await self.check(car, EPOCH + 1, 0)
        await self.check(car, EPOCH + 2, 0)
        car._remember_parked_status(status(EPOCH + 3, 0))
        car._remember_parked_status(status(EPOCH + 4, 0, door=1))
        await self.check(car, EPOCH + 5, 0)
        self.assertEqual(car._run_update_cycle.await_count, 2)

    async def test_invalid_or_nonadvancing_timestamps_do_not_refresh(self):
        car = self.car()
        for stamp in (None, True, float("inf"), float("nan"), EPOCH, NOW.timestamp() + 3600):
            await self.check(car, stamp, 0)
        car._run_update_cycle.assert_not_awaited()
        car._parked_lock_status = None
        car._remember_parked_status(status(NOW.timestamp() + 1, 1))
        await self.check(car, EPOCH + 3, 0)
        car._run_update_cycle.assert_not_awaited()

    async def test_pending_reads_coalesce_and_recheck_eligibility_under_lock(self):
        car = self.car()
        async with car._api_lock:
            car.request_parked_lock_check()
            task = car._parked_lock_task
            car.request_parked_lock_check()
            self.assertIs(car._parked_lock_task, task)
            await asyncio.sleep(0)
            car.holiday_mode = True
        await task
        car.client.get_cached_vehicle_status.assert_not_awaited()

    async def test_disabled_quiet_driving_and_shutdown_skip_reads(self):
        car = self.car(enabled=False)
        self.assertEqual(self.timers, [])
        await self.check(car, EPOCH + 1, 0)
        car._set_parked_lock_watch(True)
        car.quiet_hours, car.live_polling = True, False
        await self.check(car, EPOCH + 1, 0)
        car.live_polling = True
        car.is_powered_on = True
        await self.check(car, EPOCH + 1, 0)
        car.is_powered_on = False
        car._shutdown_refresh_task = asyncio.create_task(asyncio.sleep(100))
        await self.check(car, EPOCH + 1, 0)
        car.client.get_cached_vehicle_status.assert_not_awaited()

    async def test_two_cars_and_disable_cleanup(self):
        first, second = self.car(), self.car(vin="OTHERVIN")
        first.request_parked_lock_check()
        task = first._parked_lock_task
        first._set_parked_lock_watch(False)
        await asyncio.gather(task, return_exceptions=True)
        self.timers[0][2].assert_called_once()
        await self.check(second, EPOCH + 1, 0)
        second.client.get_cached_vehicle_status.assert_awaited_once_with("OTHERVIN")
        second._run_update_cycle.assert_awaited_once()
        first._run_update_cycle.assert_not_awaited()

    def live_cycle(self):
        car = self.car()
        car.is_initial_setup = False
        car.config_entry.data = {"vin": car.vin}
        car.data["info"] = [SimpleNamespace(vin=car.vin)]
        car.vehicle_type = "ICE"
        car.has_sunroof = car.has_heated_seats = car.has_rear_heated_seats = False
        car.has_battery_heating = car.has_steering_wheel_heat = car.has_window_control = False
        car.is_charging = False
        car.last_powered_on_time = car.last_powered_off_time = car.last_vehicle_activity = None
        car.update_interval = timedelta(hours=2)
        car.next_update_time = NOW + timedelta(hours=1)
        car._last_status_time = EPOCH
        car._update_state = MagicMock(side_effect=lambda _: car._start_shutdown_refresh_sequence())
        car._adjust_update_interval = MagicMock()
        car._is_generic_response_vehicle_status = MagicMock(return_value=False)
        car._update_reachability_after_poll = MagicMock()
        car._maybe_send_abrp = AsyncMock()
        car.client.saic_api = SimpleNamespace(get_vehicle_status=AsyncMock())

        async def make_call(read, vin):
            return await read(vin)

        def publish(data):
            car.data = data
            car._schedule_refresh()

        car.client._make_api_call = make_call
        car.async_set_updated_data = MagicMock(side_effect=publish)
        del car._run_update_cycle
        return car

    async def test_confirmation_publishes_full_status_and_keeps_cadence(self):
        car = self.live_cycle()
        full = status(EPOCH + 1, 0)
        car.client.saic_api.get_vehicle_status.return_value = full
        await self.check(car, EPOCH + 1, 0)
        car.client.saic_api.get_vehicle_status.assert_awaited_once_with(car.vin)
        self.assertIs(car.data["status"], full)
        self.assertIsNone(car._shutdown_refresh_task)
        car._adjust_update_interval.assert_not_called()
        car._maybe_send_abrp.assert_not_awaited()
        self.assertEqual(car.next_update_time, NOW + timedelta(hours=1))

    async def test_newer_full_that_still_predates_evidence_is_not_published(self):
        car = self.live_cycle()
        old = car.data["status"]
        car.client.saic_api.get_vehicle_status.return_value = status(EPOCH + 1, 0)
        await self.check(car, EPOCH + 2, 0)
        await self.check(car, EPOCH + 3, 0)
        car.client.saic_api.get_vehicle_status.assert_awaited_once_with(car.vin)
        self.assertIs(car.data["status"], old)

    async def test_quiet_during_reauthentication_blocks_live_retry(self):
        car = self.live_cycle()
        old = car.data["status"]

        async def auth_retry(read, vin):
            await read(vin)
            car.quiet_hours, car.live_polling = True, False
            return await read(vin)

        car.client._make_api_call = auth_retry
        await self.check(car, EPOCH + 1, 0)
        car.client.saic_api.get_vehicle_status.assert_awaited_once_with(car.vin)
        self.assertIs(car.data["status"], old)

    async def test_india_never_arms_the_watch(self):
        car = self.car(enabled=False)
        car.client._india_backend = True
        car._set_parked_lock_watch(True)
        await self.check(car, EPOCH + 1, 0)
        self.assertEqual(self.timers, [])
        car.client.get_cached_vehicle_status.assert_not_awaited()

    async def test_live_polling_off_blocks_push_and_timer(self):
        car = self.car()
        car.live_polling = False
        self.timers[-1][1](self.now)
        await self.check(car, EPOCH + 1, 0)
        car.client.get_cached_vehicle_status.assert_not_awaited()

    async def test_pushes_and_timer_share_a_rate_limit(self):
        car = self.car()
        await self.check(car, EPOCH + 1, 1)
        self.timers[-1][1](self.now)
        self.assertFalse(car.request_parked_lock_check())
        self.now += timedelta(seconds=29)
        self.assertFalse(car.request_parked_lock_check())
        self.now += timedelta(seconds=1)
        self.assertTrue(car.request_parked_lock_check())
        await car._parked_lock_task
        self.assertEqual(car.client.get_cached_vehicle_status.await_count, 2)

    async def test_stale_confirmation_preserves_availability_and_retries_only_once(self):
        car = self.live_cycle()
        car.last_update_success = False
        car.client.saic_api.get_vehicle_status.return_value = status(EPOCH, 1)
        for i in range(12):
            await self.check(car, EPOCH + 1 + i, 0)
            self.now += timedelta(seconds=120)
        self.assertEqual(car.client.saic_api.get_vehicle_status.await_count, 2)
        self.assertFalse(car.last_update_success)
        car.async_set_updated_data.assert_not_called()

    async def test_full_status_overrules_cache_without_repeated_wakes(self):
        car = self.live_cycle()
        car.client.saic_api.get_vehicle_status.return_value = status(EPOCH + 1, 1)
        await self.check(car, EPOCH + 1, 0)
        self.now += timedelta(hours=1)
        await self.check(car, EPOCH + 2, 0)
        car.client.saic_api.get_vehicle_status.assert_awaited_once()
        car.async_set_updated_data.assert_called_once()

    async def test_older_conflict_after_newer_matching_cache_is_ignored(self):
        car = self.car()
        await self.check(car, EPOCH + 5, 1)
        await self.check(car, EPOCH + 4, 0)
        car._run_update_cycle.assert_not_awaited()

    async def test_regular_confirmation_cancels_retry_without_rearming_conflict(self):
        car = self.car()
        await self.check(car, EPOCH + 1, 0)
        car._remember_parked_status(status(EPOCH + 2, 1))
        self.now += timedelta(minutes=11)
        await self.check(car, EPOCH + 3, 0)
        car._run_update_cycle.assert_awaited_once()

    async def test_unload_cancels_pending_read_and_timer(self):
        car = self.car()
        started = asyncio.Event()

        async def hold(_vin):
            started.set()
            await asyncio.Future()

        car.client.get_cached_vehicle_status.side_effect = hold
        car.request_parked_lock_check()
        await started.wait()
        await car.async_shutdown()
        self.assertTrue(car._parked_lock_task.cancelled())
        self.timers[-1][2].assert_called_once()
        car._run_update_cycle.assert_not_awaited()
