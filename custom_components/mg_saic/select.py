# File: select.py

from homeassistant.components.select import SelectEntity
from homeassistant.components.climate import HVACMode
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from datetime import datetime, timezone

from .logic import (
    charging_data_for_controls,
    note_scheduled_charging_sent,
    scheduled_charging_pending,
    status_for_controls,
)
from .const import (
    DOMAIN,
    LOGGER,
    ChargeCurrentLimitOption,
    BatterySoc,
)
from saic_ismart_client_ng.api.vehicle_charging import (
    ScheduledChargingMode,
    ChargeCurrentLimitCode as ExternalChargeCurrentLimitCode,
)
from .api import CommandsLimitReachedException, VehicleNotLockedException
from .backends import Feature
from .errors import is_india_backend, raise_india_command_error
from .utils import create_device_info
from .naming import use_translated_name
from . import state_keys


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up MG SAIC select entities."""
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]
    client = hass.data[DOMAIN][entry.entry_id]

    if not coordinator.data.get("info"):
        LOGGER.error("Vehicle info is not available. Select entities cannot be set up.")
        return

    vin_info = coordinator.vin_info
    vin = vin_info.vin

    select_entities = []

    # Climate Mode select — mirrors the climate entity's HVAC mode so it can be
    # set by automations and voice/MCP (which can't set a climate entity's mode
    # directly). Options are gated to the modes the car actually has. Skipped
    # only for genuinely simple-AC-only models (e.g. the MG3 Hybrid, which has
    # just Cool/Off via a plain start_ac command with no mode byte at all — the
    # A/C switch already covers those).
    #
    # cool_uses_start_ac is ALSO set on several mode_select cars (AH4EM, MIS3E,
    # EP21, P12L) purely to enable the ambiguous cool/heat-mode disambiguation
    # — an unrelated reuse of the same flag. Gating on cool_uses_start_ac alone
    # incorrectly excluded every one of those cars too, so this select entity
    # was never created for them at all: on any HA restart it fell back to a
    # stale "unavailable" restored state and stayed that way permanently, since
    # nothing ever set it up again. Confirmed live on a MGS6 (MIS3E) after this
    # profile picked up cool_uses_start_ac. Scope the exclusion to cars that
    # are ALSO not mode_select, which is what actually identifies "no real
    # modes to select" rather than "shares this one flag for another reason".
    is_simple_ac_only = getattr(
        coordinator, "cool_uses_start_ac", False
    ) and coordinator.climate_control_scheme != "mode_select"
    if not is_simple_ac_only:
        # AC On (HEAT_COOL) is offered unconditionally by the climate entity
        # itself across every scheme (see climate.py's __init__) -- covers
        # both an explicit "AC On" request and the car reporting its climate
        # is on but direction-unknown (status 6, local/in-car control).
        # Without it here, the select couldn't represent or set that state at
        # all: it showed "unknown" whenever the climate entity was legitimately
        # in HEAT_COOL, which the fix for the entity never being created at
        # all (above) made visible in practice for the first time.
        #
        # Options are Home Assistant's own hvac_mode values (off / cool /
        # fan_only / heat_cool / heat), and the translation files label them
        # as HA labels the climate entity's modes (Off / Cool / Fan only /
        # Heat/cool / Heat) -- this select is meant to be a standalone mirror
        # of the climate entity's own mode dropdown, so the two must read
        # identically (#380-adjacent report). Keys from 2.0.0, so they're
        # translated.
        mode_options = [
            state_keys.CLIMATE_MODE_OFF,
            state_keys.CLIMATE_MODE_COOL,
            state_keys.CLIMATE_MODE_FAN_ONLY,
            state_keys.CLIMATE_MODE_HEAT_COOL,
        ]
        if coordinator.climate_status_heat:
            mode_options.append(state_keys.CLIMATE_MODE_HEAT)
        if is_india_backend(client):
            mode_options = [state_keys.CLIMATE_MODE_OFF, state_keys.CLIMATE_MODE_HEAT_COOL]
        select_entities.append(
            SAICMGClimateModeSelect(
                coordinator, client, entry, vin_info, vin, mode_options
            )
        )

    if coordinator.supports_charging_current_limit and coordinator.backend_supports(
        Feature.CURRENT_LIMIT
    ):
        select_entities.append(
            SAICMGChargingCurrentSelect(
                coordinator, client, entry, vin_info, vin, "mdi:current-ac"
            )
        )

    if coordinator.vehicle_type in ["BEV", "PHEV"] and coordinator.backend_supports(
        Feature.SCHEDULED_CHARGING
    ):
        select_entities.append(
            SAICMGScheduledChargingModeSelect(coordinator, client, entry, vin_info, vin)
        )

    if coordinator.has_heated_seats:
        # Front seats get a level SELECT (Off/Low/Medium/High) that stores the
        # desired level locally without sending a command — the value is applied
        # when the matching front-seat SWITCH (in switch.py) is turned on. This
        # mirrors the climate entity pattern and avoids spending a command on
        # every dropdown change. Rear seats are on/off only (switch, no select).
        select_entities.extend(
            [
                SAICMGHeatedSeatLevelSelect(
                    coordinator, client, entry, vin_info, vin,
                    "Front Left", "front_left", "frontLeftSeatHeatLevel",
                    "mdi:car-seat-heater",
                ),
                SAICMGHeatedSeatLevelSelect(
                    coordinator, client, entry, vin_info, vin,
                    "Front Right", "front_right", "frontRightSeatHeatLevel",
                    "mdi:car-seat-heater",
                ),
            ]
        )

    async_add_entities(select_entities)


class SAICMGChargingCurrentSelect(CoordinatorEntity, SelectEntity):
    """Representation of a Charging Current Limit select entity."""

    def __init__(self, coordinator, client, entry, vin_info, vin, icon):
        """Initialize the Charging Current Limit select entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._icon = icon

        use_translated_name(self, "Charging Current Limit")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_charging_current_limit"
        self._attr_options = state_keys.CURRENT_LIMIT_OPTIONS

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def current_option(self):
        """Return the current selected option."""
        charging_data = charging_data_for_controls(self.coordinator)
        if charging_data:
            chrg_mgmt_data = getattr(charging_data, "chrgMgmtData", None)
            if chrg_mgmt_data:
                current_limit_code_value = getattr(
                    chrg_mgmt_data, "bmsAltngChrgCrntDspCmd", None
                )
                if current_limit_code_value is not None:
                    try:
                        external_code = ExternalChargeCurrentLimitCode(
                            current_limit_code_value
                        )
                        return state_keys.CURRENT_LIMIT_BY_CODE.get(
                            external_code.value
                        )
                    except ValueError:
                        LOGGER.error(
                            f"Unknown external charge current limit code: {current_limit_code_value}"
                        )
                        return None
        return None

    @property
    def available(self):
        """Return True if the entity is available."""
        return (
            self.coordinator.last_update_success
            and charging_data_for_controls(self.coordinator) is not None
        )

    async def async_select_option(self, option: str):
        """Set the Charging Current Limit to the selected option."""
        try:
            # Map the string option to the local enum
            selected_code = ChargeCurrentLimitOption.to_code(option)

            # Get the current target_soc from coordinator's data
            charging_data = charging_data_for_controls(self.coordinator)
            if not charging_data:
                LOGGER.error(
                    "No charging data available to set charging current limit."
                )
                return

            chrg_mgmt_data = getattr(charging_data, "chrgMgmtData", None)
            if not chrg_mgmt_data:
                LOGGER.error(
                    "No charging management data available to set charging current limit."
                )
                return

            target_soc_value = getattr(chrg_mgmt_data, "bmsOnBdChrgTrgtSOCDspCmd", None)
            if target_soc_value is None:
                LOGGER.error(
                    "Target SOC value is not available to set charging current limit."
                )
                return

            # Map the target_soc_value to BatterySoc enum
            target_soc_enum = {
                1: BatterySoc.SOC_40,
                2: BatterySoc.SOC_50,
                3: BatterySoc.SOC_60,
                4: BatterySoc.SOC_70,
                5: BatterySoc.SOC_80,
                6: BatterySoc.SOC_90,
                7: BatterySoc.SOC_100,
            }.get(target_soc_value, None)

            if target_soc_enum is None:
                LOGGER.error(f"Unknown target SOC value: {target_soc_value}")
                raise ValueError(f"Unknown target SOC value: {target_soc_value}")

            # Set the charging current limit with target_soc
            await self._client.set_current_limit(
                self._vin, target_soc_enum, selected_code
            )
            LOGGER.info(
                "Set Charging Current Limit to %s for VIN: %s", option, self._vin
            )
            # Schedule a refresh
            immediate_interval = self.coordinator.after_action_delay
            long_interval = self.coordinator.charging_current_long_interval

            await self.coordinator.schedule_action_refresh(
                self._vin,
                immediate_interval,
                long_interval,
            )
        except ValueError as e:
            LOGGER.error("Invalid option selected: %s", option)
            raise
        except Exception as e:
            LOGGER.error(
                "Error setting Charging Current Limit to %s for VIN %s: %s",
                option,
                self._vin,
                e,
            )
            # Logged only, until the Command Errors event and notification
            # were made the same for every control.
            self.coordinator.record_command_error(
                "Error setting Charging Current Limit", e
            )


