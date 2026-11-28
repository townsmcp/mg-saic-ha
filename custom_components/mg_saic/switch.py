# File: switch.py

from homeassistant.components.switch import SwitchEntity
from homeassistant.components.climate import HVACMode
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from .api import CommandsLimitReachedException, VehicleNotLockedException
from .backends import Feature
from .logic import (
    battery_heating_reason,
    battery_heating_refusal,
    charging_data_for_controls,
    is_battery_heating,
    status_for_controls,
)
from .const import (
    DOMAIN,
    LOGGER,
    CHARGING_STATUS_CODES,
)
from .errors import is_india_backend, is_vehicle_unreachable, raise_india_command_error
from .utils import create_device_info


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up MG SAIC switches."""
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]
    client = hass.data[DOMAIN][entry.entry_id]

    if not coordinator.data.get("info"):
        LOGGER.error("Vehicle info is not available. Switches cannot be set up.")
        return

    vin_info = coordinator.vin_info
    vin = vin_info.vin

    switches = []

    # Air Conditioning on/off — a plain switch mirroring the climate entity's
    # on/off state, created for every vehicle. Unlike a climate entity's HVAC
    # mode, a switch CAN be toggled by voice assistants, the MCP bridge and
    # automations, so this is what makes remote A/C reachable by those. It
    # delegates the actual command to the climate entity (single dispatch path).
    switches.append(SAICMGACSwitch(coordinator, client, entry, vin_info, vin))

    # Front Defrost Switch (backend-gated; not confirmed for all backends).
    # Also suppressed per-model when the car ignores the defrost command: the
    # MG3 Hybrid (#258) only honours start_ac and silently drops the
    # control_climate command that front defrost rides on.
    if coordinator.has_front_defrost and coordinator.backend_supports(
        Feature.FRONT_DEFROST
    ):
        switches.append(
            SAICMGFrontDefrostSwitch(coordinator, client, entry, vin_info, vin)
        )

    # Rear Window Defrost (backend-gated)
    if coordinator.backend_supports(Feature.REAR_WINDOW_HEAT):
        switches.append(
            SAICMGRearWindowDefrostSwitch(coordinator, client, entry, vin_info, vin)
        )

    # Sunroof Switch
    # NOTE: sunroof control and status are currently non-functional on tested
    # models. On the MGS6 EV, the SAIC API reports sunroofStatus=0 permanently
    # regardless of the physical roof position (confirmed by capture, 2026-07),
    # and no working control command has been identified. The has_sunroof option
    # is therefore off by default and effectively experimental — it is retained
    # so existing users who enabled it keep their entities, and so it can be
    # re-tested if MG adds sunroof support to the iSmart app in future.
    if coordinator.has_sunroof:
        switches.append(SAICMGSunroofSwitch(coordinator, client, entry, vin_info, vin))
    else:
        LOGGER.debug(f"Sunroof switch not created for VIN {vin}.")

    # Heated Seats Switches (if applicable)
    # Front seats: switch turns the seat on at the level chosen in its Level
    # select (defaulting to Low if the select is Off); off sends level 0.
    # Rear seats: simple on/off (on sends REAR_SEAT_ON_LEVEL).
    if coordinator.has_heated_seats:
        # Front seats: always created when heated seats are enabled.
        switches.extend(
            [
                SAICMGHeatedSeatSwitch(
                    coordinator, client, entry, vin_info, vin,
                    "Front Left", "front_left", "frontLeftSeatHeatLevel", "front",
                ),
                SAICMGHeatedSeatSwitch(
                    coordinator, client, entry, vin_info, vin,
                    "Front Right", "front_right", "frontRightSeatHeatLevel", "front",
                ),
            ]
        )

        # Rear seats: gated behind a SEPARATE user option, because the vehicle
        # status cannot tell us whether rear heated seats are fitted — a car
        # WITH rear heated seats reports secondRow*SeatHeatLevel = 0 when they
        # are off, which is identical to a car without them (confirmed from
        # MGS6 captures). So we cannot auto-detect and must let the user opt in.
        # Also backend-gated: the India TAP backend does not support rear-seat
        # control (its client raises for rear seats), so HEATED_SEATS_REAR is
        # omitted from INDIA_FEATURES and this block is skipped for India.
        if coordinator.has_rear_heated_seats and coordinator.backend_supports(
            Feature.HEATED_SEATS_REAR
        ):
            switches.extend(
                [
                    SAICMGHeatedSeatSwitch(
                        coordinator, client, entry, vin_info, vin,
                        "Rear Left", "rear_left", "secondRowLeftSeatHeatLevel", "rear",
                    ),
                    SAICMGHeatedSeatSwitch(
                        coordinator, client, entry, vin_info, vin,
                        "Rear Right", "rear_right", "secondRowRightSeatHeatLevel", "rear",
                    ),
                ]
            )
        else:
            LOGGER.debug(
                f"Rear heated seat switches not created for VIN {vin} "
                f"(has_rear_heated_seats="
                f"{getattr(coordinator, 'has_rear_heated_seats', False)})."
            )
    else:
        LOGGER.debug(f"Heated seats switch not created for VIN {vin}.")

    # Heated Steering Wheel (if applicable; backend-gated)
    if getattr(
        coordinator, "has_steering_wheel_heat", False
    ) and coordinator.backend_supports(Feature.STEERING_WHEEL_HEAT):
        switches.append(
            SAICMGSteeringWheelHeatSwitch(coordinator, client, entry, vin_info, vin)
        )

    # Charging Switches (for BEV and PHEV; each backend-gated per feature)
    if coordinator.vehicle_type in ["BEV", "PHEV"]:
        if coordinator.backend_supports(Feature.CHARGING_CONTROL):
            switches.append(
                SAICMGChargingSwitch(coordinator, client, entry, vin_info, vin)
            )
        if coordinator.backend_supports(Feature.CHARGING_PORT_LOCK):
            switches.append(
                SAICMGChargingPortLockSwitch(coordinator, client, entry, vin_info, vin)
            )

        # Check if battery heating is supported
        if coordinator.has_battery_heating and coordinator.backend_supports(
            Feature.BATTERY_HEATING
        ):
            switches.append(
                SAICMGBatteryHeatingSwitch(coordinator, client, entry, vin_info, vin)
            )
            switches.append(
                SAICMGBatteryHeatingScheduleSwitch(
                    coordinator, client, entry, vin_info, vin
                )
            )
        else:
            LOGGER.debug(f"Battery heating switch not created for VIN {vin}.")

    # Holiday mode switch — always available; it only changes polling cadence,
    # so it is backend-agnostic (works for both global and India accounts).
    switches.append(SAICMGHolidayModeSwitch(coordinator, entry, vin_info, vin))
    switches.append(SAICMGHolidayFullyQuietSwitch(coordinator, entry, vin_info, vin))
    if getattr(coordinator, "quiet_hours", False):
        switches.append(
            SAICMGQuietChargingSwitch(coordinator, entry, vin_info, vin)
        )
    # Negative Charging Values (#442): only when ticked in the options.
    if getattr(coordinator, "negative_charging_switch", False):
        switches.append(
            SAICMGNegativeChargingValuesSwitch(coordinator, entry, vin_info, vin)
        )

    async_add_entities(switches)


class SAICMGVehicleSwitch(CoordinatorEntity, SwitchEntity):
    """Base class for MG SAIC switches."""

    def __init__(self, coordinator, client, entry, vin_info, vin, name, icon):
        """Initialize the switch."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} {name}"
        self._attr_unique_id = (
            f"{entry.entry_id}_{vin}_{name.replace(' ', '_').lower()}_switch"
        )
        self._attr_icon = icon

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    async def async_turn_on(self, **kwargs):
        """Turn the switch on."""
        raise NotImplementedError()

    async def async_turn_off(self, **kwargs):
        """Turn the switch off."""
        raise NotImplementedError()

    @property
    def is_on(self):
        """Return true if the switch is on."""
        raise NotImplementedError()

    @property
    def available(self):
        """Return True if the switch entity is available."""
        return (
            self.coordinator.last_update_success
            and status_for_controls(self.coordinator) is not None
        )


class SAICMGBatteryHeatingSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to control battery heating."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Battery Heating switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Battery Heating"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_battery_heating_switch"
        self._attr_icon = "mdi:heat-wave"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if battery heating is active.

        Unknown (None) when the latest poll got no charging data: whether it
        is heating is a live state, so the last answer isn't shown as
        current. The switch stays usable (#419).
        """
        charging_data = self.coordinator.data.get("charging")
        if charging_data is None:
            return None
        if charging_data:
            chrgMgmtData = getattr(charging_data, "chrgMgmtData", None)
            if chrgMgmtData:
                # bmsPTCHeatReqDspCmd, 1 = heating. This read bmsPTCHeatResp,
                # which is the stop reason, so it never showed on (#487).
                return is_battery_heating(chrgMgmtData)
        return False

    @property
    def extra_state_attributes(self):
        """Why heating stopped or the car declined it, when it says."""
        attrs = {}
        charging_data = (self.coordinator.data or {}).get("charging")
        chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        stop = battery_heating_reason(getattr(chrg, "bmsPTCHeatResp", None))
        if stop:
            attrs["stop_reason"] = stop
        refusal = getattr(self, "_last_refusal", None)
        if refusal:
            attrs["last_refusal_reason"], attrs["last_refusal_time"] = refusal
        return attrs

    @property
    def available(self):
        """Return True if the switch entity is available."""
        return (
            self.coordinator.last_update_success
            and charging_data_for_controls(self.coordinator) is not None
        )

    async def async_turn_on(self, **kwargs):
        """Start battery heating."""
        try:
            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.battery_heating_long_interval

            response = await self._client.send_vehicle_charging_ptc_heat(
                self._vin, "start"
            )
            refusal = battery_heating_refusal(response)
            if refusal:
                # Accepted by SAIC, declined by the car (#487): say so, like
                # any other failed command, without raising.
                LOGGER.warning(
                    "Battery heating not started for VIN %s: %s", self._vin, refusal
                )
                self._last_refusal = (refusal, dt_util.utcnow().isoformat())
                self.coordinator.record_command_error(
                    "Error starting battery heating",
                    f"Battery heating declined: {refusal}",
                )
            else:
                LOGGER.info("Battery heating started for VIN: %s", self._vin)
            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error starting battery heating for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error starting battery heating", e)

    async def async_turn_off(self, **kwargs):
        """Stop battery heating."""
        try:
            await self._client.send_vehicle_charging_ptc_heat(self._vin, "stop")
            LOGGER.info("Battery heating stopped for VIN: %s", self._vin)
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error stopping battery heating for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error stopping battery heating", e)


class SAICMGBatteryHeatingScheduleSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to enable or disable the scheduled battery heating."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Battery Heating Schedule switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Battery Heating Schedule"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_battery_heating_schedule_switch"
        self._attr_icon = "mdi:calendar-clock"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if a battery heating schedule is enabled."""
        schedule = self.coordinator.data.get("battery_heating_schedule")
        if schedule is not None:
            return bool(getattr(schedule, "is_enabled", False))
        return False

    @property
    def available(self):
        """Return True if the switch entity is available."""
        return (
            self.coordinator.last_update_success
            and self.coordinator.data.get("battery_heating_schedule") is not None
        )

    def _resolve_start_time(self):
        """Determine the start time to send when enabling the schedule."""
        pending = self.coordinator.battery_heating_pending_time
        if pending is not None:
            return pending
        schedule = self.coordinator.data.get("battery_heating_schedule")
        if schedule is not None and getattr(schedule, "startTime", 0):
            try:
                decoded = schedule.decode_start_time(dt_util.get_default_time_zone())
                if decoded is not None:
                    return decoded
            except Exception:  # noqa: BLE001
                pass
        from .time import DEFAULT_BATTERY_HEATING_START

        return DEFAULT_BATTERY_HEATING_START

    async def async_turn_on(self, **kwargs):
        """Enable the battery heating schedule."""
        try:
            start_time = self._resolve_start_time()
            await self._client.enable_battery_heating_schedule(
                self._vin, start_time, dt_util.get_default_time_zone()
            )
            LOGGER.info(
                "Battery heating schedule enabled at %s for VIN: %s",
                start_time,
                self._vin,
            )
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error enabling battery heating schedule for VIN %s: %s", self._vin, e
            )
            self.coordinator.record_command_error(
                "Error enabling battery heating schedule", e
            )

    async def async_turn_off(self, **kwargs):
        """Disable the battery heating schedule."""
        try:
            await self._client.disable_battery_heating_schedule(self._vin)
            LOGGER.info(
                "Battery heating schedule disabled for VIN: %s", self._vin
            )
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error disabling battery heating schedule for VIN %s: %s", self._vin, e
            )
            self.coordinator.record_command_error(
                "Error disabling battery heating schedule", e
            )


class SAICMGChargingPortLockSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to control the charging port lock (lock/unlock)."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Charging Port Lock switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Charging Port Lock"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_charging_port_lock_switch"
        self._attr_icon = "mdi:lock"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if the charging port is locked."""
        charging_data = charging_data_for_controls(self.coordinator)
        if charging_data:
            lock_status = getattr(
                charging_data.chrgMgmtData, "ccuEleccLckCtrlDspCmd", None
            )
            # 1 locked, 2 unlocked: confirmed on an MGS6 against the iSmart
            # app's lock / unlock (8 Nov 2026).
            return lock_status == 1
        return False

    async def async_turn_on(self, **kwargs):
        """Lock the charging port."""
        try:
            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.charging_port_lock_long_interval

            await self._client.control_charging_port_lock(self._vin, unlock=False)
            LOGGER.info("Charging port locked for VIN: %s", self._vin)
            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error locking charging port for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error locking charging port", e)

    async def async_turn_off(self, **kwargs):
        """Unlock the charging port."""
        try:
            await self._client.control_charging_port_lock(self._vin, unlock=True)
            LOGGER.info("Charging port unlocked for VIN: %s", self._vin)
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error unlocking charging port for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error unlocking charging port", e)


class SAICMGChargingSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to control vehicle charging."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Charging switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Charging"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_charging_switch"
        self._attr_icon = "mdi:ev-station"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if charging is active.

        Unknown (None) when the latest poll got no charging data, rather than
        the last answer: whether it is charging is a live state. The switch
        stays usable (#419). Off when the car's status says it isn't
        charging (#269), on when it says it is (#520).
        """
        charging_data = self.coordinator.data.get("charging")
        if charging_data is None:
            if getattr(self.coordinator, "charging_stopped_per_status", False) is True:
                return False
            if getattr(self.coordinator, "charging_per_status", False) is True:
                # The car's status says it's charging (#520).
                return True
            return None
        if charging_data:
            chrgMgmtData = getattr(charging_data, "chrgMgmtData", None)
            if chrgMgmtData:
                charging_status = getattr(chrgMgmtData, "bmsChrgSts", None)
                return charging_status in CHARGING_STATUS_CODES
        return False

    @property
    def available(self):
        """Return True if the switch entity is available."""
        return (
            self.coordinator.last_update_success
            and charging_data_for_controls(self.coordinator) is not None
        )

    async def async_turn_on(self, **kwargs):
        """Start charging."""
        try:
            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.charging_long_interval

            await self._client.send_vehicle_charging_control(self._vin, "start")
            LOGGER.info("Charging started for VIN: %s", self._vin)
            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error starting charging for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error starting charging", e)

    async def async_turn_off(self, **kwargs):
        """Stop charging."""
        try:
            await self._client.send_vehicle_charging_control(self._vin, "stop")
            LOGGER.info("Charging stopped for VIN: %s", self._vin)
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error stopping charging for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error stopping charging", e)


class SAICMGFrontDefrostSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to control the front defrost."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Front Defrost switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Front Defrost"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_front_defrost_switch"
        self._attr_icon = "mdi:car-defrost-front"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if front defrost is on."""
        status = status_for_controls(self.coordinator)
        if status:
            basic_status = getattr(status, "basicVehicleStatus", None)
            if basic_status:
                remote_climate_status = getattr(
                    basic_status, "remoteClimateStatus", None
                )
                return remote_climate_status == 5
        return False

    async def async_turn_on(self, **kwargs):
        """Start front defrost.

        The vehicle will not start front defrost while the AC is already
        running — the iSmart app blocks this client-side ("To turn on front
        defrost, please turn off AC Auto mode"), so we mirror that guard rather
        than sending a command the car ignores while still burning one of the
        vehicle's limited remote commands.

        The command itself always runs at a fixed 22°C: mode 5 with
        temperature index 8, as the iSmart app sends whatever its own
        temperature setting (capture 25 Nov 2026: slider at High, still 8).
        The AC flag follows the car's profile, as for every other climate
        command: off on the MGS6, whose app sends it off for defrost too.
        """
        try:
            if self.coordinator.is_climate_blocking_defrost():
                await self.coordinator.notify_front_defrost_blocked(
                    self._vin, "switch.front_defrost.turn_on"
                )
                return

            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.front_defrost_long_interval

            await self._client.start_front_defrost(
                self._vin, ac_flag=getattr(self.coordinator, "climate_ac_flag", True)
            )
            LOGGER.info("Front defrost started for VIN: %s", self._vin)
            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error starting front defrost for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error starting front defrost", e)

    async def async_turn_off(self, **kwargs):
        """Stop front defrost by stopping the AC."""
        try:
            await self._client.stop_ac(self._vin)
            LOGGER.info("Front defrost stopped (AC stopped) for VIN: %s", self._vin)
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error("Error stopping front defrost for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error stopping front defrost", e)


class SAICMGHeatedSeatSwitch(SAICMGVehicleSwitch):
    """On/off switch for a single heated seat, sent independently.

    Front seats: turning on applies the level chosen in the seat's Level select
    (SAICMGHeatedSeatLevelSelect), defaulting to Low (1) if the select is at
    Off. Turning off sends level 0.
    Rear seats: on sends REAR_SEAT_ON_LEVEL (3; the car then reports 1), off
    sends 0. No level select is used for rear seats.

    Each seat is sent via api.control_heated_seat (its own paramId), so toggling
    one seat never disturbs another.
    """

    def __init__(
        self, coordinator, client, entry, vin_info, vin,
        seat_name, seat_key, status_attr, seat_class,
    ):
        super().__init__(
            coordinator, client, entry, vin_info, vin,
            f"Heated Seat {seat_name}", "mdi:car-seat-heater",
        )
        self._seat_key = seat_key        # "front_left"/"front_right"/"rear_left"/"rear_right"
        self._status_attr = status_attr
        self._seat_class = seat_class    # "front" or "rear"
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Heated Seat {seat_name}"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_heated_seat_{seat_key}"
        self._attr_icon = "mdi:car-seat-heater"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def is_on(self):
        """Return true if this seat is heating (status level > 0)."""
        status = status_for_controls(self.coordinator)
        if status:
            basic_status = getattr(status, "basicVehicleStatus", None)
            if basic_status:
                level = getattr(basic_status, self._status_attr, None)
                if is_india_backend(getattr(self, "_client", None)) and level is None:
                    return None
                return (level or 0) > 0
        return None if is_india_backend(getattr(self, "_client", None)) else False

    @property
    def available(self):
        return (
            self.coordinator.last_update_success
            and status_for_controls(self.coordinator) is not None
        )

    def _on_level(self):
        """Determine the level to send when turning this seat on."""
        from .const import REAR_SEAT_ON_LEVEL

        if self._seat_class == "rear":
            return REAR_SEAT_ON_LEVEL
        # Front: use the pending select level; default to Low (1) if Off/unset.
        pending = self.coordinator.pending_seat_levels.get(self._seat_key)
        if not pending:  # None or 0
            pending = 1  # Low
            # Reflect the default back into the select so the UI stays truthful.
            if not is_india_backend(getattr(self, "_client", None)):
                self.coordinator.pending_seat_levels[self._seat_key] = 1
        return pending

    async def _apply(self, level):
        try:
            await self._client.control_heated_seat(self._vin, self._seat_key, level)
            if is_india_backend(getattr(self, "_client", None)):
                self.coordinator.pending_seat_levels[self._seat_key] = level
            LOGGER.info(
                "Heated seat %s set to level %d for VIN: %s",
                self._seat_key, level, self._vin,
            )
            await self.coordinator.schedule_action_refresh(
                self._vin,
                self.coordinator.after_action_delay,
                self.coordinator.heated_seats_long_interval,
            )
        except CommandsLimitReachedException as err:
            await self.coordinator.notify_command_limit_reached(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except VehicleNotLockedException as err:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except Exception as e:
            LOGGER.error(
                "Error setting heated seat %s for VIN %s: %s",
                self._seat_key, self._vin, e,
            )
            self.coordinator.record_command_error("Error controlling heated seat", e)
            raise_india_command_error(getattr(self, "_client", None), e)

    async def async_turn_on(self, **kwargs):
        await self._apply(self._on_level())
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        # Clear any pending front-seat level so the select returns to Off too.
        if self._seat_class == "front" and not is_india_backend(getattr(self, "_client", None)):
            self.coordinator.pending_seat_levels[self._seat_key] = 0
        await self._apply(0)
        self.async_write_ha_state()


# #463: an MG4 Electric (2023), whose iSmart app has no remote steering wheel
# heating, answers every steering wheel command with return code 4. Code 4 is
# also what any command gets when the car can't be reached, so this says
# "probably", and only the steering wheel switch uses it.
STEERING_WHEEL_CODE_4_HINT = (
    "The car didn't accept the steering wheel heating command (return code 4). "
    "This can happen if the car couldn't be reached. But if it happens every "
    "time while other commands work, your car probably doesn't support remote "
    "steering wheel heating, and you can untick Has Steering Wheel Heat in "
    "Configure."
)


def steering_wheel_error_message(error):
    """The message to log and record for a failed steering wheel command."""
    if is_vehicle_unreachable(error):
        return f"{STEERING_WHEEL_CODE_4_HINT} ({error})"
    return str(error)


class SAICMGSteeringWheelHeatSwitch(SAICMGVehicleSwitch):
    """On/off switch for the heated steering wheel.

    Sent by mg-saic-client's control_heated_steering_wheel (0.9.5+), which
    reproduces the command captured from decrypted iSmart app traffic
    (rvcReqType=8, paramId 24). Gated behind the has_steering_wheel_heat
    config option.
    """

    def __init__(self, coordinator, client, entry, vin_info, vin):
        super().__init__(
            coordinator, client, entry, vin_info, vin,
            "Heated Steering Wheel", "mdi:steering",
        )
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Heated Steering Wheel"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_heated_steering_wheel"
        self._attr_icon = "mdi:steering"
        self._device_info = create_device_info(coordinator, entry.entry_id)
        # Optimistic fallback used only when the car doesn't report a level
        # (see is_on). The car auto-offs after ~10 min.
        self._attr_is_on = False

    @property
    def device_info(self):
        return self._device_info

    def _reported_level(self):
        """Current steeringHeatLevel from the car, or None if not reported.

        0 = off, >0 = on (e.g. the MG4 EV URBAN reports 3 when active). Some
        cars report this reliably (#243); when they do, it's the source of
        truth for the switch state.
        """
        data = status_for_controls(self.coordinator)
        basic = getattr(data, "basicVehicleStatus", None) if data else None
        return getattr(basic, "steeringHeatLevel", None) if basic else None

    @property
    def is_on(self):
        # Prefer the car's reported level so the switch reflects reality —
        # e.g. when it was turned off in the iSmart app, or when an off command
        # didn't reach the car (return code 4). Fall back to the optimistic
        # commanded state only when the car doesn't report the field.
        level = self._reported_level()
        if level is not None:
            return level > 0
        return self._attr_is_on

    async def async_turn_on(self, **kwargs):
        try:
            await self._client.control_steering_wheel_heat(self._vin, True)
            self._attr_is_on = True
            self.async_write_ha_state()
            await self.coordinator.schedule_action_refresh(
                self._vin,
                self.coordinator.after_action_delay,
                self.coordinator.heated_seats_long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error turning on steering wheel heat for VIN %s: %s",
                self._vin,
                steering_wheel_error_message(e),
            )
            self.coordinator.record_command_error(
                "Error steering wheel heat", steering_wheel_error_message(e)
            )

    async def async_turn_off(self, **kwargs):
        try:
            await self._client.control_steering_wheel_heat(self._vin, False)
            self._attr_is_on = False
            self.async_write_ha_state()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error turning off steering wheel heat for VIN %s: %s",
                self._vin,
                steering_wheel_error_message(e),
            )
            self.coordinator.record_command_error(
                "Error steering wheel heat", steering_wheel_error_message(e)
            )


class SAICMGRearWindowDefrostSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to control the rear window defrost."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Rear Window Defrost switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Rear Window Defrost"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_rear_window_defrost_switch"
        self._attr_icon = "mdi:car-defrost-rear"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if rear window defrost is on."""
        status = status_for_controls(self.coordinator)
        if status:
            basic_status = getattr(status, "basicVehicleStatus", None)
            if basic_status:
                rear_window_heat_status = getattr(basic_status, "rmtHtdRrWndSt", None)
                return rear_window_heat_status == 1
        return False

    async def async_turn_on(self, **kwargs):
        """Turn the rear window defrost on."""
        try:
            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.rear_window_heat_long_interval

            await self._client.control_rear_window_heat(self._vin, "start")
            LOGGER.info("Rear window defrost turned on for VIN: %s", self._vin)
            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error turning on rear window defrost for VIN %s: %s", self._vin, e
            )
            self.coordinator.record_command_error(
                "Error turning on rear window defrost", e
            )

    async def async_turn_off(self, **kwargs):
        """Turn the rear window defrost off."""
        try:
            await self._client.control_rear_window_heat(self._vin, "stop")
            LOGGER.info("Rear window defrost turned off for VIN: %s", self._vin)
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error turning off rear window defrost for VIN %s: %s", self._vin, e
            )
            self.coordinator.record_command_error(
                "Error turning off rear window defrost", e
            )


class SAICMGSunroofSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to control the sunroof (open/close)."""

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Sunroof switch entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Sunroof"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_sunroof_switch"
        self._attr_icon = "mdi:car-select"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def is_on(self):
        """Return true if the sunroof is open."""
        status = status_for_controls(self.coordinator)
        if status:
            sunroof_status = getattr(status.basicVehicleStatus, "sunroofStatus", None)
            return sunroof_status == 1
        return False

    async def async_turn_on(self, **kwargs):
        """Open the sunroof."""
        try:
            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.sunroof_long_interval

            await self._client.control_sunroof(self._vin, "open")
            LOGGER.info("Sunroof opened for VIN: %s", self._vin)
            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except CommandsLimitReachedException as err:
            await self.coordinator.notify_command_limit_reached(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except VehicleNotLockedException as err:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except Exception as e:
            LOGGER.error("Error opening sunroof for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error opening sunroof", e)
            raise_india_command_error(getattr(self, "_client", None), e)

    async def async_turn_off(self, **kwargs):
        """Close the sunroof."""
        try:
            await self._client.control_sunroof(self._vin, "close")
            LOGGER.info("Sunroof closed for VIN: %s", self._vin)
            await self.coordinator.async_request_refresh()
        except CommandsLimitReachedException as err:
            await self.coordinator.notify_command_limit_reached(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except VehicleNotLockedException as err:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except Exception as e:
            LOGGER.error("Error closing sunroof for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error closing sunroof", e)
            raise_india_command_error(getattr(self, "_client", None), e)


class SAICMGHolidayModeSwitch(CoordinatorEntity, SwitchEntity):
    """Switch to enable/disable holiday mode (slow-polling override).

    Turning this on overrides the idle polling cadence with a much longer
    interval (default 12h, configurable) to minimise telematics wake-ups and,
    on PHEVs, reduce 12V parasitic drain while the car is left for a long time.
    It does NOT slow polling while the car is charging or powered on (those are
    deliberate — the user still wants updates then), and it does not modify the
    user's configured intervals — it is a runtime override only, persisted so it
    survives a restart. Toggle it off to return to normal polling.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, entry, vin_info, vin):
        """Initialize the holiday mode switch."""
        super().__init__(coordinator)
        self._vin = vin
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Holiday Mode"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_holiday_mode"
        self._attr_icon = "mdi:palm-tree"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def is_on(self):
        """Return true if holiday mode is enabled."""
        return bool(getattr(self.coordinator, "holiday_mode", False))

    @property
    def extra_state_attributes(self):
        """When it turns itself off, and whether it's fully quiet (#460)."""
        until = getattr(self.coordinator, "holiday_mode_until", None)
        return {
            "until": until.isoformat() if until is not None else None,
            "fully_quiet": bool(getattr(self.coordinator, "holiday_fully_quiet", False)),
        }

    @property
    def available(self):
        """Holiday mode is a local setting — available whenever the entry is."""
        return True

    async def async_turn_on(self, **kwargs):
        """Enable holiday mode."""
        await self.coordinator.async_set_holiday_mode(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        """Disable holiday mode."""
        await self.coordinator.async_set_holiday_mode(False)
        self.async_write_ha_state()


class SAICMGHolidayFullyQuietSwitch(CoordinatorEntity, SwitchEntity):
    """Holiday Mode Fully Quiet (#460).

    While Holiday Mode is on, this stops every live poll: none on a schedule,
    even with the car switched on or charging (someone else is driving it:
    a dealer visit, say), none from SAIC's messages, and none after the car is
    switched off. Update Vehicle Data and commands still reach the car. Asked
    for by @HarryFlatter after a dealer's T-Box reset, where Holiday Mode still
    polled each time the car was started and stopped. Does nothing while
    Holiday Mode is off.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, entry, vin_info, vin):
        super().__init__(coordinator)
        self._vin = vin
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Holiday Mode Fully Quiet"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_holiday_mode_fully_quiet"
        self._attr_icon = "mdi:volume-off"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def is_on(self):
        return bool(getattr(self.coordinator, "holiday_fully_quiet", False))

    @property
    def available(self):
        return True

    @property
    def extra_state_attributes(self):
        return {"active": bool(getattr(self.coordinator, "holiday_fully_quiet_active", False))}

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_holiday_fully_quiet(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_holiday_fully_quiet(False)
        self.async_write_ha_state()


class SAICMGNegativeChargingValuesSwitch(CoordinatorEntity, SwitchEntity):
    """Negative Charging Values (#442).

    On: Charging Power and Charging Current show negative values exactly as
    the car reports them, even while its Charging Status says charging. Off:
    under a charging status, negative readings show as 0 (small negatives
    around the start and end of a charge). V2X Discharging always shows them.

    An MG4 discharging 15-18 A through a two-way DC charger reported
    "Charging (DC)" the whole time, so both sensors read 0. Only present when
    "Negative charging values switch" is ticked in the integration's options.
    Only changes what the two sensors show; nothing is sent to the car.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, entry, vin_info, vin):
        super().__init__(coordinator)
        self._vin = vin
        self._attr_name = (
            f"{vin_info.brandName} {vin_info.modelName} Negative Charging Values"
        )
        self._attr_unique_id = f"{entry.entry_id}_{vin}_negative_charging_values"
        self._attr_icon = "mdi:battery-arrow-down"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def is_on(self):
        return bool(getattr(self.coordinator, "negative_charging_values", False))

    @property
    def available(self):
        """A local setting: available whenever the entry is."""
        return True

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_negative_charging_values(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_negative_charging_values(False)
        self.async_write_ha_state()


class SAICMGQuietChargingSwitch(CoordinatorEntity, SwitchEntity):
    """Quiet Charging (#269).

    On: quiet -- scheduled polls read SAIC's stored status instead of waking
    the car, with one live poll when a charge starts and one when it should
    have finished (see quiet_hours.py). Off: polling as normal. Quiet
    Charging Start turns it on and Quiet Charging End turns it off; the
    owner, or an automation, can flip it in between. Only present when
    Quiet charging is ticked in the integration's options.

    Named "Quiet Hours Live Polling", with on and off the other way round,
    in 1.4.0-beta1 to beta4: @HarryFlatter and James both read it backwards,
    and Harry suggested the name.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, entry, vin_info, vin):
        super().__init__(coordinator)
        self._vin = vin
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Quiet Charging"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_quiet_charging"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def icon(self):
        return "mdi:sleep" if self.is_on else "mdi:access-point"

    @property
    def is_on(self):
        """Quiet now: the coordinator's Live Polling is off."""
        return not bool(getattr(self.coordinator, "live_polling", True))

    @property
    def available(self):
        """A local setting: available whenever the entry is."""
        return True

    @property
    def extra_state_attributes(self):
        c = self.coordinator
        attrs = {
            "quiet_charging_start": f"{c.quiet_hours_start:%H:%M}",
            "quiet_charging_end": f"{c.quiet_hours_end:%H:%M}",
        }
        if c.quiet_hours_start == c.quiet_hours_end:
            # Equal times: all day, nothing flips it (#269).
            attrs["all_day"] = True
        charger = getattr(c, "quiet_charger_entity", None)
        if charger:
            attrs["charger_entity"] = charger
            charging = c._charger_charging() if hasattr(c, "_charger_charging") else None
            attrs["charger_says_charging"] = charging
        due = getattr(c, "quiet_finish_check_at", None)
        if due is not None:
            attrs["charge_finish_check_at"] = due.isoformat()
        last = getattr(c, "quiet_last_stored", None)
        if last:
            attrs["last_stored_status_read"] = last.get("read_at")
            attrs["stored_status_time"] = last.get("status_time")
            attrs["stored_charging_flag"] = last.get("charging_flag")
        return attrs

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_live_polling(False, reason="switched on")
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_live_polling(True, reason="switched off")
        self.async_write_ha_state()


class SAICMGACSwitch(CoordinatorEntity, SwitchEntity):
    """Air Conditioning on/off switch.

    A plain on/off control for the A/C so it can be operated by voice
    assistants, automations and the MCP bridge (all of which can toggle a
    switch but cannot set a climate entity's HVAC mode). It delegates the
    actual command to the climate entity, so command dispatch lives in exactly
    one place, and reflects the car's real state via remoteClimateStatus —
    keeping it in sync with the climate entity, mode select and temperature
    number.
    """

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Air Conditioning switch."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Air Conditioning"
        self._attr_unique_id = f"{entry.entry_id}_{vin}_ac_switch"
        self._attr_icon = "mdi:air-conditioner"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Unavailable whenever the climate entity is (no status from the car
        yet, or the update itself failing), so it mirrors the climate entity
        it controls."""
        climate = self.coordinator.climate_entity
        if climate is None:
            return False
        return climate.available

    @property
    def is_on(self):
        """Whether the A/C is on.

        Mirror the climate entity's reconciled hvac_mode rather than decoding
        remoteClimateStatus independently, so the switch can never disagree
        with the climate entity. (Decoding the raw status separately made the
        switch read "on" whenever the car reported a status we don't map — e.g.
        while the car is being driven — while the climate entity read Off.)
        """
        climate = self.coordinator.climate_entity
        if climate is None:
            return None
        mode = climate.hvac_mode
        if is_india_backend(getattr(self, "_client", None)) and mode is None:
            return None
        return mode != HVACMode.OFF

    async def async_turn_on(self, **kwargs):
        """Turn the A/C on at the current setpoint by delegating to the climate
        entity. The switch is the 'no mode' control, so it runs at whatever
        temperature is set (not a Cool/Heat extreme)."""
        climate = self.coordinator.climate_entity
        if climate is None:
            raise_india_command_error(getattr(self, "_client", None), ValueError("Climate entity not ready"))
            LOGGER.warning("Climate entity not ready; cannot turn the A/C on.")
            return
        await climate.async_turn_on()
        self.coordinator.async_update_listeners()

    async def async_turn_off(self, **kwargs):
        """Turn the A/C off by delegating to the climate entity."""
        climate = self.coordinator.climate_entity
        if climate is None:
            raise_india_command_error(getattr(self, "_client", None), ValueError("Climate entity not ready"))
            LOGGER.warning("Climate entity not ready; cannot turn the A/C off.")
            return
        await climate.async_set_hvac_mode(HVACMode.OFF)
        self.coordinator.async_update_listeners()