class SAICMGScheduledChargingModeSelect(CoordinatorEntity, SelectEntity):
    """Select entity for the scheduled charging mode.

    Selecting a mode sends one command to the vehicle, applying the mode
    together with the charging window from the Scheduled Charging Start/End
    time entities (pending values take precedence over vehicle-reported ones).
    """

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the Scheduled Charging Mode select entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        use_translated_name(self, "Scheduled Charging Mode")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_scheduled_charging_mode"
        self._attr_icon = "mdi:battery-clock"

        # Hide the target-SOC mode on vehicles that do not support target SOC,
        # matching the upstream mqtt-gateway guard.
        self._attr_options = [
            key
            for key, mode_name in state_keys.SCHEDULED_CHARGING_MODES.items()
            if mode_name != "UNTIL_CONFIGURED_SOC"
            or getattr(coordinator, "supports_target_soc", True)
        ]

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def current_option(self):
        """Return the currently active scheduled charging mode."""
        charging_data = charging_data_for_controls(self.coordinator)
        chrg_mgmt_data = getattr(charging_data, "chrgMgmtData", None)
        if chrg_mgmt_data is None:
            return None
        raw_mode = getattr(chrg_mgmt_data, "bmsReserCtrlDspCmd", None)
        if raw_mode is None or raw_mode == 0:
            return None
        try:
            mode = ScheduledChargingMode(raw_mode)
        except ValueError:
            LOGGER.debug(
                "Unknown scheduled charging mode code %s for VIN %s",
                raw_mode,
                self._vin,
            )
            return None
        for key, mode_name in state_keys.SCHEDULED_CHARGING_MODES.items():
            if mode_name == mode.name:
                return key
        return None

    @property
    def available(self):
        """Return True if the entity is available."""
        return (
            self.coordinator.last_update_success
            and charging_data_for_controls(self.coordinator) is not None
        )

    def _resolve_window(self):
        """Resolve the charging window to send: pending -> vehicle -> default."""
        from .time import (
            DEFAULT_SCHEDULED_CHARGING_END,
            DEFAULT_SCHEDULED_CHARGING_START,
            decode_scheduled_charging_field,
        )

        charging_data = charging_data_for_controls(self.coordinator)
        chrg_mgmt_data = getattr(charging_data, "chrgMgmtData", None)

        start = scheduled_charging_pending(self.coordinator, "start")
        if start is None:
            start = decode_scheduled_charging_field(
                chrg_mgmt_data, "bmsReserStHourDspCmd", "bmsReserStMintueDspCmd"
            )
        if start is None:
            start = DEFAULT_SCHEDULED_CHARGING_START

        end = scheduled_charging_pending(self.coordinator, "end")
        if end is None:
            end = decode_scheduled_charging_field(
                chrg_mgmt_data, "bmsReserSpHourDspCmd", "bmsReserSpMintueDspCmd"
            )
        if end is None:
            end = DEFAULT_SCHEDULED_CHARGING_END

        return start, end

    async def async_select_option(self, option: str):
        """Apply the selected scheduled charging mode with the current window."""
        mode_name = state_keys.SCHEDULED_CHARGING_MODES.get(option)
        if mode_name is None:
            LOGGER.error("Invalid scheduled charging mode option: %s", option)
            return
        mode = ScheduledChargingMode[mode_name]

        try:
            start, end = self._resolve_window()
            await self._client.set_scheduled_charging(self._vin, start, end, mode)
            note_scheduled_charging_sent(
                self.coordinator, datetime.now(timezone.utc), start, end
            )
            LOGGER.info(
                "Scheduled charging set to '%s' (%s - %s) for VIN: %s",
                option,
                start,
                end,
                self._vin,
            )
            await self.coordinator.schedule_action_refresh(
                self._vin,
                self.coordinator.after_action_delay,
                self.coordinator.charging_current_long_interval,
            )
        except CommandsLimitReachedException:
            await self.coordinator.notify_command_limit_reached(self._vin)
        except VehicleNotLockedException:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
        except Exception as e:
            LOGGER.error(
                "Error setting scheduled charging mode to %s for VIN %s: %s",
                option,
                self._vin,
                e,
            )
            self.coordinator.record_command_error(
                "Error setting scheduled charging mode", e
            )


class SAICMGHeatedSeatLevelSelect(CoordinatorEntity, RestoreEntity, SelectEntity):
    """Level selector for a FRONT heated seat (Off/Low/Medium/High).

    This stores the desired level LOCALLY only — selecting a level does NOT
    send a command to the car. The level is applied when the matching front
    seat switch (SAICMGHeatedSeatSwitch) is turned on. This mirrors the climate
    entity's "set locally, action sends" pattern and conserves the command
    budget. The coordinator holds the pending level so the switch can read it.

    The level is kept across a restart (from 2.0.0-beta11): it was held only in
    memory, so after a restart the select fell back to the car's reported level
    (Off with the car off) and the next switch-on used Low.
    """

    def __init__(
        self, coordinator, client, entry, vin_info, vin,
        seat_name, seat_key, status_field, icon,
    ):
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        self._seat_key = seat_key          # "front_left" / "front_right"
        self._status_field = status_field
        self._icon = icon
        use_translated_name(self, f"Heated Seat {seat_name} Level")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_heated_seat_{seat_key}_level"
        self._attr_options = state_keys.SEAT_LEVEL_OPTIONS
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def icon(self):
        return self._icon

    async def async_added_to_hass(self):
        """Put back the level chosen before a restart.

        Only Low, Medium or High: "Off" was either chosen (and the switch
        defaults to Low anyway) or just the car's own reading, and restoring
        it would hide the car's level if the seat is heating at the restart.
        A level saved before 2.0.0 is the old word ("Medium"), so that's
        accepted too.
        """
        await super().async_added_to_hass()
        if self.coordinator.pending_seat_levels.get(self._seat_key) is not None:
            return
        last = await self.async_get_last_state()
        key = state_keys.to_key(getattr(last, "state", None))
        level = state_keys.SEAT_LEVEL_CODE_BY_KEY.get(key)
        if not level:
            return
        self.coordinator.pending_seat_levels[self._seat_key] = level
        LOGGER.debug(
            "Heated seat %s level restored as %s after a restart", self._seat_key, last.state
        )
        self.async_write_ha_state()

    @property
    def current_option(self):
        """Show the pending local level if one is set, else the car's reported level.

        The pending level (set locally, not yet applied) is stored on the
        coordinator keyed by seat, so it survives across entity refreshes and is
        readable by the switch.
        """
        pending = self.coordinator.pending_seat_levels.get(self._seat_key)
        if pending is not None:
            return state_keys.SEAT_LEVEL_BY_CODE.get(pending, state_keys.OFF)

        status = status_for_controls(self.coordinator)
        if is_india_backend(getattr(self, "_client", None)):
            basic = getattr(status, "basicVehicleStatus", None)
            level = getattr(basic, self._status_field, None)
            return state_keys.SEAT_LEVEL_BY_CODE.get(level)
        level = 0
        if status:
            basic_status = getattr(status, "basicVehicleStatus", None)
            if basic_status:
                level = getattr(basic_status, self._status_field, 0) or 0
        return state_keys.SEAT_LEVEL_BY_CODE.get(level, state_keys.OFF)

    async def async_select_option(self, option: str):
        """Store the chosen level locally (no command sent)."""
        if is_india_backend(getattr(self, "_client", None)) and option not in state_keys.SEAT_LEVEL_CODE_BY_KEY:
            raise_india_command_error(getattr(self, "_client", None), ValueError("Unsupported India heated-seat level"))
        level = state_keys.SEAT_LEVEL_CODE_BY_KEY.get(option, 0)
        self.coordinator.pending_seat_levels[self._seat_key] = level
        LOGGER.debug(
            "Heated seat %s level set locally to %s (%d) — will apply when the "
            "seat switch is turned on.",
            self._seat_key,
            option,
            level,
        )
        self.async_write_ha_state()


CLIMATE_MODE_OPTION_TO_HVAC = {
    state_keys.CLIMATE_MODE_OFF: HVACMode.OFF,
    state_keys.CLIMATE_MODE_COOL: HVACMode.COOL,
    state_keys.CLIMATE_MODE_FAN_ONLY: HVACMode.FAN_ONLY,
    state_keys.CLIMATE_MODE_HEAT: HVACMode.HEAT,
    state_keys.CLIMATE_MODE_HEAT_COOL: HVACMode.HEAT_COOL,
}


class SAICMGClimateModeSelect(CoordinatorEntity, SelectEntity):
    """Climate mode as a standalone select (Off / Cool / Fan only / Heat/cool / [Heat]).

    Mirrors the climate entity's HVAC mode so the mode can be set by
    automations and voice/MCP, which cannot set a climate entity's mode
    directly. Delegates the command to the climate entity (single dispatch
    path) and reflects the car's real mode from remoteClimateStatus, so it
    stays in sync with the climate entity, A/C switch and temperature number.
    Option strings match Home Assistant's own climate hvac_mode labels
    verbatim, so this reads identically to the climate entity's own mode
    dropdown rather than using separate wording for the same state.
    """

    def __init__(self, coordinator, client, entry, vin_info, vin, options):
        """Initialize the Climate Mode select."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        use_translated_name(self, "Climate Mode")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_climate_mode"
        self._attr_icon = "mdi:hvac"
        self._attr_options = options
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Unavailable whenever the climate entity is (no status from the car
        yet, or the update itself failing), so the mode select mirrors the
        climate entity it controls."""
        climate = self.coordinator.climate_entity
        if climate is None:
            return False
        return climate.available

    @property
    def current_option(self):
        """Reflect the climate entity's reconciled mode, so the select never
        disagrees with it (unlike decoding the raw status separately, which
        showed no selection whenever the car reported an unmapped status)."""
        climate = self.coordinator.climate_entity
        if climate is None:
            return None
        mapping = {hvac: key for key, hvac in CLIMATE_MODE_OPTION_TO_HVAC.items()}
        opt = mapping.get(climate.hvac_mode)
        return opt if opt in self._attr_options else None

    async def async_select_option(self, option):
        """Set the climate mode by delegating to the climate entity."""
        climate = self.coordinator.climate_entity
        if climate is None:
            raise_india_command_error(getattr(self, "_client", None), ValueError("Climate entity not ready"))
            LOGGER.warning("Climate entity not ready; cannot set the climate mode.")
            return
        if is_india_backend(getattr(self, "_client", None)) and option not in self._attr_options:
            raise_india_command_error(getattr(self, "_client", None), ValueError("Unsupported India climate mode"))
        hvac = CLIMATE_MODE_OPTION_TO_HVAC.get(option)
        if hvac is None:
            LOGGER.warning("Unknown climate mode option: %s", option)
            return
        await climate.async_set_hvac_mode(hvac)
        self.coordinator.async_update_listeners()
