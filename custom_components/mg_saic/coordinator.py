# File: coordinator.py

from datetime import datetime, timedelta, timezone, tzinfo
import asyncio
import logging
from contextlib import suppress
from homeassistant.config_entries import ConfigEntryNotReady
from homeassistant.core import callback as ha_callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.dt import now as local_now, utcnow
from .api import (
    SAICMGAPIClient,
    CommandsLimitReachedException,
    VehicleNotLockedException,
)
from .errors import (
    is_session_expired, is_vehicle_unreachable, is_india_backend,
    is_request_rejected, is_vehicle_not_locked,
    india_login_rejection, raise_india_login_error,
)
from .backends import Feature
from .backends import backend_supports as _backend_supports
from .logic import (
    ChargingFreshnessTracker,
    DC_CHARGING_STATUS,
    V2L_ADAPTER_STATUS,
    V2X_DISCHARGING_STATUS,
    india_measurement, india_measurements, india_field_provenance, india_not_older,
    parse_holiday_until,
    charging_freshness_change,
    command_rejection_advice,
    command_rejection_is_limit,
    SinceChargeCounterGuard,
    SINCE_CHARGE_KM_NO_FIGURE,
    TARGET_SOC_PERCENT_BY_CODE,
    resolve_fuel_tank_litres,
    apply_energy_correction,
    electric_range_km,
    project_range_at_target,
    odometer_km,
    resolve_battery_capacity,
    select_update_interval,
    charging_data_for_controls,
    basic_status_says_not_charging,
    status_charging_flag,
    status_says_charging,
    status_says_not_charging,
)
from .trip_stats import (
    TripStatsManager, TripSnapshot, ChargeSnapshot,
    compact_india_origin, compact_india_provenance,
)
from .cached_status import summarise_cached_status
from .saved_data import (
    decode_vehicle_data,
    encode_vehicle_data,
    saved_charging_is_current,
)
from .const import CONF_PARKED_LOCK_CHECKS, CONF_PUSH_NOTIFICATIONS
from .push_logic import PushLedger, percent_in_text
from .quiet_hours import (
    CHARGER_STOP_SETTLE,
    CONF_CHARGER_ALL_DAY,
    CONF_QUIET_CHARGER_ENTITY,
    CONF_QUIET_HOURS,
    CONF_QUIET_HOURS_END,
    CONF_QUIET_HOURS_LIVE_POLLING,
    CONF_QUIET_HOURS_LIVE_POLLING_AT,
    CONF_QUIET_HOURS_START,
    DEFAULT_QUIET_HOURS_END,
    DEFAULT_QUIET_HOURS_START,
    charger_says_charging,
    charger_woke_charging,
    MAX_FINISH_CHECKS_FROM_OLD_READING,
    finish_check_delay,
    full_at_recent_reading,
    format_hhmm,
    in_quiet_window,
    live_polling_after_restart,
    quiet_all_day,
    parse_hhmm,
    parse_saved_at,
    remaining_charge_time,
    stored_charge_started,
    stored_charging_flag,
    stored_lock_status,
    stored_rewrite_while_plugged,
    stored_status_epoch,
)

from .const import (
    POWER_ON_UNCONFIRMED_LIMIT,
    CLIMATE_STATUS_LOCAL_CONTROL,
    DATA_DECIMAL_CORRECTION,
    DATA_DECIMAL_CORRECTION_SOC,
    MILEAGE_UINT16_SATURATION,
    AFTER_ACTION_UPDATE_INTERVAL_DELAY,
    CHARGING_STATUS_CODES,
    INDIA_CHARGING_FLAG_MAX_AGE,
    CHARGING_CURRENT_FACTOR,
    CHARGING_VOLTAGE_FACTOR,
    CHARGE_PAUSED_STATUS_CODES,
    CHARGE_SESSION_STATUS_CODES,
    CONF_ABRP_API_KEY,
    CONF_ABRP_USER_TOKEN,
    DEFAULT_AC_LONG_INTERVAL,
    CONF_HOLIDAY_UPDATE_INTERVAL,
    CONF_STALE_DATA_THRESHOLD,
    CONF_NEGATIVE_CHARGING_SWITCH,
    CONF_MEASURED_CHARGE_ENERGY,
    CONF_NEGATIVE_CHARGING_VALUES,
    CONF_BATTERY_CAPACITY_OVERRIDE,
    CONF_FUEL_TANK_OVERRIDE,
    CONF_OFFICIAL_BATTERY_HEALTH,
    CONF_HOLIDAY_FULLY_QUIET,
    CONF_HOLIDAY_MODE_UNTIL,
    parse_capacity_override,
    parse_official_health,
    DEFAULT_HOLIDAY_UPDATE_INTERVAL_HOURS,
    DEFAULT_STALE_DATA_THRESHOLD_HOURS,
    REMOTE_CLIMATE_STATUS_DEFROST,
    REMOTE_CLIMATE_STATUS_OFF,
    SAIC_RETURN_CODE_UNREACHABLE,
    DATA_FRESHNESS_LIVE,
    DATA_FRESHNESS_CACHED,
    DATA_FRESHNESS_FAILED,
    VEHICLE_REACHABILITY_AWAKE,
    VEHICLE_REACHABILITY_LIKELY_ASLEEP,
    VEHICLE_REACHABILITY_UNREACHABLE,
    DEFAULT_ALARM_LONG_INTERVAL,
    DEFAULT_BATTERY_HEATING_LONG_INTERVAL,
    DEFAULT_CHARGING_CURRENT_LONG_INTERVAL,
    DEFAULT_CHARGING_LONG_INTERVAL,
    DEFAULT_CHARGING_PORT_LOCK_LONG_INTERVAL,
    DEFAULT_FRONT_DEFROST_LONG_INTERVAL,
    DEFAULT_HEATED_SEATS_LONG_INTERVAL,
    DEFAULT_LOCK_UNLOCK_LONG_INTERVAL,
    DEFAULT_REAR_WINDOW_HEAT_LONG_INTERVAL,
    DEFAULT_SUNROOF_LONG_INTERVAL,
    DEFAULT_TAILGATE_LONG_INTERVAL,
    DEFAULT_TARGET_SOC_LONG_INTERVAL,
    DEFAULT_VEHICLE_PROFILE,
    DOMAIN,
    GENERIC_RESPONSE_SOC_THRESHOLD,
    GENERIC_RESPONSE_STATUS_THRESHOLD,
    GENERIC_RESPONSE_TEMPERATURE,
    LOGGER,
    RETRY_BACKOFF_FACTOR,
    RETRY_LIMIT,
    STARTUP_API_TIMEOUT,
    STARTUP_CHARGING_MIN,
    STARTUP_CHARGING_TIMEOUT,
    STARTUP_SAFETY_MARGIN,
    STARTUP_STATUS_TIMEOUT,
    RUNTIME_CHARGING_TIMEOUT,
    STATUS_TIMESTAMP_FUTURE_TOLERANCE,
    STATUS_TIMESTAMP_MAX_AGE,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_AFTER_SHUTDOWN,
    UPDATE_INTERVAL_AFTER_FAILURE,
    MAX_FAST_RETRIES_AFTER_FAILURE,
    UPDATE_INTERVAL_CHARGING,
    UPDATE_INTERVAL_DC_CHARGING,
    UPDATE_INTERVAL_V2L_ADAPTER,
    UPDATE_INTERVAL_V2X_DISCHARGING,
    UPDATE_INTERVAL_GRACE_PERIOD,
    UPDATE_INTERVAL_POWERED,
    VEHICLE_PROFILES,
)

# After the car turns off, fire extra refreshes at these intervals (seconds)
# to catch plug-in as quickly as possible.  The coordinator is still on its
# powered-on poll cycle when shutdown occurs; without this we could wait the
# full powered interval before detecting plug-in.
# The sequence exits early as soon as is_charging is detected.
# Sequence: 1 min, 3 min, 7 min, 15 min, 25 min → catches plug-in within ~1-25 min.
POST_SHUTDOWN_REFRESH_SEQUENCE = [60, 120, 240, 480, 600]

PARKED_LOCK_INTERVAL = 120
PARKED_LOCK_REFRESH = "parked lock or door confirmation"


def _parked_status_epoch(status, now: datetime) -> float | None:
    epoch = getattr(status, "statusTime", None)
    if type(epoch) in (int, float) and 0 < epoch <= now.timestamp():
        return epoch
    return None


# Number of consecutive polls that must fail to bring fresh data (with a return
# code 4) before the Vehicle Reachability sensor is flagged 'unreachable'. A
# single transient "remote control instruction failed, please try again later"
# during a drive should not flip the sensor; a car that's genuinely out of
# contact will fail repeatedly and cross this threshold. See #238.
UNREACHABLE_CONSECUTIVE_POLL_THRESHOLD = 2


def _parse_utc(value):
    """An ISO timestamp string as an aware UTC datetime, or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _startup_wait(cap, deadline, now):
    """A startup wait: ``cap`` seconds, or what's left before ``deadline``."""
    if deadline is None:
        return cap
    return max(0.0, min(cap, deadline - now))


class SAICMGDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the MG SAIC API."""

    def __init__(self, hass, client: SAICMGAPIClient, config_entry):
        """Initialize."""
        super().__init__(
            hass,
            LOGGER,
            name="MG SAIC data update coordinator",
            update_interval=UPDATE_INTERVAL,
        )

        self.client = client
        self.config_entry = config_entry
        self.vin = config_entry.data.get("vin")

        # Real-time push (push_listener.py). The ledgers match each push with
        # the same message turning up in the account's queue later; the listener
        # is set by __init__.py when push is on for this car.
        self.push_listener = None
        self.push_start_ledger = PushLedger()
        self.push_charge_ledger = PushLedger()
        self.last_push: dict | None = None
        self.last_push_by_type: dict[str, dict] = {}
        self.push_count = 0
        self.push_enabled_at_setup = self.push_enabled

        # State Variables
        self.is_charging = False
        self.is_dc_charging = False
        self.is_v2x_discharging = False
        self.is_v2l_adapter = False
        # Locally pending battery heating schedule start time, used by the
        # time entity while the schedule switch is off.
        self.battery_heating_pending_time = None
        # Locally pending scheduled charging window, used by the time entities.
        # Values are only sent to the vehicle when the Scheduled Charging Mode
        # select is changed (mirrors the heated-seat level pattern to avoid
        # spending a remote command on every time adjustment).
        self.scheduled_charging_pending_start = None
        self.scheduled_charging_pending_end = None
        # When they were last sent: once the car has reported since, they're
        # let go so the entities show the car's own times (logic.py, #452).
        self.scheduled_charging_sent_at = None
        # The car's own times when each was set here: if the car's time
        # changes before it's sent, the car's wins (logic.py, #452).
        self.scheduled_charging_car_at_hold = {}
        self.scheduled_charging_last_sent = {}
        # Optimistic ventilation tracking. The vehicle has no reliable
        # "is ventilating" status field (remoteClimateStatus=2 reports A/C, not
        # ventilation, and is 0 when ventilating from cold), and the window
        # status can't distinguish ventilated from fully open. So the
        # Ventilation binary sensor reflects the last ventilate command sent
        # FROM HOME ASSISTANT: set True on a ventilate press, cleared when an
        # open/close command is sent, or when the windows report closed after
        # having been seen open (i.e. ventilation ended). Ventilation triggered
        # from the iSmart app is not reflected — a known, documented gap.
        self.ventilation_active = False
        self._ventilation_windows_seen_open = False
        self.is_powered_on = False
        self.is_initial_setup = False
        self.after_shutdown_active = False

        # Activity Tracking
        self.last_powered_on_time = None
        self.last_powered_off_time = None
        self.last_vehicle_activity = None

        # Next Update Time
        self.next_update_time = None
        # Holiday mode (runtime poll-rate override), persisted flag from options.
        self.holiday_mode = config_entry.options.get("holiday_mode", False)
        # When it turns itself off, and Fully Quiet (#460). See
        # async_set_holiday_until / holiday_fully_quiet_active.
        self.holiday_mode_until = parse_holiday_until(
            config_entry.options.get(CONF_HOLIDAY_MODE_UNTIL)
        )
        self.holiday_fully_quiet = bool(
            config_entry.options.get(CONF_HOLIDAY_FULLY_QUIET, False)
        )
        self._holiday_until_unsub = None
        self.holiday_update_interval = timedelta(
            hours=config_entry.options.get(
                CONF_HOLIDAY_UPDATE_INTERVAL,
                DEFAULT_HOLIDAY_UPDATE_INTERVAL_HOURS,
            )
        )
        self.stale_data_threshold = timedelta(
            hours=config_entry.options.get(
                CONF_STALE_DATA_THRESHOLD,
                DEFAULT_STALE_DATA_THRESHOLD_HOURS,
            )
        )
        # Quiet hours (#269): between two times the owner sets, scheduled polls
        # read SAIC's stored status instead of waking the car. See
        # quiet_hours.py. live_polling is the opposite of the Quiet Charging switch:
        # the two times flip it, and the owner (or an automation) can too.
        self.quiet_hours = bool(config_entry.options.get(CONF_QUIET_HOURS, False))
        self.quiet_hours_start = parse_hhmm(
            config_entry.options.get(CONF_QUIET_HOURS_START), DEFAULT_QUIET_HOURS_START
        )
        self.quiet_hours_end = parse_hhmm(
            config_entry.options.get(CONF_QUIET_HOURS_END), DEFAULT_QUIET_HOURS_END
        )
        self.live_polling = True
        self._quiet_unsubs: list = []
        self._quiet_finish_check_at: datetime | None = None
        # The last stored-status read made during quiet hours, for the
        # switch's attributes.
        self.quiet_last_stored: dict | None = None
        # The stored copy (its statusTime) a quiet-hours live poll was last
        # spent on, so one copy never buys two polls.
        self._quiet_polled_for_epoch: int | None = None
        # The owner's charger status entity, if they picked one (#269).
        self.quiet_charger_entity: str | None = (
            config_entry.options.get(CONF_QUIET_CHARGER_ENTITY) or None
        )
        # Follow it outside quiet hours too (#488).
        self.charger_all_day: bool = bool(
            config_entry.options.get(CONF_CHARGER_ALL_DAY, False)
        )
        self._charger_unsub = None
        self._charger_stop_unsub = None
        # The last charging reply the car gave, for the charging controls
        # while the car isn't answering that request (#419).
        self.last_charging_data = None
        # A saved charging reply older than the saved status (#546): its
        # settings for the charging controls until the car answers, nothing
        # else (see logic.charging_data_for_controls).
        self.saved_charging_settings = None
        # The last status the car gave, for its controls after a poll that got
        # none (see logic.status_for_controls).
        self.last_status_data = None
        # The car's last replies from storage, shown at startup if it doesn't
        # answer (see saved_data.py).
        self._saved_status = None
        self._saved_charging = None
        self._saved_vehicle_data_at = None
        # Seen the status's charging flag at 1 during a charge on this car,
        # so its 0 can be believed when the charging data is missing (#269).
        self._charging_flag_seen = False
        # This poll got no charging data, but the status says charging (#520).
        self._charging_per_status_now = False
        self._last_command_unreachable = False
        self._last_command_unreachable_time = None
        # Debounce for the code-4 'unreachable' signal: only flag after this many
        # consecutive polls fail to bring fresh data, so a single transient "try
        # again later" during a drive doesn't flip the sensor (#238). Reset by
        # any positive proof of reachability (fresh status, detected activity, a
        # successful command).
        self._consecutive_unreachable_polls = 0
        self._code4_this_cycle = False
        # True only while a timer-driven (scheduled) refresh is running. A car
        # that's already flagged unreachable gets ONE status attempt on those,
        # not RETRY_LIMIT: overnight deep sleep otherwise costs ~4 minutes of
        # requests an hour that can't succeed (#262, @HarryFlatter, 30 Sept).
        # Refreshes the user asks for, and event-driven ones, keep full retries
        # -- that's how a car being woken (e.g. unlocked with the key) is caught.
        self._scheduled_refresh = False
        self._gave_up_car_asleep = False
        # Highest vehicle-reported statusTime we've seen. A response whose
        # statusTime advances beyond this is positive proof the telematics just
        # reported fresh data (not a cached response served while asleep), and
        # is used to clear the 'unreachable' flag when the car wakes. See #238.
        self._last_status_time = None
        # Bounded fast-retry after a failed update cycle (#238). A failed poll
        # skips interval selection, so without this the coordinator would keep
        # the last successful cycle's interval — potentially a multi-hour idle
        # value — and miss an active charge. Reset on any successful cycle.
        self._consecutive_update_failures = 0
        self.failure_retry_interval = UPDATE_INTERVAL_AFTER_FAILURE
        # Data Freshness (#238): result of the most recent poll — live (fresh
        # data), cached (poll succeeded but data unchanged), or failed (poll
        # errored). None until the first cycle completes.
        self._last_poll_result = None
        # Data Refresh sensor: whether a poll of the car is running now, and
        # what it's waiting on (see _set_refresh_state).
        self.refresh_in_progress = False
        self.refresh_started = None
        self.refresh_step = None
        self.last_refresh_duration_s = None
        self._refresh_listeners = []
        # Charging Data Freshness (#262): the charging endpoint fails
        # independently of vehicle status, and the charging sensors hold their
        # last values while it does -- this is what says so. See
        # logic.ChargingFreshnessTracker. _charging_outcome_recorded stops a
        # cycle that fails *after* the charging fetch from counting twice.
        self.charging_freshness = ChargingFreshnessTracker()
        self._charging_outcome_recorded = False
        # Phantom since-charge counter resets (#262): corrects the charging
        # payload once, straight after the fetch, so every consumer agrees.
        # State restored from trip-stats storage in async_setup.
        self.counter_reset_guard = SinceChargeCounterGuard()
        self._action_refresh_task = None
        self._action_refresh_generation = 0

        # Account-level API lock — shared with all coordinators on the same
        # account and the SAICMGAccountPoller.  Serialises concurrent API calls
        # so that a message-poll and a data refresh on the same account never
        # race each other and invalidate the session token.
        # Injected by __init__.async_setup_entry after construction.
        self._api_lock: asyncio.Lock | None = None

        # Post-shutdown rapid refresh state
        self._shutdown_refresh_task: asyncio.Task | None = None

        # Track previous powered-on state so we detect the transition even
        # when status_data is None (generic response during power-down)
        self._prev_is_powered_on: bool = False
        self._prev_is_charging: bool = False

        # When the car was last confirmed powered on (a Vehicle Start message,
        # or an accepted status with powerMode 2/3), and whether we stopped
        # treating it as on because nothing confirmed it in time (#472).
        self._power_on_confirmed_at: datetime | None = None
        self._power_on_unconfirmed: bool = False

        # Initialize with default values
        self.vehicle_series = None
        self.min_temp = 16  # Default fallback
        self.max_temp = 28  # Default fallback
        self.temp_offset = 2  # Default fallback
        self.known_battery_capacity_kwh = None  # Set once series is detected
        # The per-model profile's capacity, BEFORE any user override is applied.
        # Kept so async_update_options can recompute known_battery_capacity_kwh
        # (override > this > None) when the user changes the override without a
        # full integration reload — see async_update_options.
        self._profile_battery_capacity_kwh = None
        self.known_fuel_tank_litres = None  # Per-model tank size, for fuel stats (#301)
        self.fuel_tank_override = None  # User override; set from options below
        # Trip/efficiency stats manager (#301). Created and loaded in async_setup.
        self.trip_stats = None
        # Climate control profile — set from VEHICLE_PROFILES on first data fetch.
        # Defaults match original integration behaviour so unrecognised models
        # continue to work as before.
        self.climate_status_cool: set = {3}
        self.climate_status_fan_only: set = {2}
        self.fan_speed_low: int = 1
        self.fan_speed_medium: int = 3
        self.fan_speed_high: int = 5
        self.temp_idx_inverted: bool = False
        # Optional per-model {temperature: index} lookup (from VEHICLE_PROFILES).
        # When present, takes priority over the linear formula in
        # get_ac_temperature_idx. None means "use the formula".
        self.temp_index_map: dict | None = None
        # Climate control scheme (see VEHICLE_PROFILES in const.py):
        #   "fan_speed"   — the classic model: HA exposes a Low/Med/High fan
        #                   slider, and the selected fan value is sent with each
        #                   AC command. This is the default for all models.
        #   "mode_select" — for cars (e.g. IS31P / MG S9 PHEV) where the API's
        #                   "fan_speed" byte is really a climate MODE selector,
        #                   not a linear fan speed. HA instead exposes hvac_mode
        #                   (off/fan_only/cool/heat) + preset_mode (Max Cool /
        #                   Defrost), each mapping to a fixed mode value. No fan
        #                   slider is shown for these models.
        self.climate_control_scheme: str = "fan_speed"
        # Shared climate control state, so the climate entity and the separate
        # A/C switch / temperature number / mode select all reflect one source
        # of truth (a change in any of them updates the others). requested_target
        # _temp is display-only and never sends a command on its own — it rides
        # along with the next actual A/C command, preserving the 3-command limit.
        # climate_entity is a back-reference the switch/select delegate to so the
        # command dispatch lives in exactly one place. Both are set up before any
        # command can be issued by a user.
        self.requested_target_temp: float = 22.0
        # The setpoint active immediately before a LOW/HIGH preset overrode it
        # to the profile's min/max temp, so it can be restored once the user
        # leaves the preset (plain Cool/Heat/Fan-only/AC On, or explicitly
        # clearing the preset) rather than silently carrying the preset's
        # extreme value into the next command (#374: HIGH then Cool sent the
        # 28°C from HIGH, and the car genuinely heated while HA showed Cool).
        # None means "not currently overridden by a preset". Set only on the
        # FIRST preset in a run (LOW->HIGH does not re-save, so the original
        # pre-preset value survives a preset-to-preset transition), and
        # cleared if the user manually sets a temperature while a preset is
        # active -- that explicit choice becomes the new normal, not the
        # preset's override.
        self.pre_preset_target_temp: float | None = None
        # Last Cool/Heat mode actually sent, as "cool"/"heat"/"off". Mirrors
        # the climate entity's own local tracking, but at coordinator level so
        # the separate Climate Mode sensor can use it too -- needed for
        # mode_select cars where cool and heat share one status code (#336).
        self.requested_hvac_mode: str = "off"
        # Classic fan_speed cars (#495): the byte HA last sent in the fan_speed
        # field with that request. On the MG4 (EH32) the car reports that same
        # byte back as remoteClimateStatus, so Cool at medium fan reads 2 --
        # also the PTC heater's status (#173). A status equal to this byte is
        # read as requested_hvac_mode. None when nothing applies (mode_select
        # cars, start_ac cars, front defrost, nothing sent).
        self.requested_climate_byte: int | None = None
        self.climate_entity = None
        # mode_select value map (only used when scheme == "mode_select").
        # Maps each logical climate action to the integer sent via the API's
        # fan_speed parameter. Defaults are the IS31P-confirmed values but are
        # always overridden per-profile when the scheme is mode_select.
        self.climate_mode_fan_only: int = 1   # HVACMode.FAN_ONLY
        self.climate_mode_cool: int = 2       # HVACMode.COOL (auto fan, follows temp)
        self.climate_mode_heat: int = 4       # HVACMode.HEAT
        self.climate_mode_max_cool: int = 3   # preset "Max Cool" (fixed strong fan)
        # Optional: a genuinely separate, setpoint-ignoring max-heat mode,
        # distinct from climate_mode_heat -- the HIGH counterpart to
        # climate_mode_max_cool. Most mode_select cars have no such mode (the
        # app's own HIGH button just pins climate_mode_heat to the top of the
        # range), so this defaults to None and PRESET_HIGH falls back to
        # climate_mode_heat exactly as before. Only set this where a real,
        # separate byte has been confirmed (e.g. EP21, #374).
        self.climate_mode_max_heat: int | None = None
        self.climate_preset_high: dict | None = None
        self.climate_preset_low: dict | None = None
        # The AC flag (paramId 22) sent with the ordinary temperature-following
        # commands -- Cool / Heat / Heat-Cool -- on mode_select cars. True is
        # what was always sent; a profile sets False where a capture shows the
        # car's app sends it off (MIS3E).
        self.climate_ac_flag: bool = True
        self.charge_current_request_factor: float | None = None
        self.obc_input_current_factor: float | None = None
        self.obc_input_voltage_factor: float | None = None
        self.tyre_pressure_no_reading_raw: int | None = None
        self.handbrake_reported: bool = False
        # (slope, offset) for the reported 12 V voltage, on models measured
        # against a monitor on the battery (#407); None leaves it alone.
        self.aux_battery_voltage_correction: tuple | None = None
        # When True, the Max Cool preset also pins the target temperature to the
        # profile minimum (mirrors the iSmart app's one-tap LOW-cool button).
        # Used by cars whose plain Cool mode is already the strongest cool, so
        # the only extra thing Max Cool adds is the coldest setpoint (e.g. the
        # MG4 EV URBAN, AH4EM — see #243).
        self.max_cool_forces_min_temp: bool = False
        self.climate_mode_defrost: int = 5    # preset "Defrost"
        # Reverse map: remoteClimateStatus values that mean "heating".
        # (cool/fan_only reverse maps already exist as climate_status_cool /
        # climate_status_fan_only above.)
        self.climate_status_heat: set = set()
        self.climate_status_defrost: set = set()
        # Fan value that engages PTC resistive heating on fan-speed cars that
        # have a heater (compressor off + this AUTO value). MG4-confirmed as 2
        # (#173). Only used when the profile defines a heat status.
        self.heat_fan_speed: int = 2
        self.heat_uses_target_temp: bool = False
        # Fixed AUTO fan value for cars with no remote fan control (the fan
        # slider is hidden and this value is always sent). None = classic
        # Low/Med/High slider. climate_fan_only_airflow makes Fan Only send the
        # separate AC-Airflow ventilation command. Both set from the profile
        # (AS33P / MG HS PHEV — see const.py, #262).
        self.climate_fan_auto: int | None = None
        self.climate_fan_only_airflow: bool = False
        # Per-model feature flags — set from VEHICLE_PROFILES on first data fetch.
        self.supports_target_soc: bool = True
        self.reliable_fuel_range_elec: bool = True
        self.charging_capacity_correction: float | None = None
        self.supports_charging_current_limit: bool = True
        self.model_year_override: str | None = None

        # Reference to the command-error Event entity (event.py), set once it
        # registers itself via register_command_error_event_entity. May be
        # None if the entity hasn't loaded yet or was removed — callers must
        # tolerate that, since the event entity is purely supplementary to
        # the persistent notification path and must never block commands.
        self._command_error_event_entity = None

        # Initialize update intervals from config_entry options, falling back to defaults if not set
        options = config_entry.options

        # Helper function to get interval from options or fallback to const.py
        def get_interval(option_key, default_interval):
            return timedelta(
                minutes=options.get(
                    option_key, int(default_interval.total_seconds() / 60)
                )
            )

        def get_delay(option_key, default_interval):
            return timedelta(
                seconds=options.get(option_key, int(default_interval.total_seconds()))
            )

        # Base update intervals
        self.default_update_interval = get_interval("update_interval", UPDATE_INTERVAL)
        self.update_interval = self.default_update_interval
        self.charging_update_interval = get_interval(
            "charging_update_interval", UPDATE_INTERVAL_CHARGING
        )
        self.dc_charging_update_interval = get_interval(
            "dc_charging_update_interval", UPDATE_INTERVAL_DC_CHARGING
        )
        self.v2x_discharging_update_interval = get_interval(
            "v2x_discharging_update_interval", UPDATE_INTERVAL_V2X_DISCHARGING
        )
        self.v2l_adapter_update_interval = get_interval(
            "v2l_adapter_update_interval", UPDATE_INTERVAL_V2L_ADAPTER
        )
        self.powered_update_interval = get_interval(
            "powered_update_interval", UPDATE_INTERVAL_POWERED
        )

        # Additional update intervals
        self.after_shutdown_update_interval = get_interval(
            "after_shutdown_update_interval", UPDATE_INTERVAL_AFTER_SHUTDOWN
        )
        self.grace_period_update_interval = get_interval(
            "grace_period_update_interval", UPDATE_INTERVAL_GRACE_PERIOD
        )

        # After action immediate and refresh intervals
        self.after_action_delay = get_delay(
            "after_action_delay", AFTER_ACTION_UPDATE_INTERVAL_DELAY
        )

        # Long-interval updates after actions
        self.alarm_long_interval = get_interval(
            "alarm_long_interval", DEFAULT_ALARM_LONG_INTERVAL
        )
        self.ac_long_interval = get_interval(
            "ac_long_interval", DEFAULT_AC_LONG_INTERVAL
        )
        self.front_defrost_long_interval = get_interval(
            "front_defrost_long_interval", DEFAULT_FRONT_DEFROST_LONG_INTERVAL
        )
        self.rear_window_heat_long_interval = get_interval(
            "rear_window_heat_long_interval", DEFAULT_REAR_WINDOW_HEAT_LONG_INTERVAL
        )
        self.lock_unlock_long_interval = get_interval(
            "lock_unlock_long_interval", DEFAULT_LOCK_UNLOCK_LONG_INTERVAL
        )
        self.charging_port_lock_long_interval = get_interval(
            "charging_port_lock_long_interval", DEFAULT_CHARGING_PORT_LOCK_LONG_INTERVAL
        )
        self.heated_seats_long_interval = get_interval(
            "heated_seats_long_interval", DEFAULT_HEATED_SEATS_LONG_INTERVAL
        )
        self.battery_heating_long_interval = get_interval(
            "battery_heating_long_interval", DEFAULT_BATTERY_HEATING_LONG_INTERVAL
        )
        self.charging_long_interval = get_interval(
            "charging_long_interval", DEFAULT_CHARGING_LONG_INTERVAL
        )
        self.sunroof_long_interval = get_interval(
            "sunroof_long_interval", DEFAULT_SUNROOF_LONG_INTERVAL
        )
        self.tailgate_long_interval = get_interval(
            "tailgate_long_interval", DEFAULT_TAILGATE_LONG_INTERVAL
        )
        self.target_soc_long_interval = get_interval(
            "target_soc_long_interval", DEFAULT_TARGET_SOC_LONG_INTERVAL
        )
        self.charging_current_long_interval = get_interval(
            "charging_current_long_interval", DEFAULT_CHARGING_CURRENT_LONG_INTERVAL
        )

        LOGGER.debug(
            f"Update intervals initialized: "
            f"Default: {self.default_update_interval}, "
            f"Charging: {self.charging_update_interval}, "
            f"Powered: {self.powered_update_interval}, "
            f"After Shutdown: {self.after_shutdown_update_interval}, "
            f"Grace Period: {self.grace_period_update_interval}, "
            f"After Action Delay: {self.after_action_delay}"
        )

        # Use the vehicle type from the config entry
        self.vehicle_type = self.config_entry.data.get("vehicle_type")

        # Vehicle capabilities
        self.has_sunroof = config_entry.options.get(
            "has_sunroof", config_entry.data.get("has_sunroof", False)
        )
        # User-supplied usable battery capacity (kWh). Highest-priority source
        # for the capacity used by the Total Battery Capacity sensor and the
        # SOC×capacity trip-energy fallback: user override > our profile override
        # > API value. None/0/blank means "no override". Applied where
        # known_battery_capacity_kwh is resolved once the series is known.
        self.battery_capacity_override = parse_capacity_override(
            config_entry.options.get(CONF_BATTERY_CAPACITY_OVERRIDE, None)
        )
        # User-supplied petrol tank size (litres). Same precedence idea as the
        # capacity override, minus the API tier — SAIC reports no tank size at
        # all, so this overrides our per-model figure and nothing else.
        self.fuel_tank_override = parse_capacity_override(
            config_entry.options.get(CONF_FUEL_TANK_OVERRIDE, None)
        )
        self.has_heated_seats = config_entry.options.get(
            "has_heated_seats", config_entry.data.get("has_heated_seats", False)
        )
        self.has_rear_heated_seats = config_entry.options.get(
            "has_rear_heated_seats",
            config_entry.data.get("has_rear_heated_seats", False),
        )
        self.has_battery_heating = config_entry.options.get(
            "has_battery_heating", config_entry.data.get("has_battery_heating", False)
        )
        self.has_steering_wheel_heat = config_entry.options.get(
            "has_steering_wheel_heat",
            config_entry.data.get("has_steering_wheel_heat", False),
        )
        self.has_window_control = config_entry.options.get(
            "has_window_control",
            config_entry.data.get("has_window_control", False),
        )
        self.has_power_tailgate = config_entry.options.get(
            "has_power_tailgate",
            config_entry.data.get("has_power_tailgate", False),
        )
        self.has_v2l = config_entry.options.get(
            "has_v2l", config_entry.data.get("has_v2l", False)
        )
        # Locally-selected front heated-seat levels, pending until the matching
        # seat switch is turned on (see select.py / switch.py). Keyed by seat
        # ("front_left"/"front_right") -> level int (0-3).
        self.pending_seat_levels: dict = {}

        # Whether the car has rear doors/windows — driven by the per-model
        # VEHICLE_PROFILES entry (see const.py), not the SAIC API's own
        # DOOR/WINDOW vehicleModelConfiguration bitmask. That API data proved
        # unreliable: it reported WINDOW='0000' for 4-door/4-window cars
        # (MG4, MGS5) exactly the same way it does for the 2-door Cyberster,
        # which suppressed valid rear window entities for those cars.
        # See issue #203. Default True until the profile is loaded on first
        # data fetch, so pre-existing installations don't lose entities
        # before _update_state runs.
        self.has_rear_doors = True
        self.has_rear_windows = True
        # Front passenger window / front defrost are present on all normally
        # profiled cars; a per-model profile can turn them off (e.g. the MG3
        # Hybrid tracks only the driver window and ignores the defrost command
        # — see #258).
        self.has_front_passenger_window = True
        self.has_front_defrost = True
        # When True, the fan-speed "Cool" mode is sent via the simple start_ac
        # command instead of the full control_climate command (for cars that
        # only honour start_ac — e.g. the MG3 Hybrid, #258).
        self.cool_uses_start_ac = False

        # Post-shutdown refresh sequence — enabled by default, opt-out via options.
        # When enabled, the coordinator fires a rapid series of refreshes after
        # detecting engine-off or door-lock, to catch plug-in within 1-3 minutes
        # without relying on SAIC's slow/unreliable poweroff notifications.
        self.enable_shutdown_refresh_sequence = config_entry.options.get(
            "enable_shutdown_refresh_sequence", True
        )
        # Negative Charging Values (#442): the option adds the switch, the
        # switch shows negative Charging Power / Current even while the
        # status says charging. Both off by default.
        self.negative_charging_switch = bool(
            config_entry.options.get(CONF_NEGATIVE_CHARGING_SWITCH, False)
        )
        # Adds Last Charge Energy (Measured). Off by default.
        self.measured_charge_energy_sensor = bool(
            config_entry.options.get(CONF_MEASURED_CHARGE_ENERGY, False)
        )
        self.negative_charging_values = bool(
            config_entry.options.get(CONF_NEGATIVE_CHARGING_VALUES, False)
        )

    # ── Account-level lock injection ─────────────────────────────────────────

    def set_api_lock(self, lock: asyncio.Lock) -> None:
        """Inject the shared account-level API lock.

        Called by __init__.async_setup_entry immediately after the coordinator
        is constructed, before async_setup() is awaited.  The lock is shared
        with all other coordinators on the same (username, region) account and
        with the SAICMGAccountPoller, ensuring that message-queue polls and
        vehicle-data fetches never race each other.
        """
        self._api_lock = lock

    def _apply_vehicle_profile(self):
        """Apply the per-model profile matching self.vehicle_series.

        Looks the series up in VEHICLE_PROFILES (falling back to
        DEFAULT_VEHICLE_PROFILE) and sets every profile-driven attribute.
        Split out of async_setup unchanged, so tests can load a car's real
        profile without the setup's API calls. Returns (profile,
        matched_series_key) for setup's own logging.
        """
        profile = DEFAULT_VEHICLE_PROFILE
        matched_series_key = None
        for series_key, series_profile in VEHICLE_PROFILES.items():
            if series_key in self.vehicle_series:
                profile = series_profile
                matched_series_key = series_key
                break

        self.min_temp = profile["min_temp"]
        self.max_temp = profile["max_temp"]
        self.temp_offset = profile["temp_offset"]
        self.known_battery_capacity_kwh = profile["battery_capacity_kwh"]
        self._profile_battery_capacity_kwh = profile["battery_capacity_kwh"]
        # Precedence: user override > our profile override > API value.
        # Applied here so every downstream capacity consumer picks it up.
        if self.battery_capacity_override is not None:
            self.known_battery_capacity_kwh = self.battery_capacity_override
        self.known_fuel_tank_litres = profile.get("fuel_tank_litres")
        self.climate_status_cool = profile.get("climate_status_cool", {3})
        self.climate_status_fan_only = profile.get("climate_status_fan_only", {2})
        self.fan_speed_low = profile.get("fan_speed_low", 1)
        self.fan_speed_medium = profile.get("fan_speed_medium", 3)
        self.fan_speed_high = profile.get("fan_speed_high", 5)
        self.temp_idx_inverted = profile.get("temp_idx_inverted", False)
        self.temp_index_map = profile.get("temp_index_map", None)
        # Climate control scheme + mode_select value map (see const.py).
        self.climate_control_scheme = profile.get("climate_control_scheme", "fan_speed")
        self.climate_mode_fan_only = profile.get("climate_mode_fan_only", 1)
        self.climate_mode_cool = profile.get("climate_mode_cool", 2)
        self.climate_mode_heat = profile.get("climate_mode_heat", 4)
        self.climate_mode_max_cool = profile.get("climate_mode_max_cool", 3)
        self.climate_mode_max_heat = profile.get("climate_mode_max_heat", None)
        self.max_cool_forces_min_temp = profile.get(
            "max_cool_forces_min_temp", False
        )
        self.climate_mode_defrost = profile.get("climate_mode_defrost", 5)
        self.climate_status_heat = profile.get("climate_status_heat", set())
        self.climate_status_defrost = profile.get("climate_status_defrost", set())
        self.heat_fan_speed = profile.get("heat_fan_speed", 2)
        # Heat at the Climate Target Temperature instead of the top of the
        # range (the MG4 app's way). Cyberster, #509.
        self.heat_uses_target_temp = profile.get("heat_uses_target_temp", False)
        self.climate_fan_auto = profile.get("climate_fan_auto", None)
        self.climate_fan_only_airflow = profile.get(
            "climate_fan_only_airflow", False
        )
        self.supports_target_soc = profile.get("supports_target_soc", True)
        self.reliable_fuel_range_elec = profile.get("reliable_fuel_range_elec", True)
        self.charging_capacity_correction = profile.get("charging_capacity_correction", None)
        self.supports_charging_current_limit = profile.get("supports_charging_current_limit", True)
        self.model_year_override = profile.get("model_year_override", None)
        # Rear door/window presence — from the vehicle profile, not the
        # API's DOOR/WINDOW bitmask (see issue #203; that bitmask data is
        # unreliable for WINDOW across models). Defaults to True (has
        # rear doors/windows) for any unprofiled or 4-door/4-window car.
        self.has_rear_doors = profile.get("has_rear_doors", True)
        self.has_rear_windows = profile.get("has_rear_windows", True)
        self.has_front_passenger_window = profile.get(
            "has_front_passenger_window", True
        )
        self.has_front_defrost = profile.get("has_front_defrost", True)
        self.cool_uses_start_ac = profile.get("cool_uses_start_ac", False)
        # How this car's HIGH preset should be sent, when it has been
        # confirmed to differ from the generic max-heat/heat behaviour --
        # {"mode": int, "ac_on": bool}, at max_temp. See const.py (MIS3E).
        self.climate_preset_high = profile.get("climate_preset_high", None)
        self.climate_preset_low = profile.get("climate_preset_low", None)
        self.climate_ac_flag = profile.get("climate_ac_flag", True)
        # Readings only exposed on models where they have been checked (#408).
        self.charge_current_request_factor = profile.get(
            "charge_current_request_factor"
        )
        self.obc_input_current_factor = profile.get("obc_input_current_factor")
        self.obc_input_voltage_factor = profile.get("obc_input_voltage_factor")
        # A raw tyre value this model sends on all four tyres when it has no
        # reading (EP21: 55 while off, #504). See tyres.py.
        self.tyre_pressure_no_reading_raw = profile.get("tyre_pressure_no_reading_raw")
        self.handbrake_reported = bool(profile.get("handbrake_reported", False))
        self.aux_battery_voltage_correction = profile.get(
            "aux_battery_voltage_correction"
        )
        return profile, matched_series_key

    def backend_supports(self, feature: Feature) -> bool:
        """Return True if this vehicle's backend supports *feature*.

        Backends (see backends/__init__.py) declare which command/data
        families they implement AND have confirmed on a real car.  Entity
        platforms combine this with the per-vehicle "if equipped" flags:
        an entity exists only when the backend supports the feature and the
        vehicle has it.  Clients that predate the backend split declare no
        feature set and are treated as fully featured (global behaviour).
        """
        return _backend_supports(self.client, feature)

    # ── Real-time push (called by PushListener) ──────────────────────────────

    @property
    def push_enabled(self) -> bool:
        """True if push is switched on for this car and the backend has it.

        Absent means off: cars set up before push existed stay as they were
        until the owner turns it on (a Repair item suggests it).
        """
        return bool(
            self.config_entry.options.get(CONF_PUSH_NOTIFICATIONS, False)
        ) and self.backend_supports(Feature.PUSH_NOTIFICATIONS)

    def record_push(self, message, *, stale: bool = False) -> None:
        """Remember the latest push, and the latest of its kind, for the sensors.

        A stale push (SAIC replaying old ones after downtime) counts as the
        latest push but not as the latest start or charge end: nothing just
        happened.
        """
        self.push_count += 1
        now = utcnow()
        self.last_push = {
            "at": now,
            "message_type": message.message_type,
            "title": message.title,
            "stale": stale,
        }
        if not stale and message.message_type:
            self.last_push_by_type[message.message_type] = {
                "at": now,
                "battery_percent": percent_in_text(getattr(message, "body", None)),
            }
        self.async_update_listeners()

    async def async_handle_vehicle_start(self, started_at: datetime) -> None:
        """A push says the car has started: pre-apply it and refresh now.

        Same as the message poller does when it finds the start in the queue,
        only seconds after it happened rather than up to a poll later. Does
        nothing in Holiday Mode Fully Quiet, which is the owner asking that
        nothing wakes the car or changes the polling.
        """
        if self.holiday_fully_quiet_active:
            LOGGER.info(
                "Coordinator VIN %s: start push ignored, Holiday Mode Fully "
                "Quiet is on",
                self.vin,
            )
            return
        self.hint_vehicle_started(started_at)
        await self.async_trigger_refresh("engine start (push)")

    # ── Event-driven refresh (called by SAICMGAccountPoller) ─────────────────

    async def async_trigger_refresh(self, reason: str = "message event") -> None:
        """Immediately request a data refresh, triggered by an alarm message.

        Called by SAICMGAccountPoller when it detects a significant event
        (engine start, shutdown, charging) for this coordinator's VIN.
        Message events use HA's debouncer. A parked confirmation already
        has one coalesced task and needs to keep its eligibility guard.

        Args:
            reason: short human-readable description for log output.
        """
        if reason == PARKED_LOCK_REFRESH:
            if self._parked_lock_eligible() and not getattr(self, "refresh_in_progress", False):
                data = await self._run_update_cycle()
                if data is not self.data:
                    self.async_set_updated_data(data)
            return
        if self.holiday_fully_quiet_active:
            LOGGER.info(
                "Coordinator VIN %s: event-driven refresh (%s) skipped, Holiday "
                "Mode Fully Quiet is on",
                self.vin,
                reason,
            )
            return
        LOGGER.info(
            "Coordinator VIN %s: event-driven refresh requested — %s",
            self.vin,
            reason,
        )
        await self.async_request_refresh()

    def _set_parked_lock_watch(self, enabled: bool) -> None:
        client = getattr(self, "client", None)
        self._parked_lock_enabled = (
            enabled and not is_india_backend(client)
            and callable(getattr(client, "get_cached_vehicle_status", None))
        )
        unsub = getattr(self, "_parked_lock_unsub", None)
        if self._parked_lock_enabled:
            if unsub is None:
                self._parked_lock_unsub = async_call_later(
                    self.hass, PARKED_LOCK_INTERVAL, self._parked_lock_tick
                )
        else:
            if unsub is not None:
                unsub()
                self._parked_lock_unsub = None
            self._cancel_parked_lock_check()

    def _cancel_parked_lock_check(self) -> None:
        task = getattr(self, "_parked_lock_task", None)
        if task is not None and not task.done():
            task.cancel()

    @ha_callback
    def _parked_lock_tick(self, _now) -> None:
        self._parked_lock_unsub = None
        if getattr(self, "_parked_lock_enabled", False):
            self._set_parked_lock_watch(True)
            self.request_parked_lock_check()

    def _parked_lock_eligible(self) -> bool:
        return (
            getattr(self, "_parked_lock_enabled", False)
            and getattr(self, "live_polling", True)
            and not self.holiday_mode
            and not self.is_powered_on
            and not getattr(self, "_power_on_unconfirmed", False)
            and (self._shutdown_refresh_task is None or self._shutdown_refresh_task.done())
            and not getattr(self, "_action_interval_active", False)
        )

    @ha_callback
    def request_parked_lock_check(self) -> bool:
        """Share a pending read or confirmation with timer and push callers."""
        task = getattr(self, "_parked_lock_task", None)
        if (
            not self._parked_lock_eligible()
            or getattr(self, "_parked_lock_status", None) is None
            or datetime.now(timezone.utc).timestamp() < getattr(self, "_parked_next_read", 0)
            or getattr(self, "refresh_in_progress", False)
            or (task is not None and not task.done())
        ):
            return False
        self._parked_lock_task = self.config_entry.async_create_background_task(
            self.hass, self._async_check_parked_lock(), "mg_saic_parked_lock"
        )
        return True

    def _confirming_parked_lock(self) -> bool:
        task = getattr(self, "_parked_lock_task", None)
        return task is not None and task is asyncio.current_task()

    def _remember_parked_status(self, status) -> None:
        """Keep the freshest full reading, never the restored or stored copy."""
        epoch = _parked_status_epoch(status, datetime.now(timezone.utc))
        basic = getattr(status, "basicVehicleStatus", None)
        lock = getattr(basic, "lockStatus", None)
        previous = getattr(self, "_parked_lock_status", None)
        if (
            epoch is None or type(lock) is not int or lock not in (0, 1)
            or (previous is not None and epoch <= previous[0])
        ):
            return
        doors = ["driverDoor", "passengerDoor"]
        if getattr(self, "has_rear_doors", True):
            doors.extend(("rearLeftDoor", "rearRightDoor"))
        values = [getattr(basic, door, None) for door in doors]
        if all(value == 0 for value in values):
            self._parked_door_checked = False
        self._parked_lock_status = (epoch, lock, 1 in values)
        # A regular poll can confirm the reading before a retry is due.
        if epoch >= getattr(self, "_parked_lock_checked_epoch", float("inf")):
            self._parked_retry_at = float("inf")
        # Advancing full timestamps alone do not resolve a disagreement.
        if previous is not None and lock != previous[1]:
            self._parked_lock_conflict = None

    async def _async_check_parked_lock(self) -> None:
        try:
            async with self._api_lock or asyncio.Lock():
                if not self._parked_lock_eligible() or getattr(self, "refresh_in_progress", False):
                    return
                self._parked_next_read = datetime.now(timezone.utc).timestamp() + 30
                reply = await self.client.get_cached_vehicle_status(self.vin)
            now = datetime.now(timezone.utc)
            epoch = _parked_status_epoch(reply, now)
            if epoch is None or not self._parked_lock_eligible():
                return
            full_epoch, full_lock, open_door = self._parked_lock_status
            if epoch <= max(full_epoch, getattr(self, "_parked_cache_epoch", 0)):
                return
            lock = stored_lock_status(summarise_cached_status(reply, now))
            if lock is None:
                return
            self._parked_cache_epoch = epoch
            conflict = getattr(self, "_parked_lock_conflict", None)
            if conflict is not None and lock == full_lock:
                if full_epoch >= conflict:
                    self._parked_lock_conflict = None
                return
            if lock == full_lock and not open_door:
                return
            # One retry on newer evidence after ten minutes, then wait for
            # ordinary polling to resolve the disagreement.
            if lock != full_lock:
                repeated = conflict is not None
                self._parked_lock_conflict = conflict or epoch
            else:
                repeated = getattr(self, "_parked_door_checked", False)
            if repeated and now.timestamp() < self._parked_retry_at:
                return
            self._parked_retry_at = float("inf") if repeated else now.timestamp() + 600
            if open_door:
                self._parked_door_checked = True
            self._parked_lock_checked_epoch = epoch
            self._parked_lock_expected_full = full_epoch
            await self.async_trigger_refresh(PARKED_LOCK_REFRESH)
        except Exception as err:  # noqa: BLE001 - normal polling remains available
            LOGGER.debug("Parked lock check failed: %s", err)

    async def _fetch_parked_live(self, method: str, check_generic):
        """Guard each live call, including the client's authentication retry."""
        async def read(vin):
            if self._parked_lock_eligible():
                return await getattr(self.client.saic_api, method)(vin)
            return None

        reply = await self.client._make_api_call(read, self.vin)
        if reply is not None and not check_generic(reply):
            return reply
        return None

    def hint_vehicle_started(self, started_at: datetime) -> None:
        """Pre-apply powered-on state from a vehicle-start alarm message timestamp.

        Called by SAICMGAccountPoller when it receives a type-323 (vehicle
        start) message, *before* the confirming vehicle-status poll arrives.
        This pre-sets:

        - ``is_powered_on = True``
        - ``last_powered_on_time = started_at``   (message timestamp, not poll time)
        - Immediately switches ``update_interval`` to ``powered_update_interval``

        so that the coordinator begins rapid polling right away rather than
        waiting up to one full default interval (which could be hours for
        users with long idle intervals).

        The confirming poll in ``_update_state`` will still run normally —
        if it sees ``powerMode=2`` it keeps the hint state; if it sees
        ``powerMode`` as something else (e.g. the message was spurious), it
        corrects the state as usual.

        Guards:
        - If ``is_powered_on`` is already ``True`` and ``last_powered_on_time``
          is *newer* than ``started_at``, the hint is a no-op (a confirmed poll
          already has more accurate data).
        - If an action-interval sequence is active, ``_adjust_update_interval``
          will skip the reschedule as usual.

        Args:
            started_at: timezone-aware datetime derived from the vehicle-start
                        message.  Callers must ensure UTC-aware before passing.
        """
        # A power-on time can never be in the future. Clamp defensively so a
        # bad message timestamp can't poison the power-on time or the duration
        # maths downstream, regardless of the caller.
        now_utc = datetime.now(timezone.utc)
        if started_at > now_utc:
            LOGGER.debug(
                "hint_vehicle_started: VIN %s clamping future start time "
                "%s to now (%s)",
                self.vin,
                started_at,
                now_utc,
            )
            started_at = now_utc

        # Guard: don't regress a more-recent confirmed power-on timestamp
        if (
            self.is_powered_on
            and self.last_powered_on_time is not None
            and self.last_powered_on_time >= started_at
        ):
            LOGGER.debug(
                "hint_vehicle_started: VIN %s already powered on with newer "
                "timestamp (%s >= %s) — no-op",
                self.vin,
                self.last_powered_on_time,
                started_at,
            )
            return

        LOGGER.info(
            "hint_vehicle_started: VIN %s — pre-setting powered-on at %s "
            "(was: is_powered_on=%s, last_powered_on=%s)",
            self.vin,
            started_at,
            self.is_powered_on,
            self.last_powered_on_time,
        )

        self.is_powered_on = True
        self._cancel_parked_lock_check()
        self.last_powered_on_time = started_at
        # Counted from now, not the message time: a message that arrives late
        # still gets the full window for a poll to confirm it.
        self._power_on_confirmed_at = now_utc
        self._power_on_unconfirmed = False
        self._save_activity_times_if_changed()

        # Immediately switch to the powered interval so the next scheduled
        # poll fires at the rapid powered-on cadence, not the slow idle cadence.
        # _adjust_update_interval is the single source of truth for interval
        # selection and scheduling — call it rather than setting update_interval
        # directly, so all action-interval / grace-period guards apply correctly.
        self._adjust_update_interval()

        # Notify listeners so the last_powered_on sensor updates immediately
        # (before the poll confirms it), giving users an accurate start time.
        self.async_update_listeners()

    # Update Options
    async def async_update_options(self, options):
        """Update options and reschedule refresh."""

        # Helper functions to get intervals
        def get_interval(option_key, default_interval):
            """Retrieve interval in minutes from options or fallback to default."""
            return timedelta(
                minutes=options.get(
                    option_key, int(default_interval.total_seconds() / 60)
                )
            )

        def get_interval_hours(option_key, default_interval):
            """Retrieve interval in hours from options or fallback to default."""
            return timedelta(
                hours=options.get(
                    option_key, int(default_interval.total_seconds() / 3600)
                )
            )

        def get_delay(option_key, default_interval):
            """Retrieve delay in seconds from options or fallback to default."""
            return timedelta(
                seconds=options.get(option_key, int(default_interval.total_seconds()))
            )

        # Update all update intervals
        self.default_update_interval = get_interval("update_interval", UPDATE_INTERVAL)
        self.update_interval = self.default_update_interval
        self.charging_update_interval = get_interval(
            "charging_update_interval", UPDATE_INTERVAL_CHARGING
        )
        self.dc_charging_update_interval = get_interval(
            "dc_charging_update_interval", UPDATE_INTERVAL_DC_CHARGING
        )
        self.v2x_discharging_update_interval = get_interval(
            "v2x_discharging_update_interval", UPDATE_INTERVAL_V2X_DISCHARGING
        )
        self.v2l_adapter_update_interval = get_interval(
            "v2l_adapter_update_interval", UPDATE_INTERVAL_V2L_ADAPTER
        )
        self.powered_update_interval = get_interval(
            "powered_update_interval", UPDATE_INTERVAL_POWERED
        )

        self.after_shutdown_update_interval = get_interval(
            "after_shutdown_update_interval", UPDATE_INTERVAL_AFTER_SHUTDOWN
        )
        self.grace_period_update_interval = get_interval(
            "grace_period_update_interval", UPDATE_INTERVAL_GRACE_PERIOD
        )

        self.after_action_delay = get_delay(
            "after_action_delay", AFTER_ACTION_UPDATE_INTERVAL_DELAY
        )

        # Long-interval updates after actions
        self.alarm_long_interval = get_interval(
            "alarm_long_interval", DEFAULT_ALARM_LONG_INTERVAL
        )
        self.ac_long_interval = get_interval(
            "ac_long_interval", DEFAULT_AC_LONG_INTERVAL
        )
        self.front_defrost_long_interval = get_interval(
            "front_defrost_long_interval", DEFAULT_FRONT_DEFROST_LONG_INTERVAL
        )
        self.rear_window_heat_long_interval = get_interval(
            "rear_window_heat_long_interval", DEFAULT_REAR_WINDOW_HEAT_LONG_INTERVAL
        )
        self.lock_unlock_long_interval = get_interval(
            "lock_unlock_long_interval", DEFAULT_LOCK_UNLOCK_LONG_INTERVAL
        )
        self.charging_port_lock_long_interval = get_interval(
            "charging_port_lock_long_interval", DEFAULT_CHARGING_PORT_LOCK_LONG_INTERVAL
        )
        self.heated_seats_long_interval = get_interval(
            "heated_seats_long_interval", DEFAULT_HEATED_SEATS_LONG_INTERVAL
        )
        self.battery_heating_long_interval = get_interval(
            "battery_heating_long_interval", DEFAULT_BATTERY_HEATING_LONG_INTERVAL
        )
        self.charging_long_interval = get_interval(
            "charging_long_interval", DEFAULT_CHARGING_LONG_INTERVAL
        )
        self.sunroof_long_interval = get_interval(
            "sunroof_long_interval", DEFAULT_SUNROOF_LONG_INTERVAL
        )
        self.tailgate_long_interval = get_interval(
            "tailgate_long_interval", DEFAULT_TAILGATE_LONG_INTERVAL
        )
        self.target_soc_long_interval = get_interval(
            "target_soc_long_interval", DEFAULT_TARGET_SOC_LONG_INTERVAL
        )
        self.charging_current_long_interval = get_interval(
            "charging_current_long_interval", DEFAULT_CHARGING_CURRENT_LONG_INTERVAL
        )

        # Update capabilities from options
        self.has_sunroof = options.get("has_sunroof", self.has_sunroof)
        self.has_heated_seats = options.get("has_heated_seats", self.has_heated_seats)
        self.has_rear_heated_seats = options.get(
            "has_rear_heated_seats", self.has_rear_heated_seats
        )
        self.has_battery_heating = options.get(
            "has_battery_heating", self.has_battery_heating
        )
        self.has_steering_wheel_heat = options.get(
            "has_steering_wheel_heat", self.has_steering_wheel_heat
        )
        self.has_window_control = options.get(
            "has_window_control", self.has_window_control
        )
        self.has_power_tailgate = options.get(
            "has_power_tailgate", getattr(self, "has_power_tailgate", False)
        )
        self.has_v2l = options.get("has_v2l", getattr(self, "has_v2l", False))
        self.enable_shutdown_refresh_sequence = options.get(
            "enable_shutdown_refresh_sequence", self.enable_shutdown_refresh_sequence
        )
        self.negative_charging_switch = bool(
            options.get(CONF_NEGATIVE_CHARGING_SWITCH, False)
        )
        self.measured_charge_energy_sensor = bool(
            options.get(CONF_MEASURED_CHARGE_ENERGY, False)
        )
        self.negative_charging_values = bool(
            options.get(CONF_NEGATIVE_CHARGING_VALUES, False)
        )
        self.holiday_mode = options.get("holiday_mode", self.holiday_mode)
        self.holiday_mode_until = parse_holiday_until(options.get(CONF_HOLIDAY_MODE_UNTIL))
        self.holiday_fully_quiet = bool(options.get(CONF_HOLIDAY_FULLY_QUIET, False))
        self._arm_holiday_until()
        self.holiday_update_interval = get_interval_hours(
            CONF_HOLIDAY_UPDATE_INTERVAL, self.holiday_update_interval
        )
        quiet_before = (self.quiet_hours, self.quiet_hours_start, self.quiet_hours_end)
        charger_before = (
            getattr(self, "quiet_charger_entity", None),
            getattr(self, "charger_all_day", False),
            getattr(self, "quiet_hours", False),
        )
        self.quiet_charger_entity = options.get(CONF_QUIET_CHARGER_ENTITY) or None
        self.charger_all_day = bool(options.get(CONF_CHARGER_ALL_DAY, False))
        self.quiet_hours = bool(options.get(CONF_QUIET_HOURS, False))
        self.quiet_hours_start = parse_hhmm(
            options.get(CONF_QUIET_HOURS_START), self.quiet_hours_start
        )
        self.quiet_hours_end = parse_hhmm(
            options.get(CONF_QUIET_HOURS_END), self.quiet_hours_end
        )
        if (self.quiet_hours, self.quiet_hours_start, self.quiet_hours_end) != quiet_before:
            # New times: follow them from now. (Toggling the option itself
            # reloads the integration, so its entities appear or go.)
            before = self.live_polling
            self._start_quiet_hours()
            if self.quiet_hours and self.live_polling != before:
                self._save_live_polling()
        if (
            self.quiet_charger_entity,
            self.charger_all_day,
            self.quiet_hours,
        ) != charger_before:
            self._watch_charger()
        self.stale_data_threshold = timedelta(
            hours=options.get(
                CONF_STALE_DATA_THRESHOLD,
                int(self.stale_data_threshold.total_seconds() / 3600),
            )
        )

        # Battery capacity override: re-read from the just-saved options and
        # recompute the effective capacity. Without this, saving a new/cleared
        # override here had no effect until the integration was fully reloaded
        # (async_setup, where this is first resolved, doesn't run again on a
        # plain options save) — the sensor kept showing the stale/API value.
        self.battery_capacity_override = parse_capacity_override(
            options.get(CONF_BATTERY_CAPACITY_OVERRIDE, None)
        )
        self.fuel_tank_override = parse_capacity_override(
            options.get(CONF_FUEL_TANK_OVERRIDE, None)
        )
        self._apply_official_battery_health(options)
        self.known_battery_capacity_kwh = (
            self.battery_capacity_override
            if self.battery_capacity_override is not None
            else self._profile_battery_capacity_kwh
        )

        LOGGER.debug(
            f"Update intervals updated via options: "
            f"Default: {self.default_update_interval}, "
            f"Charging: {self.charging_update_interval}, "
            f"Powered: {self.powered_update_interval}, "
            f"After Shutdown: {self.after_shutdown_update_interval}, "
            f"Grace Period: {self.grace_period_update_interval}, "
            f"After Action Delay: {self.after_action_delay}, "
            f"Alarm: {self.alarm_long_interval}, "
            f"AC: {self.ac_long_interval}, "
            f"Front Defrost: {self.front_defrost_long_interval}, "
            f"Rear Window Heat: {self.rear_window_heat_long_interval}, "
            f"Lock/Unlock: {self.lock_unlock_long_interval}, "
            f"Charging Port Lock: {self.charging_port_lock_long_interval}, "
            f"Heated Seats: {self.heated_seats_long_interval}, "
            f"Battery Heating: {self.battery_heating_long_interval}, "
            f"Charging: {self.charging_long_interval}, "
            f"Sunroof: {self.sunroof_long_interval}, "
            f"Tailgate: {self.tailgate_long_interval}, "
            f"Target SOC: {self.target_soc_long_interval}, "
            f"Charging Current: {self.charging_current_long_interval}"
        )

        if not getattr(self, "_action_interval_active", False):
            self._adjust_update_interval()
            # Notify entities so the Next/Last Update Time sensors reflect the
            # new interval immediately (e.g. when holiday mode is toggled, which
            # reschedules without a data fetch). Without this the time sensors
            # would keep showing the previous schedule until the next poll.
            self.async_update_listeners()
        else:
            self.next_update_time = utcnow() + self.update_interval
            self.async_update_listeners()

        self._set_parked_lock_watch(bool(options.get(CONF_PARKED_LOCK_CHECKS, False)))
        if not self._parked_lock_eligible():
            self._cancel_parked_lock_check()

    # --- Last Powered On / Off / Vehicle Activity across restarts ----------
    _ACTIVITY_TIME_ATTRS = {
        "last_powered_on": "last_powered_on_time",
        "last_powered_off": "last_powered_off_time",
        "last_vehicle_activity": "last_vehicle_activity",
    }

    def _restore_activity_times(self) -> None:
        """Put back the real times from before a restart.

        Primary source: the integration's own storage (trip stats store),
        written whenever one of the times changes. Fallback, for the first
        start after upgrading (nothing stored yet) or an integration reload:
        the sensors' current states, looked up by their real entity IDs via
        the entity registry. Previously this looked for
        sensor.mg_saic_<VIN>_last_powered_off, an ID the sensors never have,
        so every restart fell back to "24 hours ago" for all three (#262).
        """
        stored = (
            getattr(self.trip_stats, "activity_times", None)
            if self.trip_stats is not None
            else None
        ) or {}
        fallback = datetime.now(timezone.utc) - timedelta(hours=24)
        for key, attr in self._ACTIVITY_TIME_ATTRS.items():
            value = _parse_utc(stored.get(key)) or self._activity_time_from_state(key)
            if value is None:
                LOGGER.debug(
                    "No saved %s for VIN %s — starting from 24 hours ago",
                    key,
                    self.vin,
                )
                value = fallback
            setattr(self, attr, value)
        self._saved_activity_times = self._activity_times_snapshot()

    # Quiet charging's controls as they were in 1.4.0-beta1 to beta4, by
    # platform and unique-id suffix. Renamed (and the switch's on/off swapped),
    # so the old entities would otherwise linger as "unavailable".
    _RENAMED_QUIET_ENTITIES = (
        ("switch", "quiet_hours_live_polling"),
        ("time", "quiet_hours_start"),
        ("time", "quiet_hours_end"),
    )

    def _remove_renamed_quiet_entities(self) -> None:
        """Drop the beta1-beta4 quiet hours entities from the registry."""
        try:
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(self.hass)
            for platform, suffix in self._RENAMED_QUIET_ENTITIES:
                unique_id = f"{self.config_entry.entry_id}_{self.vin}_{suffix}"
                entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
                if entity_id:
                    registry.async_remove(entity_id)
                    LOGGER.info(
                        "Removed %s: renamed in 1.4.0-beta5 (Quiet Charging)",
                        entity_id,
                    )
        except Exception as err:  # noqa: BLE001 - best effort only
            LOGGER.debug("Could not tidy renamed quiet entities: %s", err)

    def _activity_time_from_state(self, key):
        """The sensor's current state as a datetime, if it has a usable one."""
        try:
            from homeassistant.helpers import entity_registry as er

            unique_id = f"{self.config_entry.entry_id}_{self.vin}_{key}"
            entity_id = er.async_get(self.hass).async_get_entity_id(
                "sensor", DOMAIN, unique_id
            )
            state = self.hass.states.get(entity_id) if entity_id else None
        except Exception:  # noqa: BLE001 - best effort only
            return None
        return _parse_utc(getattr(state, "state", None))

    def _activity_times_snapshot(self) -> dict:
        snapshot = {}
        for key, attr in self._ACTIVITY_TIME_ATTRS.items():
            value = getattr(self, attr, None)
            snapshot[key] = value.isoformat() if isinstance(value, datetime) else None
        return snapshot

    def _save_activity_times_if_changed(self) -> None:
        """Persist the three times when any of them has moved on."""
        if self.trip_stats is None:
            return
        snapshot = self._activity_times_snapshot()
        if snapshot == getattr(self, "_saved_activity_times", None):
            return
        self._saved_activity_times = snapshot
        self.trip_stats.activity_times = snapshot
        self._schedule_trip_save()

    async def async_setup(self):
        """Set up the coordinator."""
        self.is_initial_setup = True
        vin = self.vin
        self._remove_renamed_quiet_entities()

        # Trip/efficiency statistics (#301). Load the persisted open/last trip
        # so a drive in progress survives a restart and the sensors repopulate.
        try:
            india = is_india_backend(getattr(self, "client", None))
            self.trip_stats = TripStatsManager(
                self.hass, self.config_entry.entry_id, self.vin, india=india
            )
            await self.trip_stats.async_load()
            if getattr(self.trip_stats, "charging_flag_seen", False) is True:
                self._charging_flag_seen = True
            self.counter_reset_guard = SinceChargeCounterGuard.from_dict(
                self.trip_stats.counter_reset_guard, india=india
            )
            self._apply_official_battery_health(self.config_entry.options)
            if self.counter_reset_guard.repair_one_sided_hold():
                if india and hasattr(self.counter_reset_guard, "india_provenance"):
                    for key in ("offset_km", "offset_kwh"):
                        if not getattr(self.counter_reset_guard, key):
                            self.counter_reset_guard.india_provenance[key] = {"source": "constant", "value": 0}
                LOGGER.info(
                    "VIN %s: cleared a since-charge hold built up by the car's "
                    "figure wobbling, not resetting -- Power Usage / Mileage "
                    "Since Last Charge show the car's own figures again (#436)",
                    self.vin,
                )
                self.trip_stats.counter_reset_guard = self.counter_reset_guard.to_dict(india=india)
                self._schedule_trip_save()
        except Exception as e:  # noqa: BLE001 - stats must never block setup
            LOGGER.warning("Trip stats unavailable for VIN %s: %s", self.vin, e)
            self.trip_stats = None

        # Restore Last Powered On / Last Powered Off / Last Vehicle Activity.
        self._restore_activity_times()
        # And the car's last status and charging data, for if it doesn't
        # answer now.
        self._restore_saved_vehicle_data()

        try:
            await asyncio.wait_for(
                self.async_config_entry_first_refresh(),
                timeout=STARTUP_API_TIMEOUT,
            )
        except asyncio.TimeoutError:
            raise ConfigEntryNotReady(
                f"MG SAIC API did not respond within {STARTUP_API_TIMEOUT}s at "
                f"startup for VIN {vin} — HA will retry automatically in the background."
            )
        except Exception as e:
            if is_india_backend(getattr(self, "client", None)):
                raise_india_login_error(e)
            raise ConfigEntryNotReady(
                f"MG SAIC API unavailable at startup for VIN {vin}: {e} "
                f"— HA will retry automatically in the background."
            )

        if "info" in self.data and self.data["info"]:
            # Find the vehicle info matching the current VIN
            vin_info = next(
                (v for v in self.data.get("info", []) if v.vin == vin), None
            )

            if not vin_info:
                LOGGER.error(f"No vehicle data found for VIN: {vin}")
                raise UpdateFailed("No matching vehicle data found.")

            # Store the matching vehicle info
            self.vin_info = vin_info

            # Get vehicle series from API response
            self.vehicle_series = getattr(vin_info, "series", "").upper()

            # Look up the per-model profile (temperature range/offset and
            # known battery capacity) by matching the series against
            # VEHICLE_PROFILES. Falls back to DEFAULT_VEHICLE_PROFILE for
            # any series not yet profiled (e.g. MG5, ZS EV).
            profile, matched_series_key = self._apply_vehicle_profile()

            LOGGER.debug(
                "Vehicle series detected: %s (profile: %s). "
                "Temperature range: %d-%d°C, Offset: %d, "
                "Temp index inverted: %s, "
                "Fan speeds: low=%d mid=%d high=%d, "
                "Cool status codes: %s, "
                "Climate scheme: %s, "
                "Rear doors: %s, Rear windows: %s",
                self.vehicle_series,
                matched_series_key or "default/unprofiled",
                self.min_temp,
                self.max_temp,
                self.temp_offset,
                self.temp_idx_inverted,
                self.fan_speed_low,
                self.fan_speed_medium,
                self.fan_speed_high,
                self.climate_status_cool,
                self.climate_control_scheme,
                self.has_rear_doors,
                self.has_rear_windows,
            )
            if self.known_battery_capacity_kwh is not None:
                LOGGER.debug(
                    "Known battery capacity override for series %s: %.1f kWh "
                    "(overrides unreliable API-reported value)",
                    self.vehicle_series,
                    self.known_battery_capacity_kwh,
                )

            # NOTE: rear door/window presence is no longer derived from the
            # API's DOOR/WINDOW vehicleModelConfiguration bitmask. That data
            # proved unreliable — MG4 and MGS5 (both 4-door, 4-window cars)
            # report WINDOW='0000' identically to the 2-door Cyberster, which
            # incorrectly suppressed valid rear window entities for them
            # (issue #203). has_rear_doors/has_rear_windows are now set from
            # the VEHICLE_PROFILES entry above instead (see EC32 for the
            # Cyberster override).

        else:
            LOGGER.error(f"No 'info' data found for VIN: {vin}")
            raise ConfigEntryNotReady(
                f"No vehicle info returned by SAIC API for VIN {vin}. "
                f"HA will retry automatically."
            )

        # Update capabilities from options
        self.has_sunroof = self.config_entry.options.get(
            "has_sunroof", self.has_sunroof
        )
        self.has_heated_seats = self.config_entry.options.get(
            "has_heated_seats", self.has_heated_seats
        )
        self.has_rear_heated_seats = self.config_entry.options.get(
            "has_rear_heated_seats", self.has_rear_heated_seats
        )
        self.has_battery_heating = self.config_entry.options.get(
            "has_battery_heating", self.has_battery_heating
        )
        self.has_steering_wheel_heat = self.config_entry.options.get(
            "has_steering_wheel_heat", self.has_steering_wheel_heat
        )
        self.has_window_control = self.config_entry.options.get(
            "has_window_control", self.has_window_control
        )
        self.has_power_tailgate = self.config_entry.options.get(
            "has_power_tailgate", getattr(self, "has_power_tailgate", False)
        )
        self.has_v2l = self.config_entry.options.get(
            "has_v2l", getattr(self, "has_v2l", False)
        )

        self.is_initial_setup = False

        self._start_quiet_hours(restore=True)
        self._watch_charger()
        self._arm_holiday_until()
        self._set_parked_lock_watch(
            bool(self.config_entry.options.get(CONF_PARKED_LOCK_CHECKS, False))
        )

        # NOTE: set_alarm_switches and message-queue polling are no longer
        # managed here.  Both are handled by __init__.async_setup_entry under
        # the shared api_lock, and the SAICMGAccountPoller owns the poll loop
        # for the whole account.  See __init__.py and message_poller.py.

        return True

    async def _async_update_data(self):
        """Coordinator entry point.

        Wraps the real update cycle so that a failed cycle doesn't leave the
        coordinator parked on a long idle interval. When the cycle raises before
        interval selection runs (e.g. a transient "return code 4" that exhausts
        its retries), the last successful cycle's interval would otherwise stand
        — which can be several hours — so an active charge that began just before
        the failed poll would go unpolled until the next idle wake-up (#238).

        On failure we shorten the next retry (capped so it never *lengthens* an
        already-short interval), but only for a bounded number of consecutive
        failures, so a car that is genuinely away or asleep isn't polled every
        few minutes forever. Any successful cycle resets the counter.
        """
        self._cancel_parked_lock_check()
        try:
            if getattr(self, "_scheduled_refresh", False) and self.holiday_fully_quiet_active:
                # Holiday Mode Fully Quiet (#460): nothing goes to the car,
                # whatever it is doing. Update Vehicle Data and commands still do.
                LOGGER.debug(
                    "Holiday Mode Fully Quiet: scheduled update for VIN %s skipped; "
                    "the car is not contacted",
                    self.vin,
                )
                if not getattr(self, "_action_interval_active", False):
                    self._adjust_update_interval()
                return self.data
            if (
                getattr(self, "_scheduled_refresh", False)
                and self.quiet_active
                and not self.is_powered_on
            ):
                data = await self._quiet_hours_update()
            else:
                data = await self._run_update_cycle()
                if self.quiet_active and not self.is_powered_on:
                    # A live poll from elsewhere during quiet hours (Update
                    # Vehicle Data, an automation, a SAIC message) that finds
                    # the car charging still needs the "has it finished?"
                    # check, or HA shows Charging until the end time (#269).
                    self._after_quiet_live_poll(data)
        except Exception as err:
            self._consecutive_update_failures += 1
            self._last_poll_result = DATA_FRESHNESS_FAILED
            if self._consecutive_update_failures <= MAX_FAST_RETRIES_AFTER_FAILURE:
                # Possibly a transient failure at the start of a charge — retry
                # soon, capped so we never lengthen an already-short interval.
                self.update_interval = min(
                    self.update_interval, self.failure_retry_interval
                )
                LOGGER.debug(
                    "Update cycle failed for VIN %s (failure %d/%d); retrying in "
                    "%s instead of the idle interval.",
                    self.vin,
                    self._consecutive_update_failures,
                    MAX_FAST_RETRIES_AFTER_FAILURE,
                    self.update_interval,
                )
            else:
                # Sustained failure: the car is probably genuinely away or
                # asleep. Fall back to the normal idle cadence so we don't keep
                # polling (and risk waking) it every few minutes indefinitely.
                self.update_interval = self.default_update_interval
                LOGGER.debug(
                    "Update cycle still failing for VIN %s after %d fast retries; "
                    "backing off to the idle interval (%s).",
                    self.vin,
                    MAX_FAST_RETRIES_AFTER_FAILURE,
                    self.update_interval,
                )
            self._note_cycle_failed_for_charging(err)
            raise
        else:
            self._consecutive_update_failures = 0
            return data

    async def _run_update_cycle(self):
        """One poll of the car, shown by the Data Refresh sensor while it runs."""
        self._set_refresh_state(True, "vehicle info")
        try:
            return await self._run_update_cycle_inner()
        finally:
            self._set_refresh_state(False)

    def add_refresh_listener(self, callback):
        """Call ``callback`` whenever the Data Refresh state changes."""
        listeners = self.__dict__.setdefault("_refresh_listeners", [])
        listeners.append(callback)

        def remove():
            if callback in listeners:
                listeners.remove(callback)

        return remove

    def _set_refresh_state(self, running: bool, step: str | None = None) -> None:
        """A poll started, moved on, or finished.

        A poll of a car that isn't answering can take about 4 minutes (5 tries,
        each ~30 s of SAIC trying the car plus 15 s before the next), and
        nothing on screen changed until it ended (James, 15 Oct 2026: Last
        Update Time "6 minutes ago" after pressing Update Vehicle Data).
        """
        now = datetime.now(timezone.utc)
        was_running = getattr(self, "refresh_in_progress", False)
        if running and not was_running:
            self.refresh_started = now
        elif not running and was_running and getattr(self, "refresh_started", None):
            self.last_refresh_duration_s = round(
                (now - self.refresh_started).total_seconds(), 1
            )
        self.refresh_in_progress = running
        self.refresh_step = step if running else None
        for callback in list(getattr(self, "_refresh_listeners", [])):
            try:
                callback()
            except Exception as e:  # noqa: BLE001 - display only
                LOGGER.debug("Data Refresh listener failed: %s", e)

    def _note_refresh_step(self, data_name: str, attempt: int) -> None:
        """Show which request the running poll is on, and which try."""
        if not getattr(self, "refresh_in_progress", False):
            return
        step = data_name if attempt <= 1 else f"{data_name}, try {attempt} of {RETRY_LIMIT}"
        if step != getattr(self, "refresh_step", None):
            self._set_refresh_state(True, step)

    async def _run_update_cycle_inner(self):
        """Fetch data from the API.

        All network calls are made while holding the account-level _api_lock.
        This serialises concurrent fetches across coordinators sharing the same
        SAIC account, preventing session token invalidation when two VINs try
        to refresh simultaneously (the #147 startup race).

        The lock is acquired once for the entire update cycle (info + status +
        charging) rather than per-call, so the three sequential fetches for one
        VIN are never interleaved with fetches for another VIN on the same
        account.
        """
        data = {}
        parked = self._confirming_parked_lock()
        # Reset the per-cycle marker; note_command_unreachable() sets it if a
        # code 4 is seen during this cycle's fetches (#238 debounce).
        self._code4_this_cycle = False
        self._gave_up_car_asleep = False
        self._charging_outcome_recorded = False
        status_fetch_failed = False
        # At startup every wait comes out of STARTUP_API_TIMEOUT.
        loop = asyncio.get_running_loop()
        startup_deadline = (
            loop.time() + STARTUP_API_TIMEOUT - STARTUP_SAFETY_MARGIN
            if self.is_initial_setup
            else None
        )

        # _api_lock is injected by __init__ before async_setup is called.
        # Fall back to a no-op context if somehow not set (single-entry case
        # where __init__ predates this change — belt-and-braces only).
        lock = self._api_lock or asyncio.Lock()

        async with lock:
            if parked and (
                not self._parked_lock_eligible()
                or self._parked_lock_status[0] != self._parked_lock_expected_full
            ):
                return self.data
            data["info"] = (
                (self.data or {}).get("info") if parked else
                await self._fetch_with_retries(
                    (lambda: self.client.get_vehicle_info(vin=self.vin))
                    if is_india_backend(getattr(self, "client", None))
                    else self.client.get_vehicle_info,
                    self._is_generic_response_vehicle_info,
                    "vehicle info",
                ) or []
            )


            if not data["info"]:
                raise UpdateFailed("Cannot proceed without vehicle info.")

            vin = self.config_entry.data.get("vin")
            filtered_info = [v for v in data["info"] if v.vin == vin]
            if not filtered_info:
                raise UpdateFailed(f"No data found for VIN: {vin}")

            # Overwrite info with the filtered result and store it in an attribute
            data["info"] = filtered_info
            self.vin_info = filtered_info[0]

            # Fetch vehicle status with retries.
            # Pass self.vin explicitly — the client is shared across all VINs
            # on the same account, so without an explicit vin it would always
            # fetch status for whichever VIN the client was first constructed
            # with, causing all cars on the account to show the same data.
            vin = self.vin
            try:
                if parked:
                    status_fetch = self._fetch_parked_live(
                        "get_vehicle_status",
                        self._is_generic_response_vehicle_status,
                    )
                else:
                    status_fetch = self._fetch_with_retries(
                        lambda: self.client.get_vehicle_status(vin),
                        self._is_generic_response_vehicle_status,
                        "vehicle status",
                    )
                if self.is_initial_setup:
                    # Don't let a sleeping car use up the whole startup
                    # allowance (#425): carry on without its status.
                    status_timeout = _startup_wait(
                        STARTUP_STATUS_TIMEOUT, startup_deadline, loop.time()
                    )
                    try:
                        data["status"] = await asyncio.wait_for(
                            status_fetch, timeout=status_timeout
                        )
                    except asyncio.TimeoutError:
                        LOGGER.warning(
                            "VIN %s didn't answer within %ss at startup (likely "
                            "asleep) — finishing setup without its status; it "
                            "will be fetched at the next scheduled update",
                            self.vin,
                            round(status_timeout),
                        )
                        data["status"] = None
                        # Charging data comes from the same car: skip it too.
                        self._gave_up_car_asleep = True
                else:
                    data["status"] = await status_fetch
                # _fetch_with_retries returns None once its retries are
                # exhausted rather than raising, so the cycle still "succeeds"
                # -- Data Freshness must say failed, not cached (#262: two
                # such cycles in @HarryFlatter's log read as cached).
                status_fetch_failed = data["status"] is None
                if is_india_backend(getattr(self, "client", None)) and data["status"] is not None:
                    basic = data["status"].basicVehicleStatus
                    basic.battery_soc_available = self.vehicle_type == "BEV"
                    if self.vehicle_type != "BEV":
                        basic.extendedData1 = None
                        basic.fuelRangeElec = None
                if data["status"] is not None and not self._is_status_timestamp_valid(
                    data["status"]
                ):
                    # Timestamp failed the sanity check — discard the response.
                    # Downstream sensors already retain their last known valid
                    # values, so this degrades gracefully rather than showing
                    # stale/wrong data as if it were current.
                    if not is_india_backend(getattr(self, "client", None)):
                        data["status"] = None
            except Exception as e:
                if is_india_backend(getattr(self, "client", None)):
                    raise_india_login_error(e)
                # During first setup, a vehicle status failure must not prevent
                # the integration from loading.
                if self.is_initial_setup:
                    LOGGER.warning(
                        "Vehicle status unavailable during setup for VIN %s: %s — "
                        "will retry on next scheduled update",
                        self.vin,
                        e,
                    )
                    data["status"] = None
                    status_fetch_failed = True
                else:
                    raise

            parked_now_driving = False
            if parked:
                confirmed = _parked_status_epoch(data["status"], datetime.now(timezone.utc))
                if confirmed is None or confirmed < self._parked_lock_checked_epoch:
                    return self.data
                basic = getattr(data["status"], "basicVehicleStatus", None)
                lock_value = getattr(basic, "lockStatus", None)
                if type(lock_value) is not int or lock_value not in (0, 1):
                    return self.data
                parked_now_driving = getattr(basic, "powerMode", None) in (2, 3)

            # Read charging info, retrying independent network fetches only.
            # Same explicit-vin pattern as above.
            # Backend-gated: only fetched where the backend supports charging
            # data at all.
            if self.charging_data_applies and self._gave_up_car_asleep:
                # The car didn't answer the status request and is flagged
                # unreachable: charging data comes from the same car, so asking
                # would only add another request that can't succeed (overnight
                # it timed out after 20s every hour). Record it as a failed
                # cycle so Charging Data Freshness shows stale, as it would.
                data["charging"] = None
                self._record_charging_outcome(
                    datetime.now(timezone.utc), "Car not answering (asleep)"
                )
                self._charging_outcome_recorded = True
            elif self.charging_data_applies and not parked_now_driving:
                # Charging data is non-essential (status is the core payload) and
                # its endpoint can be slow or fail for long stretches (SAIC-side,
                # return code 4) independently of everything else. Cap the fetch
                # and never let it block or abort the rest of the cycle. On
                # failure proceed with charging=None: the charging sensors retain
                # their last displayed value via their own retention logic, and
                # the coordinator treats the resulting is_charging change as
                # activity so a grace-period poll re-checks soon rather than
                # jumping to the slow idle interval (reported by @HarryFlatter,
                # #262 — a failing charging fetch used to hold up / abort the
                # whole refresh, including manual refreshes).
                charging_timeout = (
                    _startup_wait(
                        STARTUP_CHARGING_TIMEOUT, startup_deadline, loop.time()
                    )
                    if self.is_initial_setup
                    else RUNTIME_CHARGING_TIMEOUT
                )
                charging_error = None
                try:
                    if is_india_backend(self.client):
                        # Status already polled: this consumes its cached frame
                        # without network I/O, even if startup time is used up.
                        data["charging"] = await self.client.get_charging_info(vin)
                        if data["charging"] is None:
                            charging_error = "No cached charging frame"
                        elif self._is_generic_response_charging(data["charging"]):
                            raise GenericResponseException("Generic charging info response.")
                    else:
                        if charging_timeout < STARTUP_CHARGING_MIN:
                            # The status took most of the startup allowance.
                            raise asyncio.TimeoutError
                        if parked:
                            charging_fetch = self._fetch_parked_live(
                                "get_vehicle_charging_management_data",
                                self._is_generic_response_charging,
                            )
                        else:
                            charging_fetch = self._fetch_with_retries(
                                lambda: self.client.get_charging_info(vin),
                                self._is_generic_response_charging,
                                "charging info",
                            )
                        data["charging"] = await asyncio.wait_for(
                            charging_fetch, timeout=charging_timeout,
                        )
                except asyncio.TimeoutError:
                    if charging_timeout < STARTUP_CHARGING_MIN:
                        LOGGER.info(
                            "Startup time used up by the status for VIN %s — "
                            "charging info will be fetched on the next update",
                            self.vin,
                        )
                        charging_error = "Skipped at startup (no time left)"
                    else:
                        LOGGER.warning(
                            "Charging info did not return within %ss for VIN %s — "
                            "proceeding without it; will retry on the next update",
                            round(charging_timeout),
                            self.vin,
                        )
                        charging_error = f"Timed out after {round(charging_timeout)}s"
                    data["charging"] = None
                except Exception as e:
                    if is_india_backend(getattr(self, "client", None)):
                        raise_india_login_error(e)
                    LOGGER.warning(
                        "Charging info unavailable for VIN %s: %s — proceeding "
                        "without it; will retry on the next update",
                        self.vin,
                        e,
                    )
                    data["charging"] = None
                    charging_error = str(e)

                # _fetch_with_retries returns None (rather than raising) once
                # its retries are exhausted, so a missing payload with no
                # recorded error is a failure too.
                now = datetime.now(timezone.utc)
                if data["charging"] is not None:
                    if is_india_backend(getattr(self, "client", None)):
                        stamp = getattr(data["charging"].rvsChargeStatus, "measurement_time", None)
                        previous = getattr(self, "_india_charge_measurement_time", None)
                        if stamp is not None and (previous is None or stamp > previous):
                            measured = datetime.fromtimestamp(stamp, timezone.utc)
                            self._record_charging_outcome(measured)
                            self.charging_freshness.last_attempt = now
                            self._india_charge_measurement_time = stamp
                            self._apply_counter_reset_guard(data["charging"], measured)
                        else:
                            self._record_charging_outcome(now, "No advancing India charge measurement time")
                            previous_rcs = getattr(self.last_charging_data, "rvsChargeStatus", None)
                            if previous_rcs is not None:
                                rcs = data["charging"].rvsChargeStatus
                                rcs.india_provenance = dict(getattr(rcs, "india_provenance", {}))
                                for field in ("mileageSinceLastCharge", "powerUsageSinceLastCharge", "lastChargeEndingPower"):
                                    setattr(rcs, field, getattr(previous_rcs, field, None))
                                    rcs.india_provenance[field] = {
                                        **compact_india_origin(india_field_provenance(previous_rcs, field)),
                                        "held": True,
                                    }
                    else:
                        self._record_charging_outcome(now)
                        self._apply_counter_reset_guard(data["charging"], now)
                else:
                    self._record_charging_outcome(
                        now, charging_error or "No response after retries"
                    )
                self._charging_outcome_recorded = True

            # Fetch the scheduled battery heating configuration (cheap GET).
            # Non-fatal: on failure, retain the last known value so the
            # schedule entities do not flap during SAIC API outages.
            # Backend-gated alongside the vehicle-level flag.
            if parked:
                if "battery_heating_schedule" in self.data:
                    data["battery_heating_schedule"] = self.data["battery_heating_schedule"]
            elif self.has_battery_heating and self.backend_supports(Feature.BATTERY_HEATING):
                try:
                    data["battery_heating_schedule"] = await self.client.get_battery_heating_schedule(vin)
                except Exception as e:
                    previous = (self.data or {}).get("battery_heating_schedule")
                    data["battery_heating_schedule"] = previous
                    LOGGER.debug(
                        "Battery heating schedule unavailable for VIN %s: %s — "
                        "retaining previous value",
                        self.vin,
                        e,
                    )

        if not is_india_backend(getattr(self, "client", None)):
            # Determine charging status
            self.is_charging = False
            self.is_dc_charging = False
            self.is_v2x_discharging = False
            self.is_v2l_adapter = False
            if data.get("charging") is not None:
                chrg_data = getattr(data["charging"], "chrgMgmtData", None)
                if chrg_data is not None:
                    bms_chrg_sts = getattr(chrg_data, "bmsChrgSts", None)
                    self.is_charging = bms_chrg_sts in CHARGING_STATUS_CODES
                    # Statuses with their own polling interval: 10 DC
                    # charging, 13 V2X discharging, 11 V2L adapter in (an
                    # MGS6, 8 Nov 2026; was polled as DC charging).
                    self.is_dc_charging = bms_chrg_sts == DC_CHARGING_STATUS
                    self.is_v2x_discharging = bms_chrg_sts == V2X_DISCHARGING_STATUS
                    self.is_v2l_adapter = bms_chrg_sts == V2L_ADAPTER_STATUS
            else:
                LOGGER.debug("Charging data not available.")

        # Update internal state variables
        self._update_state(data)

        # A confirmation keeps the existing normal polling cadence.
        if not parked:
            self._adjust_update_interval()
        if not is_india_backend(self.client):
            self._remember_parked_status(data.get("status"))

        # Log data
        LOGGER.debug("Vehicle Type: %s", self.vehicle_type)
        LOGGER.debug("Vehicle Info: %s", data.get("info"))
        LOGGER.debug("Vehicle Status: %s", data.get("status"))
        LOGGER.debug("Vehicle Charging Data: %s", data.get("charging"))
        LOGGER.debug(
            f"State updated: Is Powered On: {self.is_powered_on}, Is Charging: {self.is_charging}, "
            f"Last Powered On Time: {self.last_powered_on_time}, "
            f"Last Powered Off Time: {self.last_powered_off_time}, "
            f"Last Vehicle Activity: {self.last_vehicle_activity}, "
            f"Update Interval: {self.update_interval}"
        )

        # Set the last update time
        self.last_update_time = datetime.now(timezone.utc)
        # Clear the "unreachable" (code 4) flag when we have positive proof the
        # car is reachable again. Two things qualify:
        #   1. it reports powered-on, OR
        #   2. it returned a status response whose statusTime ADVANCED beyond
        #      the last one we saw — i.e. the telematics actually reported fresh
        #      data this cycle.
        # A *cached* status poll is still NOT sufficient: the SAIC backend
        # serves cached status (same, unchanged statusTime) even while the car
        # is asleep and rejecting live commands, so clearing on any status
        # success would wrongly show "awake" while commands keep failing. Using
        # statusTime advancement rather than mere success preserves that
        # guarantee while also releasing the flag once the car genuinely wakes
        # and answers a poll (previously it stayed stuck on 'unreachable' until
        # the car was driven — the flip-side of now SETTING the flag on
        # status-poll code 4). A successful command also clears it (see
        # record_command_ok). See #238.
        fresh_status = False
        new_status = data.get("status")
        if new_status is not None:
            new_status_time = getattr(new_status, "statusTime", None)
            if is_india_backend(getattr(self, "client", None)):
                new_status_time = getattr(new_status.basicVehicleStatus, "measurement_time", None)
            if new_status_time is not None and (
                self._last_status_time is None
                or new_status_time > self._last_status_time
            ):
                fresh_status = True
                self._last_status_time = new_status_time
        self._update_reachability_after_poll(fresh_status)
        # Record how current this cycle's data was, for the Data Freshness
        # sensor. A poll that returns unchanged/cached status is "cached", not
        # "live" — the same distinction the reachability debounce relies on.
        if status_fetch_failed:
            self._last_poll_result = DATA_FRESHNESS_FAILED
        else:
            self._last_poll_result = (
                DATA_FRESHNESS_LIVE if fresh_status else DATA_FRESHNESS_CACHED
            )

        if self.is_initial_setup:
            self._show_saved_vehicle_data(data)

        # Include capabilities in the returned data
        data["capabilities"] = {
            "has_sunroof": self.has_sunroof,
            "has_heated_seats": self.has_heated_seats,
            "has_rear_heated_seats": self.has_rear_heated_seats,
            "has_battery_heating": self.has_battery_heating,
            "has_steering_wheel_heat": self.has_steering_wheel_heat,
            "has_window_control": self.has_window_control,
            "has_power_tailgate": getattr(self, "has_power_tailgate", False),
            "has_v2l": getattr(self, "has_v2l", False),
        }

        # Push telemetry to ABRP, but only on a genuinely fresh status response
        # (advanced statusTime) so we never feed ABRP a cached/stale SoC. Reuses
        # the freshness signal computed above for the reachability flag.
        if not parked:
            await self._maybe_send_abrp(data, fresh_status)

        return data

    async def _maybe_send_abrp(self, data, fresh_status):
        """Send this cycle's telemetry to ABRP if configured and fresh.

        No-ops silently unless a user token is set for this vehicle. Never
        raises — an ABRP failure must not affect the coordinator update.
        """
        india = is_india_backend(getattr(self, "client", None))
        if not india and not fresh_status:
            return

        options = self.config_entry.options
        user_token = (options.get(CONF_ABRP_USER_TOKEN) or "").strip()
        if not user_token:
            return  # ABRP not enabled for this vehicle

        api_key = (options.get(CONF_ABRP_API_KEY) or "").strip()
        if not api_key:
            LOGGER.debug(
                "ABRP: user token set for VIN %s but no API key — "
                "both credentials are required; skipping",
                self.vin,
            )
            return

        status = data.get("status")
        if status is None and not india:
            return

        try:
            from .abrp import AbrpApi

            session = async_get_clientsession(self.hass)
            api = AbrpApi(session, api_key, user_token)
            if india:
                if not hasattr(self, "_india_abrp_watermarks"):
                    self._india_abrp_watermarks = {}
                sent, message = await api.async_send_india(
                    status, data.get("charging"), self._india_abrp_watermarks
                )
            else:
                sent, message = await api.async_send(status, data.get("charging"))
            if sent:
                LOGGER.debug("ABRP telemetry sent for VIN %s", self.vin)
            else:
                LOGGER.debug(
                    "ABRP telemetry not sent for VIN %s: %s", self.vin, message
                )
        except Exception as err:  # noqa: BLE001 - never break the update loop
            LOGGER.warning("ABRP telemetry failed for VIN %s: %s", self.vin, err)

    # Update Vehicle State
    # ── Trip statistics (#301) ───────────────────────────────────────────────

    def _india_snapshot_measurement(self, basic, charging, field):
        """Keep each snapshot value paired with its origin across source regressions."""
        value, origin = india_measurement(basic, charging, field, provenance=True)
        origin = compact_india_origin(origin)
        if not hasattr(self, "_india_snapshot_readings"):
            self._india_snapshot_readings = {}
        readings = self._india_snapshot_readings
        key = {"soc": "soc_pct", "odometer": "odometer_km", "range": "range_km"}[field]
        if field not in readings and self.trip_stats is not None:
            for name in ("open_snapshot", "open_trip_unplugged", "last_parked_snapshot",
                         "open_charge", "charge_paused_snapshot", "pre_charge_snapshot", "idle_charge_reading"):
                snapshot = getattr(self.trip_stats, name, None)
                prior = getattr(snapshot, key, None)
                metadata = (getattr(snapshot, "india_provenance", None) or {}).get(key)
                if prior is not None and metadata is not None:
                    retained = readings.get(field, (None, None))[1]
                    if india_not_older(metadata, retained):
                        readings[field] = (prior, metadata)
        retained = readings.get(field, (None, None))
        if value is not None and india_not_older(origin, retained[1]):
            if field != "odometer" or retained[0] is None or value >= retained[0]:
                readings[field] = (value, origin)
        return readings.get(field, (None, {}))

    def _trip_snapshot(self, basic_status, charging_data):
        """Build a TripSnapshot from the current poll's data.

        Mirrors the odometer/SOC extraction used by the mileage and SOC
        sensors (decimal correction, uint16 saturation, -128 sentinels), so a
        trip boundary reads the same numbers the user sees. Returns None if we
        can't establish a valid odometer reading.
        """
        odometer = self._extract_odometer_km(basic_status, charging_data)
        india = india_measurements(basic_status, charging_data)
        if india:
            odometer, odometer_origin = self._india_snapshot_measurement(basic_status, charging_data, "odometer")
        if odometer is None:
            return None
        km, kwh = self._extract_since_charge(charging_data)
        stamp = None
        soc = self._extract_soc_pct(basic_status, charging_data)
        provenance = None
        if india_measurements(basic_status, charging_data):
            stamp = getattr(basic_status, "measurement_time", None)
            if stamp is None:
                self._log_india_clock_skip("trip")
                return None  # a trip boundary still needs a valid status clock
            rcs = getattr(charging_data, "rvsChargeStatus", None)
            soc, soc_origin = self._india_snapshot_measurement(basic_status, charging_data, "soc")
            provenance = {
                "odometer_km": odometer_origin,
                "soc_pct": soc_origin,
                "fuel_pct": india_field_provenance(basic_status, "fuelLevelPrc", "ordinary"),
                "since_charge_km": {**india_field_provenance(rcs, "mileageSinceLastCharge"), "factor": DATA_DECIMAL_CORRECTION},
                "since_charge_kwh": {**india_field_provenance(rcs, "powerUsageSinceLastCharge"),
                                     "factor": DATA_DECIMAL_CORRECTION, "energy_correction": self.charging_capacity_correction},
                "capacity_kwh": self._india_capacity_provenance(charging_data),
                "tank_litres": {"source": "configuration", "resolution": self.fuel_tank_resolution[1], "value": self.effective_fuel_tank_litres},
            }
        snapshot = TripSnapshot(
            ts=(datetime.fromtimestamp(stamp, timezone.utc) if stamp is not None else datetime.now(timezone.utc)).isoformat(),
            odometer_km=odometer,
            soc_pct=soc,
            fuel_pct=self._extract_fuel_pct(basic_status),
            since_charge_km=km,
            since_charge_kwh=kwh,
        )
        if provenance is not None:
            snapshot.india_provenance = compact_india_provenance(provenance, kind="snapshot")
        return snapshot

    @staticmethod
    def _extract_since_charge_raw(charging_data):
        """(distance_km, energy_kWh) since last charge from rvsChargeStatus, or
        (None, None), WITHOUT the per-model energy correction. Internal."""
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        if rcs is None:
            return None, None
        km_raw = getattr(rcs, "mileageSinceLastCharge", None)
        kwh_raw = getattr(rcs, "powerUsageSinceLastCharge", None)
        km = km_raw * DATA_DECIMAL_CORRECTION if km_raw is not None and km_raw >= 0 else None
        kwh = kwh_raw * DATA_DECIMAL_CORRECTION if kwh_raw is not None and kwh_raw >= 0 else None
        return km, kwh

    def _extract_since_charge(self, charging_data):
        """(distance_km, energy_kWh) since last charge from rvsChargeStatus, or
        (None, None). The car's own cumulative counters — preferred source for
        trip distance/energy (see trip_stats.compute_completed_trip).

        Some PHEVs (e.g. HS PHEV / AS33P) report energy fields inflated by ~3×
        (the same quirk corrected for totalBatteryCapacity/lastChargeEndingPower),
        so apply the profile's charging_capacity_correction to the ENERGY only —
        distance is never inflated — giving real kWh for trip energy/efficiency."""
        km, kwh = self._extract_since_charge_raw(charging_data)
        kwh = apply_energy_correction(
            "powerUsageSinceLastCharge", kwh, self.charging_capacity_correction
        )
        return km, kwh

    @staticmethod
    def _extract_odometer_km(basic_status, charging_data):
        """Odometer in km, or None. Rejects 0/-128 and the uint16 saturation.

        Delegates to logic.odometer_km so the source preference and the
        fallback order are unit-testable without Home Assistant — see #262,
        where the charging-data fallback read a field that doesn't exist and
        nothing caught it because nothing could test it directly.
        """
        return odometer_km(
            basic_status,
            charging_data,
            factor=DATA_DECIMAL_CORRECTION,
            saturation=MILEAGE_UINT16_SATURATION,
        )

    @staticmethod
    def _extract_soc_pct(basic_status, charging_data):
        """SOC % — charging bmsPackSOCDsp (×0.1), else basic extendedData1 (int %).

        Mirrors the SOC sensor's own fallback so a momentary charging-endpoint
        dropout doesn't leave a trip snapshot with no SOC — which would drop the
        whole trip's efficiency (energy needs a start AND end SOC).
        """
        if india_measurements(basic_status, charging_data):
            return india_measurement(basic_status, charging_data, "soc")[0]
        chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        raw = getattr(chrg, "bmsPackSOCDsp", None) if chrg is not None else None
        if raw is not None and raw != -128:
            # Rounded: the car reports tenths, and 493 * 0.1 is
            # 49.300000000000004, which ended up in charge records as is.
            return round(raw * DATA_DECIMAL_CORRECTION_SOC, 1)
        raw = getattr(basic_status, "extendedData1", None) if basic_status else None
        if raw is not None and raw not in (-128, -1):
            return float(raw)
        return None

    @staticmethod
    def _extract_fuel_pct(basic_status):
        """Fuel level % from basicVehicleStatus (0 is a valid reading), or None."""
        raw = getattr(basic_status, "fuelLevelPrc", None) if basic_status else None
        if raw is not None and 0 <= raw <= 100:
            return float(raw)
        return None

    @staticmethod
    def _cable_state(charging_data):
        """``(cable_in, charging)`` from one charging frame.

        ``cable_in`` needs both of the car's signals to agree -- the charging
        gun reported connected and a charging status other than Unplugged (0)
        -- or the car to be charging outright. A trip is not opened, and an
        open one is closed, on the strength of it, so one stuck field must
        not be enough. Both are False when there is no charging data.
        """
        chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        status = getattr(chrg, "bmsChrgSts", None) if chrg is not None else None
        if status is None:
            return False, False
        charging = status in CHARGE_SESSION_STATUS_CODES
        gun = bool(getattr(rcs, "chargingGunState", False)) if rcs is not None else False
        return charging or (gun and status != 0), charging

    def _update_trip_state(self, power_mode, basic_status, charging_data):
        """Open/close a trip based on the current power mode (#301).

        Keyed off power_mode + whether a trip is already open — NOT the
        is_powered_on transition, which the 323 start-message hint pre-sets
        before the poll runs (so a transition-based hook would never fire an
        open). This is also robust to HA restarts mid-drive and installing the
        feature mid-drive. State is mutated synchronously; only the persist is
        scheduled.
        """
        if self.trip_stats is None:
            return
        india = india_measurements(basic_status, charging_data)
        charge_advanced = not india or getattr(self, "_india_trip_charge_advanced", False)
        state_charging = charging_data if charge_advanced else None
        # Track the since-charge counters every poll so a charge reset is caught
        # promptly and the next trip's distance/energy baseline is correct.
        km, kwh = self._extract_since_charge(state_charging)
        rcs = getattr(state_charging, "rvsChargeStatus", None)
        origins = ({"india_provenance": {
            "since_charge_km": {**india_field_provenance(rcs, "mileageSinceLastCharge"), "factor": DATA_DECIMAL_CORRECTION},
            "since_charge_kwh": {**india_field_provenance(rcs, "powerUsageSinceLastCharge"),
                                     "factor": DATA_DECIMAL_CORRECTION, "energy_correction": self.charging_capacity_correction},
        }} if india_measurements(basic_status, charging_data) else {})
        if self.trip_stats.note_since_charge(km, kwh, **origins):
            self._schedule_trip_save()

        # Raw measurements remain available to independent consumers and the
        # current-poll capacity resolver. State snapshots may only acquire new
        # charge values from an admitted frame; scalar retention keeps earlier
        # accepted values with their origins when this frame is rejected.
        snap = self._trip_snapshot(basic_status, state_charging)
        trip_kwargs = dict(
            capacity_kwh=self.resolve_battery_capacity_for(charging_data)[0],
            tank_litres=self.effective_fuel_tank_litres,
            is_electric=self.vehicle_type in ("BEV", "PHEV"),
            is_combustion=self.vehicle_type in ("ICE", "HEV", "PHEV"),
        )
        if india and not charge_advanced and snap is not None:
            snap.india_provenance["capacity_kwh"] = self._india_capacity_provenance(charging_data)

        # Safety net: force-close a trip that's been open implausibly long (a
        # missed power-off), so it stops blocking new trips.
        now_iso = datetime.now(timezone.utc).isoformat()
        if self.trip_stats.force_close_if_stale(now_iso, snap, **trip_kwargs) is not None:
            LOGGER.debug("Stale trip force-closed for VIN %s", self.vin)
            self._schedule_trip_save()

        driving = power_mode in (2, 3)
        open_snap = self.trip_stats.open_snapshot
        cable_in, charging_now = self._cable_state(
            (state_charging if charge_advanced else getattr(self, "last_charging_data", None))
            if india else charging_data
        )
        if driving:
            if open_snap is None:
                # Not while the cable is in: a car that is "on" at a charger
                # is not on a trip.
                if snap is not None and not cable_in and self.trip_stats.open(snap):
                    LOGGER.debug(
                        "Trip opened for VIN %s at %s km", self.vin, snap.odometer_km
                    )
                    self._schedule_trip_save()
            elif snap is not None and cable_in and charge_advanced:
                # The driving is over: the car is still on, but plugged in
                # (#407). Close now, before the charge moves the battery
                # level any further from where the drive left it.
                trip = self.trip_stats.close(
                    snap, **trip_kwargs, charging=charging_now, at_plug_in=True
                )
                LOGGER.debug("Trip closed for VIN %s (at plug-in): %s", self.vin, trip)
                self._schedule_trip_save()
            elif snap is not None and not cable_in:
                self.trip_stats.note_trip_reading(snap)
            return
        # Parked (or unknown) — a reading is needed to close or reconstruct.
        if snap is None:
            return
        # Track the SOC-based "since reset" baseline only while parked (#301:
        # this sensor is deliberately independent of the since-charge counter
        # fields, which are unreliable on some cars and absent on others).
        #
        # Pass the car's own charging state where we have it, as True/False,
        # or None where charging data is unavailable — note_soc_reset_baseline
        # prefers it but must never depend on it, since this sensor exists to
        # keep working on cars whose charging endpoint is unreliable.
        chrg_mgmt = getattr(state_charging, "chrgMgmtData", None) if state_charging else None
        bms_chrg_sts = getattr(chrg_mgmt, "bmsChrgSts", None) if chrg_mgmt else None
        is_charging = (
            bms_chrg_sts in CHARGING_STATUS_CODES if bms_chrg_sts is not None else None
        )
        soc_admitted = (not india or charge_advanced
                        or (getattr(snap, "india_provenance", {}) or {}).get("soc_pct", {}).get("source") == "ordinary")
        if soc_admitted and self.trip_stats.note_soc_reset_baseline(
            snap.soc_pct, snap.odometer_km, snap.ts, is_charging,
            **({"india_provenance": snap.india_provenance} if getattr(snap, "india_provenance", None) is not None else {}),
        ):
            self._schedule_trip_save()
        if open_snap is not None:
            trip = self.trip_stats.close(snap, **trip_kwargs, charging=charging_now)
            LOGGER.debug("Trip closed for VIN %s: %s", self.vin, trip)
            self._schedule_trip_save()
        else:
            # No trip open + parked: reconstruct a drive that was never seen live
            # (e.g. the car wasn't polled while powered). Advances the parked
            # baseline either way; persist when a trip lands or we just seeded it.
            was_seeded = self.trip_stats.last_parked_snapshot is None
            trip = self.trip_stats.detect_missed_trip(snap, **trip_kwargs)
            if trip is not None:
                LOGGER.debug(
                    "Trip closed for VIN %s (reconstructed, not seen live): %s",
                    self.vin,
                    trip,
                )
                self._schedule_trip_save()
            elif was_seeded:
                self._schedule_trip_save()

    def resolve_battery_capacity_for(self, charging_data):
        """(capacity_kwh, source) for one charging frame, or (None, None).

        Takes the frame explicitly so a poll being processed can resolve
        against itself. ``_update_state`` runs before Home Assistant
        publishes the new data, so ``self.data`` there is still the previous
        poll — and the derived tier is recomputed every poll and withheld
        below the SOC floor, so a trip or charge closing in that update would
        otherwise be valued against a pack size the car is no longer
        reporting (or miss one it has just started reporting).
        """
        return resolve_battery_capacity(
            self.battery_capacity_override,
            getattr(self, "_profile_battery_capacity_kwh", None),
            self._api_battery_capacity_raw(charging_data),
            factor=DATA_DECIMAL_CORRECTION,
            derived_kwh=self._derived_battery_capacity_kwh(charging_data),
        )

    def _india_capacity_provenance(self, charging_data):
        """Configuration is not a charge measurement; derived capacity names both inputs."""
        capacity, source = self.resolve_battery_capacity_for(charging_data)
        if source in ("user_override", "profile"):
            return {"source": "configuration", "resolution": source, "value": capacity}
        rcs = getattr(charging_data, "rvsChargeStatus", None)
        if source == "derived":
            cm = getattr(charging_data, "chrgMgmtData", None)
            return {"source": "derived", "resolution": source, "value": capacity,
                    "measurement_time": getattr(rcs, "measurement_time", None),
                    "operation": "pack_energy / (soc / 100)",
                    "inputs": {"pack_energy_kwh": india_field_provenance(rcs, "packEnergyKwh"),
                               "soc_pct": india_field_provenance(cm, "bmsPackSOCDsp")}}
        return {**india_field_provenance(rcs, "totalBatteryCapacity"), "resolution": source, "value": capacity} if source else {"source": "unavailable"}

    @property
    def battery_capacity_resolution(self):
        """(capacity_kwh, source) using override > profile > API > derived, or
        (None, None), against the last published poll.

        Every capacity consumer reads this or
        :meth:`resolve_battery_capacity_for`, so the Total Battery Capacity
        sensor and the energy maths derived from it can no longer disagree
        about what the pack holds — which they did: the sensor honoured the
        API tier while the derived figures did not, leaving unprofiled cars
        with a populated capacity next to three blank sensors (#262, #302).
        """
        return self.resolve_battery_capacity_for((self.data or {}).get("charging"))

    @property
    def fuel_tank_resolution(self):
        """(litres, source) using override > our per-model figure, or (None, None).

        No API tier: SAIC reports no tank size, so unlike battery capacity
        there is nothing to fall back to beyond our own table (#354).
        """
        return resolve_fuel_tank_litres(
            self.fuel_tank_override, self.known_fuel_tank_litres
        )

    @property
    def effective_fuel_tank_litres(self):
        """Petrol tank size in litres from either tier, or None."""
        return self.fuel_tank_resolution[0]

    @property
    def effective_battery_capacity_kwh(self):
        """Usable capacity in kWh from any tier, or None if nothing is usable."""
        return self.battery_capacity_resolution[0]

    def _api_battery_capacity_raw(self, charging_data):
        """The car's own totalBatteryCapacity, raw and uncorrected, or None."""
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        raw = getattr(rcs, "totalBatteryCapacity", None) if rcs is not None else None
        return raw if raw is not None and raw > 0 else None

    def _derived_battery_capacity_kwh(self, charging_data):
        """A capacity the backend derived from the car's own pack energy and
        SOC, in kWh, or None.

        Only offered by a backend that knows its pack-energy field is real kWh
        (India — the charge frame has no totalBatteryCapacity at all). The
        global backend does not set it, so global cars keep the exact
        override > profile > API behaviour they had (#302, #332).
        """
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        value = (
            getattr(rcs, "derivedBatteryCapacityKwh", None) if rcs is not None else None
        )
        return value if value is not None and value > 0 else None

    def _target_soc_pct(self, charging_data):
        """The SOC this charge is heading for, as a percentage.

        Falls back to 100 when the car has no target: PHEVs don't support
        target SOC at all, and a charge with no ceiling runs to full (#262).
        """
        chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        code = getattr(chrg, "bmsOnBdChrgTrgtSOCDspCmd", None) if chrg else None
        mapped = TARGET_SOC_PERCENT_BY_CODE.get(code)
        return mapped if mapped is not None else 100.0

    def range_after_charge_plugged_in(self):
        """Whether Estimated Range After Charging should follow the car now.

        True while the cable is in (see _cable_state), and when there is no
        charging frame to tell, so a drop-out doesn't freeze it mid-charge.
        """
        frame = (self.data or {}).get("charging")
        if frame is None:
            return None
        return self._cable_state(frame)[0]

    def note_range_after_charge(self, value_km, source, *, india_origin=None):
        """Keep the figure shown while plugged in, for between charges.

        Between charges the car keeps recalculating it from the range per 1%
        of battery and the target SOC, so it moved with every drive and every
        target change (an MGS6: 508 km on the drive, 377 km the next day, all
        from the target going 100% -> 80% and a long cold drive; an IM6
        wobbling 520-591 km through a day's driving). It now holds what it
        was when last plugged in, with what it was made of.
        """
        trip_stats = getattr(self, "trip_stats", None)
        if trip_stats is None or value_km is None:
            return
        data = self.data or {}
        status = data.get("status")
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        frame = data.get("charging")
        snapshot = {
            "value_km": round(float(value_km), 1),
            "source": source,
            "electric_range_km": electric_range_km(
                basic, frame, factor=DATA_DECIMAL_CORRECTION
            ),
            "soc_pct": self._extract_soc_pct(basic, frame),
            "target_soc_pct": self._target_soc_pct(frame),
        }
        if is_india_backend(getattr(self, "client", None)) and india_origin is not None:
            snapshot["india_provenance"] = compact_india_origin(india_origin)
            snapshot["measurement_time"] = india_origin.get("measurement_time")
        held = trip_stats.range_after_charge or {}
        if {k: held.get(k) for k in snapshot} == snapshot:
            return
        snapshot["as_of"] = datetime.now(timezone.utc).isoformat()
        trip_stats.range_after_charge = snapshot
        self._schedule_trip_save()

    def projected_range_after_charging_km(self):
        """Our own estimate of the range at the end of this charge, or None.

        Only used when the car declines to report one. Pure ratio work on the
        range and SOC the car does give us — no battery capacity involved, so
        a user's capacity override can't skew it.
        """
        data = self.data or {}
        status = data.get("status")
        basic_status = getattr(status, "basicVehicleStatus", None) if status else None
        charging_data = data.get("charging")
        return project_range_at_target(
            electric_range_km(
                basic_status, charging_data, factor=DATA_DECIMAL_CORRECTION
            ),
            self._extract_soc_pct(basic_status, charging_data),
            self._target_soc_pct(charging_data),
        )

    def _extract_pack_energy_kwh(self, charging_data):
        """Energy currently held in the pack (kWh), per the car's own figures.

        A backend that reports pack energy outright, in real kWh, wins:
        ``packEnergyKwh`` is taken as-is, with no decimal or per-model energy
        correction, because it never went through the global raw scales those
        corrections exist to undo. India reports it; without it Last
        Charge Energy stayed blank on every India car, since the reconstruction
        below has nothing to work with there.

        Otherwise it is reconstructed. ``lastChargeEndingPower`` is what the
        pack held when the last charge finished; ``powerUsageSinceLastCharge``
        is what has been taken out since. The difference is therefore the
        energy in the pack right now, and it holds at both charge boundaries —
        at the end of a charge the since-charge counter is ~0, so it collapses
        to lastChargeEndingPower.

        Both fields are inflated ~3× on some models, so both get the profile's
        charging_capacity_correction (#262). Returns None if either is missing.
        """
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        if rcs is None:
            return None
        direct = getattr(rcs, "packEnergyKwh", None)
        if direct is not None and direct >= 0:
            return float(direct)
        raw = getattr(rcs, "lastChargeEndingPower", None)
        if raw is None or raw < 0:
            return None
        ending = apply_energy_correction(
            "lastChargeEndingPower",
            raw * DATA_DECIMAL_CORRECTION,
            self.charging_capacity_correction,
        )
        _, used = self._extract_since_charge(charging_data)
        return ending - (used or 0.0)

    def _log_india_clock_skip(self, kind):
        """Log once per coordinator that India snapshots lack a usable car clock."""
        if not getattr(self, "_india_clock_skip_logged", False):
            self._india_clock_skip_logged = True
            LOGGER.info(
                "VIN %s: skipping India %s snapshot, the car's status time is "
                "missing or outside the allowed window (check the car's clock)",
                self.vin, kind,
            )

    def _charge_snapshot(self, basic_status, charging_data):
        """Build a ChargeSnapshot for the charge-session tracker, or None."""
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None

        def _epoch(name):
            value = getattr(rcs, name, None) if rcs is not None else None
            return float(value) if isinstance(value, (int, float)) and value > 0 else None

        stamp = getattr(rcs, "measurement_time", None)
        india = india_measurements(basic_status, charging_data)
        if india and stamp is None:
            self._log_india_clock_skip("charge")
            return None

        provenance = None
        values = {}
        if india:
            provenance = {}
            for key, field in (("soc_pct", "soc"), ("odometer_km", "odometer"), ("range_km", "range")):
                values[key], provenance[key] = self._india_snapshot_measurement(basic_status, charging_data, field)
            provenance.update({
                "pack_energy_kwh": india_field_provenance(rcs, "packEnergyKwh"),
                "record_start": india_field_provenance(rcs, "startTime"),
                "record_end": india_field_provenance(rcs, "endTime"),
                "chargingDuration": india_field_provenance(rcs, "chargingDuration"),
                "power_kw": {"source": "derived", "operation": "max(0, (1000 - raw_current * current_factor) * raw_voltage * voltage_factor / 1000)",
                             "current_factor": CHARGING_CURRENT_FACTOR, "voltage_factor": CHARGING_VOLTAGE_FACTOR,
                             "inputs": {field: india_field_provenance(getattr(charging_data, "chrgMgmtData", None), field)
                                        for field in ("bmsPackVol", "bmsPackCrnt")}},
                "capacity_kwh": self._india_capacity_provenance(charging_data),
            })

        snapshot = ChargeSnapshot(
            record_start=_epoch("startTime"),
            record_end=_epoch("endTime"),
            ts=(datetime.fromtimestamp(stamp, timezone.utc) if india else datetime.now(timezone.utc)).isoformat(),
            soc_pct=values["soc_pct"] if india else self._extract_soc_pct(basic_status, charging_data),
            pack_energy_kwh=self._extract_pack_energy_kwh(charging_data),
            odometer_km=values["odometer_km"] if india else self._extract_odometer_km(basic_status, charging_data),
            range_km=values["range_km"] if india else electric_range_km(
                basic_status, charging_data, factor=DATA_DECIMAL_CORRECTION
            ),
        )
        if provenance is not None:
            snapshot.india_provenance = compact_india_provenance(provenance, kind="snapshot")
        return snapshot

    @staticmethod
    def _pack_power_kw(chrg_mgmt_data):
        """Power going into the pack right now, in kW, or None.

        The same sum as the Charging Power sensor: pack voltage times pack
        current. Never negative (the current hovers either side of zero when
        nothing is flowing); None when either reading is missing or the
        car's "no value" marker.
        """
        raw_current = getattr(chrg_mgmt_data, "bmsPackCrnt", None)
        raw_voltage = getattr(chrg_mgmt_data, "bmsPackVol", None)
        for raw in (raw_current, raw_voltage):
            if not isinstance(raw, (int, float)) or isinstance(raw, bool) or raw == -128:
                return None
        amps = 1000 - raw_current * CHARGING_CURRENT_FACTOR
        volts = raw_voltage * CHARGING_VOLTAGE_FACTOR
        return max(0.0, round(amps * volts / 1000.0, 3))

    def _charger_input_power_kw(self, chrg_mgmt_data):
        """What the on-board charger is drawing from the wall, in kW, or None.

        The same sum as the Charger Input Power sensor (#408): the charger's
        AC input voltage times current, on the cars whose scales are known
        (MG4, MGS6). None on other cars, or when a reading is missing; 0 on a
        DC charge, where the on-board charger isn't used.
        """
        volts_factor = getattr(self, "obc_input_voltage_factor", None)
        amps_factor = getattr(self, "obc_input_current_factor", None)
        if not volts_factor or not amps_factor or chrg_mgmt_data is None:
            return None
        raw_volts = getattr(chrg_mgmt_data, "onBdChrgrAltrCrntInptVol", None)
        raw_amps = getattr(chrg_mgmt_data, "onBdChrgrAltrCrntInptCrnt", None)
        for raw in (raw_volts, raw_amps):
            if not isinstance(raw, (int, float)) or isinstance(raw, bool) or raw == -128 or raw < 0:
                return None
        return round(raw_volts * volts_factor * raw_amps * amps_factor / 1000.0, 3)

    def _update_charge_state(self, basic_status, charging_data):
        """Open/close a charging session so Last Charge Energy can report how
        much went IN — the API has no such field (#262, @HarryFlatter).

        Only ever evaluated when the charging endpoint actually answered. A
        failed charging fetch drops charging_data to None and would look
        identical to the charge ending, and on some cars that endpoint goes
        quiet the instant a session completes — so a dropout must not be
        allowed to close (or open) a session.
        """
        if self.trip_stats is None:
            return
        chrg_mgmt_data = (
            getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        )
        if chrg_mgmt_data is None:
            if charging_data is None:
                self._note_charge_stopped_per_status(basic_status)
            return
        status = getattr(chrg_mgmt_data, "bmsChrgSts", None)
        if status is None:
            return
        # Plugged in but not yet charging is the state we want to remember as
        # a charge baseline -- see note_charge_state. chargingGunState lives on
        # rvsChargeStatus, not chrgMgmtData.
        rcs = getattr(charging_data, "rvsChargeStatus", None)
        gun_connected = bool(getattr(rcs, "chargingGunState", False)) if rcs else False
        snapshot = self._charge_snapshot(basic_status, charging_data)
        if getattr(charging_data, "india", False) is True and snapshot is None:
            return
        charge, changed = self.trip_stats.note_charge_state(
            status in CHARGE_SESSION_STATUS_CODES,
            snapshot,
            capacity_kwh=self.resolve_battery_capacity_for(charging_data)[0],
            now_iso=(snapshot.ts if getattr(charging_data, "india", False) is True else datetime.now(timezone.utc).isoformat()),
            is_plugged_in=gun_connected,
            charge_paused=gun_connected and status in CHARGE_PAUSED_STATUS_CODES,
            # The car's Charging Duration counter (seconds), for the running
            # total of a charge in progress.
            stretch_s=getattr(rcs, "chargingDuration", None) if rcs else None,
            power_kw=self._pack_power_kw(chrg_mgmt_data),
            # For Last Charge Energy (Measured): the wall side, where known.
            input_power_kw=self._charger_input_power_kw(chrg_mgmt_data),
        )
        if charge is not None:
            if charge.get("reconstructed"):
                LOGGER.info(
                    "Charge recorded for VIN %s (reconstructed, not seen live): "
                    "%s%% to %s%%, %s kWh",
                    self.vin,
                    charge.get("soc_start_pct"),
                    charge.get("soc_end_pct"),
                    charge.get("energy_added_kWh"),
                )
            LOGGER.debug("Charge session completed for VIN %s: %s", self.vin, charge)
            self.trip_stats.fire_charge_event(charge)
        if changed:
            self._schedule_trip_save()

    def _note_charge_stopped_per_status(self, basic_status) -> None:
        """No charging data, but a charge is open and the car's status says it
        has stopped: remember this reading as where the charge may have ended
        (see trip_stats.charge_end_from_stopped)."""
        if basic_status is None or getattr(self.trip_stats, "open_charge", None) is None:
            return
        if not basic_status_says_not_charging(
            basic_status, flag_trusted=getattr(self, "_charging_flag_seen", False)
        ):
            return
        snapshot = self._charge_snapshot(basic_status, None)
        if self.trip_stats.note_charge_stopped(snapshot):
            LOGGER.info(
                "No charging data for VIN %s, but its status says the charge has "
                "stopped (%s%%); noted as where the charge ended",
                self.vin,
                snapshot.soc_pct,
            )
            self._schedule_trip_save()

    def _restore_saved_vehicle_data(self) -> None:
        """Load the car's last saved status and charging data (saved_data.py)."""
        self._saved_status = self._saved_charging = None
        self._saved_vehicle_data_at = None
        # India replies are namespaces with per-field origins, not global reply
        # dataclasses. This codec cannot restore their provenance safely.
        if is_india_backend(getattr(self, "client", None)):
            return
        saved = getattr(self.trip_stats, "saved_vehicle_data", None)
        if not isinstance(saved, dict):
            return
        self._saved_status = decode_vehicle_data(saved.get("status"))
        self._saved_charging = decode_vehicle_data(saved.get("charging"))
        self._saved_vehicle_data_at = saved.get("saved_at")
        self.saved_charging_settings = None
        if self._saved_charging is not None and not saved_charging_is_current(saved):
            # The charging copy is older than the status (#546): the charging
            # request failed for a while before the last save, so on an HS its
            # SOC and Charging Status can be days old. Not shown, and not taken
            # as the last charging reading (State of Charge, trips, Quiet
            # Charging's "still charging?" check). The charging controls keep
            # its settings (target, current limit, schedule), which don't
            # change by themselves (#419).
            LOGGER.debug(
                "VIN %s: saved charging data (%s) is older than the saved "
                "status (%s); kept for the charging controls only",
                self.vin,
                saved.get("charging_saved_at") or "no time saved",
                self._saved_vehicle_data_at,
            )
            self.saved_charging_settings = self._saved_charging
            self._saved_charging = None
        # The car's controls fall back to these after a failed poll (#419,
        # beta10); now that holds across a restart too.
        if getattr(self, "last_status_data", None) is None:
            self.last_status_data = self._saved_status
        if getattr(self, "last_charging_data", None) is None:
            self.last_charging_data = self._saved_charging

    def _save_vehicle_data(self, status_data, charging_data) -> None:
        """Keep the car's latest replies in storage, when they've changed."""
        trip_stats = getattr(self, "trip_stats", None)
        if trip_stats is None:
            return
        status = encode_vehicle_data(status_data)
        if status is None:
            return
        previous = getattr(trip_stats, "saved_vehicle_data", None) or {}
        now = datetime.now(timezone.utc).isoformat()
        fresh_charging = encode_vehicle_data(charging_data)
        if fresh_charging is not None:
            charging, charging_at = fresh_charging, now
        else:
            # No charging reply this poll: keep the last one, with the time it
            # came, so a restart can tell it's older than the status (#546).
            charging = previous.get("charging")
            charging_at = previous.get("charging_saved_at")
        if status == previous.get("status") and charging == previous.get("charging"):
            return
        trip_stats.saved_vehicle_data = {
            "status": status,
            "charging": charging,
            "saved_at": now,
            "charging_saved_at": charging_at if charging is not None else None,
        }
        self._schedule_trip_save()

    def _show_saved_vehicle_data(self, data) -> None:
        """At startup, with the car not answering: show what it last said."""
        shown = []
        if data.get("status") is None and getattr(self, "_saved_status", None) is not None:
            data["status"] = self._saved_status
            shown.append("status")
        if data.get("charging") is None and getattr(self, "_saved_charging", None) is not None:
            data["charging"] = self._saved_charging
            shown.append("charging data")
        if shown:
            LOGGER.info(
                "VIN %s: no %s at startup (%s); showing what was saved at %s "
                "until it answers",
                self.vin,
                " or ".join(shown),
                "the car didn't answer" if "status" in shown
                else (getattr(getattr(self, "charging_freshness", None), "last_error", None)
                      or "the charging request didn't answer"),
                getattr(self, "_saved_vehicle_data_at", None) or "an earlier poll",
            )

    def _apply_official_battery_health(self, options):
        """Hand Battery Health (Estimated) the official health % from the
        options, saving the trip stats if its reference changed."""
        stats = getattr(self, "trip_stats", None)
        if stats is None or not hasattr(stats, "set_official_health"):
            return
        pct = parse_official_health((options or {}).get(CONF_OFFICIAL_BATTERY_HEALTH))
        if stats.set_official_health(pct, datetime.now(timezone.utc).isoformat()):
            LOGGER.info(
                "VIN %s: Battery Health (Estimated) %s",
                self.vin,
                f"now starts from the official {pct:g}%" if pct is not None
                else "back to starting from the first charges measured",
            )
            self._schedule_trip_save()

    def _schedule_trip_save(self):
        """Persist trip state in the background (best-effort)."""
        try:
            self.config_entry.async_create_background_task(
                self.hass,
                self.trip_stats.async_save(),
                f"mg_saic_trip_save_{self.vin}",
            )
        except Exception as e:  # noqa: BLE001 - persistence must never break a poll
            LOGGER.debug("Trip save scheduling failed for VIN %s: %s", self.vin, e)

    @property
    def charging_stopped_per_status(self) -> bool:
        """No charging data this poll, but the car's status says it isn't
        charging (see logic.status_says_not_charging)."""
        data = getattr(self, "data", None) or {}
        if data.get("charging") is not None:
            return False
        return status_says_not_charging(
            data.get("status"),
            flag_trusted=getattr(self, "_charging_flag_seen", False),
        )

    @property
    def charging_per_status(self) -> bool:
        """No charging data this poll, but the car's status says it's
        charging (#520, see logic.status_says_charging). Charging Status shows
        Charging, the gun connected, and the live figures unknown."""
        data = getattr(self, "data", None) or {}
        if data.get("charging") is not None:
            return False
        if is_india_backend(getattr(self, "client", None)):
            return False
        return status_says_charging(
            data.get("status"),
            flag_trusted=getattr(self, "_charging_flag_seen", False),
        )

    def _note_charging_flag(self, status_data, charging_data) -> None:
        """Learn whether this car's status charging flag can be believed:
        seen at 1 while the charging data says charging. Kept across
        restarts (#520)."""
        if self.is_charging and status_charging_flag(status_data) == 1:
            if not getattr(self, "_charging_flag_seen", False):
                LOGGER.debug("VIN %s: status charging flag confirmed", self.vin)
            self._charging_flag_seen = True
            trip_stats = getattr(self, "trip_stats", None)
            if trip_stats is not None and getattr(trip_stats, "charging_flag_seen", None) is not True:
                trip_stats.charging_flag_seen = True
                self._schedule_trip_save()
        elif charging_data is None and status_says_not_charging(
            status_data, flag_trusted=getattr(self, "_charging_flag_seen", False)
        ):
            LOGGER.debug(
                "No charging data for VIN %s, but the car's status says it isn't "
                "charging: charging power, current and status show not charging",
                self.vin,
            )
        elif charging_data is None and status_says_charging(
            status_data, flag_trusted=getattr(self, "_charging_flag_seen", False)
        ):
            LOGGER.debug(
                "No charging data for VIN %s, but the car's status says it's "
                "charging: Charging Status shows Charging, the live charging "
                "figures unknown, and it's polled as charging",
                self.vin,
            )

    def _update_state(self, data):
        """Update state variables based on fetched data."""
        status_data = data.get("status")
        charging_data = data.get("charging")
        if status_data is not None:
            self.last_status_data = status_data
            self._save_vehicle_data(status_data, charging_data)
        india = is_india_backend(getattr(self, "client", None))
        state_now = None
        if india:
            basic = getattr(status_data, "basicVehicleStatus", None)
            rcs = getattr(charging_data, "rvsChargeStatus", None)
            advanced = []
            for source, key in ((basic, "status"), (rcs, "charge")):
                stamp = getattr(source, "measurement_time", None)
                previous = getattr(self, f"_india_state_{key}_time", None)
                if stamp is not None and (previous is None or stamp > previous):
                    setattr(self, f"_india_state_{key}_time", stamp)
                    advanced.append(stamp)
                elif key == "status":
                    status_data = None
                else:
                    charging_data = None
            if charging_data is None and self.is_charging:
                last_charge = getattr(self, "_india_state_charge_time", None)
                if (
                    last_charge is None
                    or datetime.now(timezone.utc).timestamp() - last_charge
                    > INDIA_CHARGING_FLAG_MAX_AGE.total_seconds()
                ):
                    # Expiry releases the operational flag; without a charge
                    # measurement it must not invent a stop/activity timestamp.
                    self.is_charging = self._prev_is_charging = False
            if not advanced:
                return
            state_now = datetime.fromtimestamp(max(advanced), timezone.utc)
            status_now = (datetime.fromtimestamp(basic.measurement_time, timezone.utc)
                          if status_data is not None else None)
            charge_now = (datetime.fromtimestamp(rcs.measurement_time, timezone.utc)
                          if charging_data is not None else None)
            self._india_trip_charge_advanced = charging_data is not None
        if charging_data is not None:
            self.last_charging_data = charging_data
        recent_activity = False

        # Vehicle status
        if status_data:
            basic_status = getattr(status_data, "basicVehicleStatus", None)
            if basic_status is None:
                LOGGER.warning("basicVehicleStatus is not available in Status Data.")
                return

            # Clear the optimistic ventilation flag if the windows have closed.
            self._update_ventilation_from_status(basic_status)

            power_mode = getattr(basic_status, "powerMode", None)

            # Trip open/close (#301) — evaluated every poll from power_mode, so
            # it's independent of the is_powered_on transition (which the 323
            # start-message hint pre-sets before this poll runs).
            if power_mode is not None or not india:
                self._update_trip_state(power_mode, basic_status, data.get("charging") if india else charging_data)

            # Detect Power State
            # Track previous state so we catch the transition even if a prior
            # poll returned None (generic response during power-down window)
            # A power-on we stopped trusting for lack of confirmation (#472)
            # still counts as on here: the same drive carrying on keeps its
            # Last Powered On time, and its end is handled as a power-off.
            was_on = self.is_powered_on or (
                not india and getattr(self, "_power_on_unconfirmed", False)
            )
            self._prev_is_powered_on = was_on
            if power_mode in [2, 3]:
                if not was_on:
                    self.last_powered_on_time = status_now if india else datetime.now(timezone.utc)
                self.is_powered_on = True
                self._power_on_confirmed_at = datetime.now(timezone.utc)
                self._power_on_unconfirmed = False
            elif power_mode is not None or not india:
                self._power_on_unconfirmed = False
                if was_on:
                    self.last_powered_off_time = status_now if india else datetime.now(timezone.utc)
                    LOGGER.info(
                        "Vehicle powered off detected for VIN %s — "
                        "%s post-shutdown refresh sequence",
                        self.vin,
                        "starting" if self.enable_shutdown_refresh_sequence else "skipping (disabled)",
                    )
                    if self.enable_shutdown_refresh_sequence:
                        self._start_shutdown_refresh_sequence()
                self.is_powered_on = False

            # Detect vehicle activity
            recent_activity = self._detect_activity(basic_status, charging_data)
            if india and recent_activity:
                state_now = status_now

        if not india:
            self._expire_unconfirmed_power_on(status_data)

        # Charging status
        if charging_data is not None or not india:
            self.is_charging = False
        if charging_data:
            chrg_mgmt_data = getattr(charging_data, "chrgMgmtData", None)
            if chrg_mgmt_data:
                self.is_charging = (
                    getattr(chrg_mgmt_data, "bmsChrgSts", None) in CHARGING_STATUS_CODES
                )
        self._note_charging_flag(status_data, charging_data)
        self._charging_per_status_now = (
            not india
            and charging_data is None
            and status_says_charging(
                status_data, flag_trusted=getattr(self, "_charging_flag_seen", False)
            )
        )

        # Charge-session tracking for Last Charge Energy (#262). Runs before
        # the transition handling below because it needs the raw charging data
        # to distinguish a real charge-stop from the endpoint dropping out.
        self._update_charge_state(
            (getattr(data.get("status"), "basicVehicleStatus", None) if india
             else getattr(status_data, "basicVehicleStatus", None) if status_data else None),
            charging_data,
        )

        # A charging -> not-charging transition (charge complete, or the
        # charging endpoint dropping out) is registered as activity so the
        # grace-period poll re-checks soon, instead of the interval jumping
        # straight to the slow idle poll and missing the "Charging Complete /
        # Connecting" transition (reported by @HarryFlatter, #262). Note that a
        # failed charging fetch drops charging_data to None, which flips
        # is_charging to False — so this also recovers quickly when the charging
        # endpoint blips. We only trigger on charge-stop; plug-in is already
        # caught by the lock/shutdown-sequence logic.
        if self._prev_is_charging and not self.is_charging:
            if india:
                state_now = max(state_now, charge_now) if recent_activity else charge_now
            LOGGER.debug(
                "Charging stopped/dropped for VIN %s — flagging activity so a "
                "grace-period poll re-checks",
                self.vin,
            )
            recent_activity = True
        self._prev_is_charging = self.is_charging

        # Missed-transition guard: if vehicle status was unavailable (None) but
        # charging data confirms the car is now charging, we know the car must
        # have powered off. Fire the shutdown sequence if we haven't already.
        if (
            not india
            and not status_data
            and self.is_charging
            and self._prev_is_powered_on
            and self.is_powered_on
        ):
            if self._shutdown_refresh_task is None or self._shutdown_refresh_task.done():
                LOGGER.info(
                    "Charging detected after status unavailable for VIN %s — "
                    "inferring shutdown, %s post-shutdown refresh sequence",
                    self.vin,
                    "starting" if self.enable_shutdown_refresh_sequence else "skipping (disabled)",
                )
                self.last_powered_off_time = status_now if india else datetime.now(timezone.utc)
                self.is_powered_on = False
                if self.enable_shutdown_refresh_sequence:
                    self._start_shutdown_refresh_sequence()

        # Update activity timestamp
        if recent_activity:
            new_activity_time = state_now if india else datetime.now(timezone.utc)
            if self.last_vehicle_activity != new_activity_time:
                self.last_vehicle_activity = new_activity_time
                LOGGER.debug(
                    "Updated Last Vehicle Activity: %s", self.last_vehicle_activity
                )
            # Genuine detected activity (doors, lock, engine, journey change) is
            # positive proof the car is awake — clear any stale unreachable flag.
            # This is distinct from a plain cached-status poll, which is not.
            self._mark_reachable()

        self._save_activity_times_if_changed()

        # Notify listeners of data changes
        self.async_update_listeners()

    # Chech Vehicle Activity
    def _detect_activity(self, basic_status, charging_data=None):
        """Detect recent activity based on changes in vehicle status and charging.

        Lock-to-locked transition (0 → 1) is treated as a special trigger:
        when the car locks while not already charging, it almost certainly means
        the occupants have just arrived home and may be about to plug in.  We
        start the post-shutdown rapid refresh sequence immediately on lock so
        that plug-in is detected within 1-3 minutes without waiting for SAIC's
        slow poweroff message or the background poll timer.

        This is strictly better than waiting for poweroff detection because:
        - Lock is a real-time state change from the vehicle status API (no SAIC
          message queue delay)
        - Charging port must be opened before locking, so lock always follows
          plug-in at home
        - The sequence exits as soon as is_charging is True, so false triggers
          (locking at a shop) just run a few extra polls then stop harmlessly

        Only when the car is OFF (powerMode 0): many cars lock themselves once
        they pass a set speed, which is an unlocked -> locked transition
        mid-drive. Seen live on a MGS6 at 07:39 -- powerMode 2, 17.5 km/h,
        9 km into the trip -- and it cost two pointless refreshes. Nothing is
        lost by skipping it: when the car is switched off, the power-off
        trigger starts the same sequence. An unknown powerMode keeps the old
        behaviour.
        """
        activity_keys = [
            "lockStatus",
            "driverDoor",
            "passengerDoor",
            "rearLeftDoor",
            "rearRightDoor",
            "bootStatus",
            "bonnetStatus",
            "remoteClimateStatus",
            "rmtHtdRrWndSt",
            "engineStatus",
            # Windows (#262): opening a window with the key or the app is
            # activity too. Phantom always-open windows (e.g. the MG3 Hybrid's
            # passenger window) never change, so they never count.
            "driverWindow",
            "passengerWindow",
            "rearLeftWindow",
            "rearRightWindow",
        ]
        detected_activity = False
        lock_just_engaged = False

        # Check for door, lock, and other physical activity
        for key in activity_keys:
            current_value = getattr(basic_status, key, None)
            if getattr(basic_status, "india", False) is True and current_value is None:
                continue
            last_value = getattr(self, f"_last_{key}", None)
            if last_value is None and current_value is not None:
                # First reading since Home Assistant started: nothing to
                # compare with, so it's a baseline, not activity. Counting it
                # made every restart show up as Last Vehicle Activity (#262).
                setattr(self, f"_last_{key}", current_value)
                continue
            if current_value != last_value:
                LOGGER.debug(
                    "Detected activity for %s: previous=%s, current=%s",
                    key,
                    last_value,
                    current_value,
                )
                # Detect the specific locked transition (unlocked → locked)
                if key == "lockStatus" and last_value == 0 and current_value == 1:
                    lock_just_engaged = True
                # A climate session has ENDED (active -> off): forget which
                # mode HA last asked for. On cars where Cool and Heat share
                # one status, that request is the only thing saying which way
                # the car is going -- and it outlived its session, so an app-
                # started LOW (cooling 22 -> 18°C, 2026-09-25) showed as Heat
                # from the previous night's HA HIGH. Only on the transition:
                # a plain 0 is also what the car reports for a few seconds
                # after HA sends a command, and must not wipe that request.
                if (
                    key == "remoteClimateStatus"
                    and last_value not in (None, 0)
                    and current_value == 0
                ):
                    self.requested_hvac_mode = "off"
                    self.requested_climate_byte = None
                setattr(self, f"_last_{key}", current_value)
                detected_activity = True

        # Check for power state changes
        power_mode = getattr(basic_status, "powerMode", None)
        if power_mode is not None and getattr(self, "_last_power_mode", None) is None:
            self._last_power_mode = power_mode  # baseline, see above
        elif power_mode is not None and power_mode != getattr(
            self, "_last_power_mode", None
        ):
            LOGGER.debug(
                "Detected power mode change: previous=%s, current=%s",
                getattr(self, "_last_power_mode", None),
                power_mode,
            )
            self._last_power_mode = power_mode
            detected_activity = True

        # Check for charging status changes
        if charging_data:
            charging_status = getattr(charging_data, "bmsChrgSts", None)
            if (
                charging_status is not None
                and getattr(self, "_last_charging_status", None) is None
            ):
                self._last_charging_status = charging_status  # baseline
            elif charging_status != getattr(self, "_last_charging_status", None):
                LOGGER.debug(
                    "Detected charging status change: previous=%s, current=%s",
                    getattr(self, "_last_charging_status", None),
                    charging_status,
                )
                self._last_charging_status = charging_status
                detected_activity = True

        # Lock-engaged trigger: start the post-shutdown rapid refresh sequence
        # when the car locks while not already actively charging.
        # This catches the "just arrived home, about to plug in" scenario without
        # any dependency on the slow SAIC poweroff notification.
        #
        # Not while the car is on: auto-locking once moving is also an
        # unlocked -> locked transition (see docstring).
        if lock_just_engaged and power_mode not in (None, 0):
            LOGGER.debug(
                "Lock engaged for VIN %s with the car on (powerMode %s, e.g. "
                "auto-lock while driving) — not starting the post-shutdown "
                "sequence; the power-off trigger will when the car is switched off",
                self.vin,
                power_mode,
            )
        elif (
            lock_just_engaged
            and (getattr(basic_status, "india", False) is not True or power_mode == 0)
            and not self.is_charging
            and self.enable_shutdown_refresh_sequence
        ):
            if self._shutdown_refresh_task is None or self._shutdown_refresh_task.done():
                LOGGER.info(
                    "Lock engaged for VIN %s while not charging — "
                    "starting post-shutdown refresh sequence to catch plug-in",
                    self.vin,
                )
                self._start_shutdown_refresh_sequence()
            else:
                LOGGER.debug(
                    "Lock engaged for VIN %s but shutdown sequence already running — "
                    "not starting a second one",
                    self.vin,
                )

        # Log no activity detected
        if not detected_activity:
            LOGGER.debug("No changes detected in monitored keys or charging status.")

        return detected_activity

    # Adjust Update Intervals
    def _expire_unconfirmed_power_on(self, status_data) -> None:
        """Stop treating the car as powered on if nothing has confirmed it.

        Only a status we accept can show the car switched off. If every
        status is thrown away (a clock reset to 2019 after a 12 V battery swap,
        #472) or fails, a power-on from a Vehicle Start message would stand
        forever, and the powered-on interval would keep waking a parked car.
        After POWER_ON_UNCONFIRMED_LIMIT without confirmation, the normal idle
        intervals apply instead. Nothing else is recorded: no power-off time,
        no post-shutdown checks, no trip end, since none of that was seen.
        """
        if not self.is_powered_on:
            return
        basic = getattr(status_data, "basicVehicleStatus", None) if status_data else None
        if getattr(basic, "powerMode", None) is not None:
            return  # this poll read the power state itself
        confirmed_at = getattr(self, "_power_on_confirmed_at", None)
        if confirmed_at is None:
            return
        unconfirmed_for = datetime.now(timezone.utc) - confirmed_at
        if unconfirmed_for < POWER_ON_UNCONFIRMED_LIMIT:
            return
        LOGGER.info(
            "VIN %s: no accepted status has confirmed the car is on for %s -- "
            "no longer treating it as powered on, so the normal intervals "
            "apply until a status shows it on (#472)",
            self.vin,
            str(unconfirmed_for).split(".")[0],
        )
        self.is_powered_on = False
        self._power_on_unconfirmed = True

    def _adjust_update_interval(self):
        """Adjust update interval dynamically based on state."""
        if getattr(self, "_action_interval_active", False):
            # If we're in an action interval sequence, do not override intervals.
            LOGGER.debug(
                "Action interval active, skipping dynamic interval adjustment."
            )
            return

        if self.holiday_fully_quiet_active:
            # Nothing is sent to the car, so the next scheduled update only
            # needs to come round to notice Fully Quiet being turned off.
            self.update_interval = self.holiday_update_interval or self.default_update_interval
            LOGGER.debug(
                "Holiday Mode Fully Quiet: next scheduled update (which won't "
                "contact the car) in %s.",
                self.update_interval,
            )
            self._schedule_refresh()
            return

        now = datetime.now(timezone.utc)

        # Use restored or initialized timestamps for calculations
        last_powered_off_time = self.last_powered_off_time or (
            now - timedelta(hours=24)
        )
        last_vehicle_activity = self.last_vehicle_activity or (
            now - timedelta(hours=24)
        )

        # Calculate durations since last activity or powered-off state
        idle_duration = now - last_powered_off_time
        activity_duration = now - last_vehicle_activity

        LOGGER.debug(
            "Evaluating interval adjustment: Powered On: %s, Charging: %s, "
            "Idle Duration: %s, Activity Duration: %s",
            self.is_powered_on,
            self.is_charging,
            idle_duration,
            activity_duration,
        )

        # Determine update interval based on state and recent activity
        self.update_interval = select_update_interval(
            is_powered_on=self.is_powered_on,
            is_charging=self.is_charging or getattr(self, "_charging_per_status_now", False) is True,
            is_dc_charging=self.is_dc_charging,
            idle_duration=idle_duration,
            activity_duration=activity_duration,
            default_update_interval=self.default_update_interval,
            powered_update_interval=self.powered_update_interval,
            charging_update_interval=self.charging_update_interval,
            dc_charging_update_interval=self.dc_charging_update_interval,
            is_v2x_discharging=getattr(self, "is_v2x_discharging", False),
            v2x_discharging_update_interval=getattr(
                self, "v2x_discharging_update_interval", None
            ),
            is_v2l_adapter=getattr(self, "is_v2l_adapter", False),
            v2l_adapter_update_interval=getattr(
                self, "v2l_adapter_update_interval", None
            ),
            grace_period_update_interval=self.grace_period_update_interval,
            after_shutdown_update_interval=self.after_shutdown_update_interval,
            holiday_mode=self.holiday_mode,
            holiday_update_interval=self.holiday_update_interval,
        )

        if self.quiet_active and not self.is_powered_on:
            # Quiet hours: the next scheduled update only reads SAIC's stored
            # status, at the idle cadence whatever the car is doing -- or
            # sooner, when a "has the charge finished?" check is due.
            interval = self._quiet_idle_interval()
            due = getattr(self, "_quiet_finish_check_at", None)
            if due is not None:
                interval = min(interval, max(due - now, timedelta(minutes=1)))
            self.update_interval = interval
            LOGGER.debug(
                "Quiet charging: next scheduled update reads SAIC's stored status "
                "in %s.",
                interval,
            )
            self._schedule_refresh()
            return

        if self.is_powered_on:
            LOGGER.debug("Vehicle is powered on. Using powered update interval.")
        elif self.is_dc_charging:
            LOGGER.debug("Vehicle is DC charging. Using DC charging update interval.")
        elif getattr(self, "is_v2x_discharging", False):
            LOGGER.debug("Vehicle is discharging (V2X). Using V2X discharging update interval.")
        elif getattr(self, "is_v2l_adapter", False) and (
            self.update_interval == getattr(self, "v2l_adapter_update_interval", None)
        ):
            LOGGER.debug("V2L adapter connected. Using V2L adapter update interval.")
        elif self.is_charging:
            LOGGER.debug("Vehicle is AC charging. Using charging update interval.")
        elif getattr(self, "_charging_per_status_now", False) is True:
            LOGGER.debug(
                "No charging data, but the car's status says it's charging. "
                "Using charging update interval."
            )
        elif self.update_interval == self.grace_period_update_interval:
            LOGGER.debug("Within grace period. Using grace period interval.")
        elif self.update_interval == self.after_shutdown_update_interval:
            LOGGER.debug("Within shutdown window. Using shutdown interval.")
        else:
            LOGGER.debug("No recent activity. Using default update interval.")

        # Log and schedule the next refresh
        LOGGER.debug(f"Adjusted update interval: {self.update_interval}.")
        self._schedule_refresh()

    # Additional Update Intervals for Actions and Confirmation
    async def schedule_action_refresh(self, vin, immediate_interval, long_interval):
        """Schedule non-blocking follow-up refreshes after an action."""
        # A command reached this point, which means it succeeded (failures raise
        # before here) — positive proof the car is reachable, so clear any
        # unreachable flag. Covers every command centrally.
        self.note_command_ok()
        self._action_refresh_generation += 1
        generation = self._action_refresh_generation

        if self._action_refresh_task and not self._action_refresh_task.done():
            self._action_refresh_task.cancel()

        self._action_refresh_task = self.hass.async_create_task(
            self._run_action_refresh_sequence(
                vin,
                immediate_interval,
                long_interval,
                generation,
            )
        )

    async def _run_action_refresh_sequence(
        self,
        vin,
        immediate_interval,
        long_interval,
        generation,
    ):
        """Run action follow-up refreshes in the background."""
        self._action_interval_active = True

        try:
            self.update_interval = immediate_interval
            self.next_update_time = utcnow() + self.update_interval
            self.async_update_listeners()
            LOGGER.debug(
                "Scheduling immediate refresh with interval %s for VIN: %s.",
                immediate_interval,
                vin,
            )
            await self.async_request_refresh()

            await asyncio.sleep(immediate_interval.total_seconds())

            self.update_interval = long_interval
            self.next_update_time = utcnow() + self.update_interval
            self.async_update_listeners()
            LOGGER.debug(
                "Switching to long interval %s for VIN: %s after immediate refresh.",
                long_interval,
                vin,
            )
            await self.async_request_refresh()

            await asyncio.sleep(long_interval.total_seconds())
        except asyncio.CancelledError:
            LOGGER.debug("Cancelled action refresh sequence for VIN: %s.", vin)
            raise
        finally:
            if generation == self._action_refresh_generation:
                self._action_interval_active = False
                self._action_refresh_task = None
                self._adjust_update_interval()


    # ── Post-shutdown rapid refresh sequence ─────────────────────────────────

    def _start_shutdown_refresh_sequence(self) -> None:
        """Kick off a background task that polls rapidly after engine-off.

        Because the SAIC REST API has no dedicated shutdown alarm type, the
        coordinator may not poll again for up to 15 minutes after the car
        turns off (it was on the powered-on interval). This sequence fires
        a series of extra refreshes at POST_SHUTDOWN_REFRESH_SEQUENCE intervals
        so that plug-in events are detected within ~1-25 minutes (refreshes at
        1, 3, 7, 15 and 25 minutes), exiting early as soon as charging is seen.
        """
        if self._confirming_parked_lock():
            return

        # Cancel any existing shutdown refresh from a previous cycle
        if self._shutdown_refresh_task and not self._shutdown_refresh_task.done():
            self._shutdown_refresh_task.cancel()
        if getattr(self, "holiday_mode", False):
            # They're there to catch you plugging in when you get home.
            # During a dealer visit they reached the car every time it was
            # switched off (#460, @HarryFlatter's HS PHEV).
            LOGGER.info(
                "Holiday Mode: no post-shutdown refreshes for VIN %s", self.vin
            )
            return

        self._shutdown_refresh_task = self.config_entry.async_create_background_task(
            self.hass,
            self._run_shutdown_refresh_sequence(),
            f"mg_saic_shutdown_refresh_{self.vin}",
        )

    async def _run_shutdown_refresh_sequence(self) -> None:
        """Run the post-shutdown refresh sequence."""
        try:
            for delay in POST_SHUTDOWN_REFRESH_SEQUENCE:
                await asyncio.sleep(delay)
                # Not during quiet charging: these are live polls, and quiet
                # charging is already watching the stored status for a plug-in.
                # A car switched off at 18:50 with quiet charging from 19:00
                # had its 19:06 and 19:16 checks reach the car mid-charge (#269).
                if self.quiet_active and not self.is_powered_on:
                    LOGGER.info(
                        "Quiet charging: post-shutdown refreshes stopped for VIN %s",
                        self.vin,
                    )
                    break
                if getattr(self, "holiday_mode", False):
                    LOGGER.info(
                        "Holiday Mode: post-shutdown refreshes stopped for VIN %s",
                        self.vin,
                    )
                    break
                LOGGER.info(
                    "Post-shutdown refresh for VIN %s (delay was %ds)",
                    self.vin,
                    delay,
                )
                await self.async_request_refresh()
                # If the car is now charging, the coordinator interval will have
                # already switched to charging interval — we can stop early.
                if self.is_charging:
                    LOGGER.info(
                        "Charging detected for VIN %s — ending post-shutdown sequence",
                        self.vin,
                    )
                    break
        except asyncio.CancelledError:
            LOGGER.debug(
                "Post-shutdown refresh sequence cancelled for VIN %s", self.vin
            )
            raise
        finally:
            self._shutdown_refresh_task = None

    def register_command_error_event_entity(self, entity) -> None:
        """Register (or deregister, with entity=None) the command-error Event
        entity so the coordinator can fire events through it.

        Called by SAICMGCommandErrorEvent.async_added_to_hass /
        async_will_remove_from_hass — entities never need to call this
        directly.
        """
        self._command_error_event_entity = entity

    # ── Failed commands: a persistent notification for every kind ───────────
    #
    # Every failed command gets the Command Errors event and a persistent
    # notification, whichever way it was sent (an entity, an mg_saic action,
    # a button), so failures are visible without stopping anyone's
    # automations (James, 5 Nov 2026: errors need parity -- the event and a
    # notification -- rather than an error that halts the automation, as the
    # India backend does). One notification per car per kind, replaced by
    # the next, so a retrying automation doesn't pile them up; all cleared
    # when a later command to the car succeeds. Commands only: a failed
    # background update is what Reachability and Data Freshness are for.
    _FAILURE_NOTIFICATION_KINDS = ("unreachable", "failed", "limit", "not_locked")

    def _failure_notification_id(self, kind: str, vin: str | None = None) -> str:
        vin = vin or getattr(self, "vin", "")
        if kind == "limit":
            return f"mg_saic_command_limit_{vin}"
        if kind == "not_locked":
            return f"mg_saic_vehicle_not_locked_{vin}"
        return f"mg_saic_command_{kind}_{vin}"

    def _vehicle_label(self, vin: str) -> str:
        vin_info = getattr(self, "vin_info", None)
        if vin_info is not None:
            return f"{vin_info.brandName} {vin_info.modelName} (VIN: {vin})"
        return f"VIN: {vin}"

    def _note_failure_notification(self, kind: str) -> None:
        shown = self.__dict__.setdefault("_failure_notifications_shown", set())
        shown.add(kind)

    async def notify_command_failure(self, source: str, error) -> None:
        """A persistent notification for a command that failed for any reason
        other than SAIC refusing it (code 8, see notify_command_limit_reached
        and notify_vehicle_not_locked): the car couldn't be reached (code 4),
        or anything else (codes 6, 500, a timeout talking to SAIC, ...)."""
        from .event import _humanize_command_error

        vin = getattr(self, "vin", "")
        raw = str(error)
        details = _humanize_command_error(source, error)
        action = details.get("action") or "A remote command"
        # Code 4. The client's 30-second wait for the car's answer running out
        # also ends in code 4 (it re-raises SAIC's last reply).
        unreachable = is_vehicle_unreachable(error)
        kind = "unreachable" if unreachable else "failed"
        label = self._vehicle_label(vin)
        if unreachable:
            title = "MG SAIC: Couldn't Reach the Car"
            message = (
                f"**{action}** for {label} wasn't carried out: the car couldn't "
                "be reached. It may be asleep or out of signal.\n\n"
                "Try again in a minute or two. This notification clears itself "
                "when a command to the car next succeeds."
            )
        else:
            title = "MG SAIC: Command Failed"
            message = (
                f"**{action}** for {label} wasn't carried out.\n\n"
                f"**Reason:** {details.get('reason')}"
            )
        message += f"\n\n**Details:** {raw}"
        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": title,
                "message": message,
                "notification_id": self._failure_notification_id(kind, vin),
            },
        )
        self._note_failure_notification(kind)
        LOGGER.warning(
            "Persistent notification fired: %s for %s: %s", title, label, raw
        )

    def _clear_failure_notifications(self) -> None:
        """A command succeeded: the failure notifications are out of date."""
        shown = getattr(self, "_failure_notifications_shown", None)
        hass = getattr(self, "hass", None)
        if not shown or hass is None:
            return
        for kind in list(shown):
            notification_id = self._failure_notification_id(kind)
            try:
                hass.async_create_task(
                    hass.services.async_call(
                        "persistent_notification",
                        "dismiss",
                        {"notification_id": notification_id},
                    )
                )
            except Exception as e:  # noqa: BLE001 - supplementary
                LOGGER.debug("Could not dismiss %s: %s", notification_id, e)
        shown.clear()

    async def notify_command_limit_reached(
        self, vin: str, source: str | None = None
    ) -> None:
        """Fire a persistent notification when the remote command limit is reached.

        The SAIC API returns return code 8 when the vehicle has received too many
        remote commands without a physical key start to reset the counter. This
        notification surfaces that clearly in the HA UI rather than silently
        failing or only logging to the error log.

        Also fires a command_limit_reached event via the command-error Event
        entity (if registered), giving a queryable Logbook history of every
        time this has happened, alongside the actionable notification.

        Args:
            vin: the vehicle's VIN.
            source: optional short identifier of which command triggered the
                limit (e.g. "climate.set_hvac_mode"), included in the event
                data for diagnostics. Existing callers that don't pass this
                still work — it simply falls back to a generic label.
        """
        # Include the vehicle's brand/model name alongside the VIN so the
        # notification is identifiable at a glance in multi-vehicle setups,
        # not just by VIN. Falls back gracefully if vin_info isn't available
        # for any reason (e.g. very early in setup).
        vin_info = getattr(self, "vin_info", None)
        if vin_info is not None:
            vehicle_label = (
                f"{vin_info.brandName} {vin_info.modelName} (VIN: {vin})"
            )
        else:
            vehicle_label = f"VIN: {vin}"

        # Say what SAIC actually said. Code 8 covers several rejections, and
        # this used to tell the user to start the car with the key every
        # time -- including a transient rejection on 2026-09-24 that cleared
        # by itself 74 seconds later. Key-start advice only when SAIC's own
        # words are about a limit.
        saic_says = getattr(getattr(self, "client", None), "last_rejection_message", None)
        advice = command_rejection_advice(saic_says)
        message = f"SAIC rejected a remote command for {vehicle_label} (return code 8)."
        if saic_says:
            message += f"\n\n**SAIC's response:** {saic_says}"
        message += f"\n\n{advice}"
        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "MG SAIC: Remote Command Rejected",
                "message": message,
                "notification_id": f"mg_saic_command_limit_{vin}",
            },
        )
        self._note_failure_notification("limit")
        LOGGER.warning(
            "Persistent notification fired: command rejected by SAIC for %s: %s",
            vehicle_label,
            saic_says or "(no message)",
        )

        if self._command_error_event_entity is not None:
            # The event says what SAIC said, same as the notification above.
            # "Command limit reached" only when SAIC's message is about a
            # limit; any other code 8 is a plain rejection, with no key
            # start suggested (2026-10-02: two commands rejected about a
            # minute after a climate session ended, then the next one
            # accepted 15 s later).
            if command_rejection_is_limit(saic_says):
                self._command_error_event_entity.record_command_limit_reached(
                    source or "unknown command", saic_says
                )
            else:
                self._command_error_event_entity.record_command_rejected(
                    source or "unknown command", saic_says
                )

    async def notify_vehicle_not_locked(
        self, vin: str, source: str | None = None
    ) -> None:
        """Fire a persistent notification when a command is rejected because
        the vehicle is not locked.

        SAIC uses the same return code (8) for this as the real remote-command
        limit, and until #374 (@stfvrg) this integration reported both as
        "command limit reached" — telling the user to start the car with the
        physical key, which does nothing here and isn't needed: the same
        command succeeds immediately once the vehicle is locked. This gives it
        its own notification with the actually-correct fix.

        Also fires a dedicated vehicle_not_locked event via the command-error
        Event entity (if registered), so it's flagged distinctly from both a
        genuine command limit and a generic command failure in the Logbook.

        Args:
            vin: the vehicle's VIN.
            source: optional short identifier of which command was rejected
                (e.g. "climate.set_hvac_mode"), included in the event data
                for diagnostics. Existing callers that don't pass this still
                work — it simply falls back to a generic label.
        """
        vin_info = getattr(self, "vin_info", None)
        if vin_info is not None:
            vehicle_label = (
                f"{vin_info.brandName} {vin_info.modelName} (VIN: {vin})"
            )
        else:
            vehicle_label = f"VIN: {vin}"

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "MG SAIC: Vehicle Not Locked",
                "message": (
                    f"The last remote command to {vehicle_label} was rejected "
                    "because the vehicle is not locked.\n\n"
                    "**To fix:** lock the vehicle (with the key fob or the "
                    "iSmart app), then send the command again — no physical "
                    "key start is needed for this."
                ),
                "notification_id": f"mg_saic_vehicle_not_locked_{vin}",
            },
        )
        self._note_failure_notification("not_locked")
        LOGGER.warning(
            "Persistent notification fired: vehicle not locked for %s",
            vehicle_label,
        )

        if self._command_error_event_entity is not None:
            self._command_error_event_entity.record_vehicle_not_locked(
                source or "unknown command"
            )

    def is_climate_blocking_defrost(self) -> bool:
        """True when a running climate mode would block front defrost.

        The iSmart app refuses to send front defrost while the AC is already
        running, telling the user to "turn off AC Auto mode" first. This is
        confirmed by a decrypted capture (2026-07-16): pressing front defrost
        with the AC on (remoteClimateStatus=2) sent NO command at all — the app
        blocked it client-side. Only after the AC was switched off
        (remoteClimateStatus=0) did the defrost command go through.

        We mirror that guard so the user gets a clear, actionable message
        rather than a command that the vehicle silently ignores — and which
        would still count against the vehicle's daily remote-command limit.

        Off (0) and defrost itself (5) do not block. Any other active climate
        mode does: cool / max-cool / heat / fan-only, or 6 (the climate running
        under local in-car control).

        NOTE: only the cool case (2) is confirmed to be blocked by the app; the
        other active modes are blocked here on the same principle but are
        unverified. Over-blocking fails safe — the user is told to turn the AC
        off, which they can do — whereas under-blocking silently wastes one of
        the vehicle's limited remote commands.
        """
        # Only meaningful on backends that actually offer front defrost. The
        # India (TAP) backend does not expose front defrost and synthesises
        # remoteClimateStatus into 0/2 only, so guarding there would wrongly
        # block on a value that doesn't carry the same meaning. Gate on the
        # capability so this stays correct if profiles change in future.
        from .backends import Feature

        if not self.backend_supports(Feature.FRONT_DEFROST):
            return False

        status = self.data.get("status") if self.data else None
        basic_status = getattr(status, "basicVehicleStatus", None)
        if basic_status is None:
            return False
        remote_climate = getattr(basic_status, "remoteClimateStatus", None)
        if remote_climate is None:
            return False
        return remote_climate not in (
            REMOTE_CLIMATE_STATUS_OFF,
            REMOTE_CLIMATE_STATUS_DEFROST,
        )

    async def notify_front_defrost_blocked(
        self, vin: str, source: str | None = None
    ) -> None:
        """Fire a persistent notification when front defrost is blocked.

        Mirrors notify_command_limit_reached: raises a persistent notification
        in the HA UI so the user knows why nothing happened, and records a
        command_error event so there is a queryable Logbook history.

        Args:
            vin: the vehicle's VIN.
            source: short identifier of which control was used, e.g.
                "switch.front_defrost.turn_on" or "climate.set_preset_mode".
        """
        vin_info = getattr(self, "vin_info", None)
        if vin_info is not None:
            vehicle_label = f"{vin_info.brandName} {vin_info.modelName} (VIN: {vin})"
        else:
            vehicle_label = f"VIN: {vin}"

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "MG SAIC: Front Defrost Blocked",
                "message": (
                    f"Front defrost was not started on {vehicle_label} because "
                    "the air conditioning is already running.\n\n"
                    "**To fix:** turn the air conditioning off first, then start "
                    "front defrost.\n\n"
                    "This mirrors the iSmart app, which also requires AC Auto "
                    "mode to be turned off before front defrost can be used. The "
                    "command was not sent, so it has not used up one of the "
                    "vehicle's limited remote commands."
                ),
                "notification_id": f"mg_saic_front_defrost_blocked_{vin}",
            },
        )
        LOGGER.warning(
            "Front defrost blocked (AC already running) for %s", vehicle_label
        )
        self.record_command_error(
            source or "front_defrost",
            "Front defrost blocked: the air conditioning is already running",
        )

    def is_climate_under_local_control(self) -> bool:
        """True when the car reports its climate running under LOCAL control.

        remoteClimateStatus == 6 means the driver is operating the climate from
        the car's own dashboard, typically while driving. Confirmed SAIC-wide
        rather than per-profile: a 2026-07-17 capture with the car powered on
        (engineStatus=1, powerMode=2) but the climate switched OFF read 0, not
        6, which rules out 6 being a generic "car is on" flag.

        The car rejects remote climate commands while it is in this state, but
        SAIC's rejection is the same generic "remote control instruction
        failed, please try again later" it returns for everything else, so
        without this check the user is told nothing useful about why.
        """
        return self.current_remote_climate_status == CLIMATE_STATUS_LOCAL_CONTROL

    async def notify_climate_local_control(
        self, vin: str, source: str | None = None
    ) -> None:
        """Explain that a climate command was not sent because the driver has
        local control of the climate.

        Mirrors notify_front_defrost_blocked: a persistent notification plus a
        command_error record, so the Logbook entry says what actually happened
        instead of SAIC's generic failure text.
        """
        vin_info = getattr(self, "vin_info", None)
        if vin_info is not None:
            vehicle_label = f"{vin_info.brandName} {vin_info.modelName} (VIN: {vin})"
        else:
            vehicle_label = f"VIN: {vin}"

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "MG SAIC: Climate Under Local Control",
                "message": (
                    f"The climate command was not sent to {vehicle_label} "
                    "because the car's climate is currently being operated "
                    "from the car itself.\n\n"
                    "**To fix:** use the car's own climate controls while you "
                    "are in it, or wait until the car is parked and powered "
                    "off before sending remote commands.\n\n"
                    "The command was not sent, so it has not used up one of "
                    "the vehicle's limited remote commands."
                ),
                "notification_id": f"mg_saic_climate_local_control_{vin}",
            },
        )
        LOGGER.warning("Climate command skipped (local control) for %s", vehicle_label)
        self.record_command_error(
            source or "climate",
            "Climate command not sent: the car's climate is under local control",
        )

    def is_climate_blocking_airflow(self) -> bool:
        """True when the AC is running and would block AC Airflow.

        The MG HS PHEV (and its app) require the AC to be turned off before the
        separate AC Airflow ventilation mode can be enabled — the app shows
        "To turn on airflow, please turn off AC Auto mode" and blocks it
        client-side (confirmed by decrypted capture, #262). Sending it with the
        AC on would just be rejected by the car while still using up one of the
        3 limited remote commands, so we guard it the same way as front defrost
        and warn the user instead of auto-switching the AC off (which would also
        cost a command).

        Only meaningful on profiles that map Fan Only to AC Airflow. Off (0) and
        the car's fan-only/airflow status itself do not block; any other active
        climate status does.
        """
        if not self.climate_fan_only_airflow:
            return False
        status = self.data.get("status") if self.data else None
        basic_status = getattr(status, "basicVehicleStatus", None)
        if basic_status is None:
            return False
        remote_climate = getattr(basic_status, "remoteClimateStatus", None)
        if remote_climate is None:
            return False
        return remote_climate not in (
            REMOTE_CLIMATE_STATUS_OFF,
            *self.climate_status_fan_only,
        )

    async def notify_ac_airflow_blocked(
        self, vin: str, source: str | None = None
    ) -> None:
        """Fire a persistent notification when AC Airflow is blocked.

        Mirrors notify_front_defrost_blocked: the command is NOT sent (so it
        doesn't waste one of the vehicle's limited remote commands), and the
        user is told to turn the AC off first.
        """
        vin_info = getattr(self, "vin_info", None)
        if vin_info is not None:
            vehicle_label = f"{vin_info.brandName} {vin_info.modelName} (VIN: {vin})"
        else:
            vehicle_label = f"VIN: {vin}"

        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "MG SAIC: AC Airflow Blocked",
                "message": (
                    f"AC Airflow was not started on {vehicle_label} because the "
                    "air conditioning is already running.\n\n"
                    "**To fix:** turn the air conditioning off first, then select "
                    "Fan Only to start AC Airflow.\n\n"
                    "This mirrors the iSmart app, which requires AC Auto mode to "
                    "be turned off before AC Airflow can be used. The command was "
                    "not sent, so it has not used up one of the vehicle's limited "
                    "remote commands."
                ),
                "notification_id": f"mg_saic_ac_airflow_blocked_{vin}",
            },
        )
        LOGGER.warning(
            "AC Airflow blocked (AC already running) for %s", vehicle_label
        )
        self.record_command_error(
            source or "ac_airflow",
            "AC Airflow blocked: the air conditioning is already running",
        )

    def set_ventilation_active(self, active: bool) -> None:
        """Set/clear the optimistic ventilation flag (called by window buttons)."""
        self.ventilation_active = active
        # Reset the "seen open" latch each time we (re)assert or clear state.
        self._ventilation_windows_seen_open = False
        LOGGER.debug(
            "Ventilation flag set to %s for VIN %s", active, getattr(self, "vin", "?")
        )

    def _update_ventilation_from_status(self, basic_status) -> None:
        """Clear the ventilation flag when the windows report closed.

        Only clears after the windows have been observed open at least once
        since the ventilate command, so the brief window between pressing
        ventilate and the car actioning it (windows still reading closed)
        does not immediately switch the sensor back off.
        """
        if not self.ventilation_active or basic_status is None:
            return
        from .const import WINDOW_STATUS_FIELDS

        any_open = any(
            getattr(basic_status, field, 0) == 1 for field in WINDOW_STATUS_FIELDS
        )
        all_closed = all(
            getattr(basic_status, field, 0) in (0, None)
            for field in WINDOW_STATUS_FIELDS
        )
        if any_open:
            self._ventilation_windows_seen_open = True
        elif all_closed and self._ventilation_windows_seen_open:
            LOGGER.debug(
                "Windows reported closed after ventilation for VIN %s; "
                "clearing ventilation flag.",
                getattr(self, "vin", "?"),
            )
            self.ventilation_active = False
            self._ventilation_windows_seen_open = False

    # --- Quiet hours (#269) ------------------------------------------------
    @property
    def quiet_active(self) -> bool:
        """Quiet hours are on and Live Polling is off."""
        return bool(getattr(self, "quiet_hours", False)) and not getattr(
            self, "live_polling", True
        )

    @property
    def quiet_finish_check_at(self):
        """When the "has the charge finished?" live poll is due, or None."""
        return getattr(self, "_quiet_finish_check_at", None)

    def _quiet_idle_interval(self) -> timedelta:
        """How often to read the stored status during quiet hours."""
        if self.holiday_mode and self.holiday_update_interval:
            return self.holiday_update_interval
        return self.default_update_interval

    def _start_quiet_hours(self, restore: bool = False) -> None:
        """(Re)arm the start and end times, and set Live Polling.

        At setup (``restore``) Live Polling comes back as it was left, unless a
        start or end time passed while Home Assistant was down, in which case
        that time's state applies. When the times change it follows the clock.
        """
        for unsub in getattr(self, "_quiet_unsubs", []):
            unsub()
        self._quiet_unsubs = []
        self._quiet_finish_check_at = None
        if not self.quiet_hours:
            self.live_polling = True
            return
        start, end = self.quiet_hours_start, self.quiet_hours_end
        all_day = quiet_all_day(start, end)
        # Equal times: all day, so no timers to flip it (#269). The switch
        # still turns it off and on by hand.
        self._quiet_unsubs = [] if all_day else [
            async_track_time_change(
                self.hass,
                self._handle_quiet_hours_start,
                hour=start.hour,
                minute=start.minute,
                second=0,
            ),
            async_track_time_change(
                self.hass,
                self._handle_quiet_hours_end,
                hour=end.hour,
                minute=end.minute,
                second=0,
            ),
        ]
        now = local_now()
        if restore:
            options = self.config_entry.options
            self.live_polling = live_polling_after_restart(
                options.get(CONF_QUIET_HOURS_LIVE_POLLING),
                parse_saved_at(options.get(CONF_QUIET_HOURS_LIVE_POLLING_AT)),
                now,
                start,
                end,
            )
        else:
            self.live_polling = not in_quiet_window(now.time(), start, end)
        LOGGER.info(
            "Quiet charging for VIN %s: %s; Quiet Charging %s",
            self.vin,
            "all day (start and end both %s)" % format_hhmm(start)
            if all_day
            else "%s to %s" % (format_hhmm(start), format_hhmm(end)),
            "off" if self.live_polling else "on",
        )

    async def _handle_quiet_hours_start(self, _now=None) -> None:
        """The start time: Live Polling goes off."""
        if self.quiet_hours:
            await self.async_set_live_polling(False, reason="start time")

    async def _handle_quiet_hours_end(self, _now=None) -> None:
        """The end time: Live Polling comes back on, with one live poll."""
        if self.quiet_hours:
            await self.async_set_live_polling(True, reason="end time")

    async def async_set_live_polling(self, enabled: bool, reason: str = "switched") -> None:
        """Turn Live Polling on or off (the switch, an automation, or the times)."""
        enabled = bool(enabled)
        changed = enabled != self.live_polling
        self.live_polling = enabled
        if not enabled:
            self._cancel_parked_lock_check()
        if changed:
            self._save_live_polling()
            LOGGER.info(
                "Quiet charging: Quiet Charging %s for VIN %s (%s)",
                "off" if enabled else "on",
                self.vin,
                reason,
            )
        if enabled:
            self._quiet_finish_check_at = None
            self._quiet_checks_from_old_reading = 0
            if changed and not self.holiday_fully_quiet_active:
                # Catch up on whatever happened while it was off.
                await self.async_request_refresh()
        else:
            if changed and self.data:
                # A charge already running: still check when it should end.
                # If the last charging request failed, the last good reading
                # decides (#269).
                charging, charging_data, age = self._quiet_charge_reading(self.data)
                self._quiet_checks_from_old_reading = 0
                if charging:
                    if age is not None:
                        self._quiet_checks_from_old_reading = 1
                    self._schedule_quiet_finish_check(
                        charging_data, self.data.get("status"), age=age
                    )
            if not getattr(self, "_action_interval_active", False):
                self._adjust_update_interval()
        self.async_update_listeners()

    def _save_live_polling(self) -> None:
        """Keep Live Polling's state in the options, so it survives a restart."""
        new_options = {
            **self.config_entry.options,
            CONF_QUIET_HOURS_LIVE_POLLING: bool(self.live_polling),
            CONF_QUIET_HOURS_LIVE_POLLING_AT: utcnow().isoformat(),
        }
        self.hass.config_entries.async_update_entry(self.config_entry, options=new_options)

    async def async_set_quiet_hours_time(self, which: str, value) -> None:
        """Set Quiet Charging Start or End, persisted in the options.

        As with Holiday Mode, the options listener re-reads them and re-arms
        the times (async_update_options -> _start_quiet_hours).
        """
        key = CONF_QUIET_HOURS_START if which == "start" else CONF_QUIET_HOURS_END
        value = parse_hhmm(value, self.quiet_hours_start if which == "start" else self.quiet_hours_end)
        new_options = {**self.config_entry.options, key: format_hhmm(value)}
        self.hass.config_entries.async_update_entry(self.config_entry, options=new_options)
        LOGGER.info(
            "Quiet Charging %s set to %s for VIN %s", which, format_hhmm(value), self.vin
        )

    async def _quiet_hours_update(self):
        """A scheduled update during quiet hours: read the stored status.

        Only goes to the car when the "has it finished?" check is due, or when
        the stored status shows a charge has started since the last live poll.
        Otherwise the data stays as it was.
        """
        now = utcnow()
        due = self._quiet_finish_check_at
        if (
            due is not None
            and now >= due - timedelta(seconds=30)
            and self._charger_charging() is True
        ):
            # The charger says it's still going: the poll that would flash
            # an HS. Its "stopped" is what triggers the check now.
            self._quiet_finish_check_at = None
            LOGGER.info(
                "Quiet charging: %s still says charging; VIN %s will be "
                "checked when it stops",
                self.quiet_charger_entity,
                self.vin,
            )
            due = None
        if due is not None and now >= due - timedelta(seconds=30):
            self._quiet_finish_check_at = None
            LOGGER.info(
                "Quiet charging: live poll for VIN %s to see whether the charge "
                "has finished",
                self.vin,
            )
            data = await self._run_update_cycle()
            self._after_quiet_live_poll(data)
            return data

        reply = None
        read = getattr(self.client, "get_cached_vehicle_status", None)
        if read is not None:
            lock = self._api_lock or asyncio.Lock()
            try:
                async with lock:
                    reply = await read(self.vin)
            except Exception as err:  # noqa: BLE001 - a missed read is harmless
                LOGGER.debug(
                    "Quiet charging: reading the stored status failed for VIN %s: %s",
                    self.vin,
                    err,
                )
        summary = summarise_cached_status(reply) if reply is not None else None
        flag = stored_charging_flag(summary)
        epoch = stored_status_epoch(reply)
        if summary is not None:
            self.quiet_last_stored = {
                "read_at": now.isoformat(),
                "status_time": summary.get("status_time"),
                "charging_flag": flag,
            }
        polled_for = getattr(self, "_quiet_polled_for_epoch", None)
        reason = None
        if self._charger_charging() is not None:
            # The charger says when the car charges; the stored copy is only
            # the fallback for owners without one.
            pass
        elif stored_charge_started(
            flag,
            epoch,
            known_charging=bool(self.is_charging),
            last_live_status_epoch=self._last_status_time,
            already_polled_epoch=polled_for,
        ):
            reason = "shows a charge started"
        else:
            plugged_in, soc_pct, target_pct, live_lock = self._quiet_charge_context()
            copy_lock = stored_lock_status(summary)
            lock_changed = (
                copy_lock is not None and live_lock is not None and copy_lock != live_lock
            )
            if stored_rewrite_while_plugged(
                epoch,
                known_charging=bool(self.is_charging),
                plugged_in=plugged_in,
                last_live_status_epoch=self._last_status_time,
                already_polled_epoch=polled_for,
                soc_pct=soc_pct,
                target_pct=target_pct,
                lock_changed=lock_changed,
            ):
                reason = (
                    "was rewritten while plugged in"
                    if plugged_in
                    else "was rewritten with the car unlocked since the last poll"
                    if copy_lock == 0
                    else "was rewritten with the lock state changed"
                )
        if reason is not None:
            self._quiet_polled_for_epoch = epoch
            LOGGER.info(
                "Quiet charging: SAIC's stored status for VIN %s %s (taken %s); "
                "one live poll to see whether it is charging",
                self.vin,
                reason,
                summary.get("status_time"),
            )
            data = await self._run_update_cycle()
            self._after_quiet_live_poll(data)
            return data

        LOGGER.debug(
            "Quiet charging: stored status for VIN %s read without contacting the "
            "car (taken %s, charging flag %s); nothing new",
            self.vin,
            summary.get("status_time") if summary else None,
            flag,
        )
        if not getattr(self, "_action_interval_active", False):
            self._adjust_update_interval()
        return self.data

    # ── The owner's charger (#269) ──────────────────────────────────────────

    def _charger_followed(self) -> bool:
        """A charger entity is picked, and Quiet charging or the all-day
        option is on to use it."""
        if not getattr(self, "quiet_charger_entity", None):
            return False
        return bool(getattr(self, "quiet_hours", False)) or bool(
            getattr(self, "charger_all_day", False)
        )

    def _charger_polls_now(self) -> bool:
        """Whether the charger starting or stopping is worth a live poll now.

        During quiet hours (Live Polling off), as before. Outside them only
        with the all-day option ticked (#488). Never while the car is on (it's
        polled often then anyway) or in fully quiet Holiday Mode.
        """
        if self.is_powered_on or self.holiday_fully_quiet_active:
            return False
        return self.quiet_active or bool(getattr(self, "charger_all_day", False))

    def _charger_log_prefix(self) -> str:
        return "Quiet charging" if self.quiet_active else "Charger (all day)"

    def _charger_charging(self):
        """What the charger entity says now: True, False, or None (no entity
        or no usable state)."""
        entity_id = getattr(self, "quiet_charger_entity", None)
        if not self._charger_followed():
            return None
        hass = getattr(self, "hass", None)
        state = hass.states.get(entity_id) if hass is not None else None
        return charger_says_charging(getattr(state, "state", None))

    def _watch_charger(self) -> None:
        """(Re)subscribe to the charger entity's state changes."""
        for name in ("_charger_unsub", "_charger_stop_unsub"):
            unsub = getattr(self, name, None)
            if unsub is not None:
                unsub()
            setattr(self, name, None)
        entity_id = getattr(self, "quiet_charger_entity", None)
        if not self._charger_followed():
            return
        self._charger_unsub = async_track_state_change_event(
            self.hass, [entity_id], self._handle_charger_change
        )
        LOGGER.info(
            "%s for VIN %s: following %s for when the car charges",
            "Charger (all day)" if getattr(self, "charger_all_day", False) else "Quiet charging",
            self.vin,
            entity_id,
        )

    async def _handle_charger_change(self, event) -> None:
        """The charger started or stopped: one live poll, timed to add no
        flash of its own (see CONF_QUIET_CHARGER_ENTITY)."""
        data = getattr(event, "data", None) or {}
        new = charger_says_charging(getattr(data.get("new_state"), "state", None))
        old = charger_says_charging(getattr(data.get("old_state"), "state", None))
        if old is None and charger_woke_charging(data.get("old_state"), data.get("new_state")):
            # A charger that sleeps between charges (an Ohme Go) comes back
            # saying "charging" straight from unavailable: a charge starting.
            # Still no poll if the car is already known to be charging or was
            # full, below.
            old = False
        # Otherwise only a real change counts: a charger coming back from
        # unavailable (or Home Assistant restarting) mid-charge must not cost
        # a poll -- that one would flash an HS's lights.
        if new is None or old is None or new == old:
            return
        if not self._charger_polls_now():
            return
        prefix = self._charger_log_prefix()
        if new:
            if self._charger_stop_unsub is not None:
                self._charger_stop_unsub()
                self._charger_stop_unsub = None
                LOGGER.debug(
                    "%s: %s resumed charging within %s; no poll",
                    prefix,
                    self.quiet_charger_entity,
                    CHARGER_STOP_SETTLE,
                )
                return
            if self.is_charging:
                return
            if self._full_at_recent_reading():
                LOGGER.info(
                    "%s: %s says charging, but VIN %s was full at "
                    "the last reading; no poll",
                    prefix,
                    self.quiet_charger_entity,
                    self.vin,
                )
                return
            LOGGER.info(
                "%s: %s says charging; one live poll for VIN %s",
                prefix,
                self.quiet_charger_entity,
                self.vin,
            )
            await self.async_request_refresh()
            return
        if self._charger_stop_unsub is None:
            self._charger_stop_unsub = async_call_later(
                self.hass,
                CHARGER_STOP_SETTLE.total_seconds(),
                self._handle_charger_stopped,
            )

    async def _handle_charger_stopped(self, _now=None) -> None:
        """The charger has said "not charging" for CHARGER_STOP_SETTLE."""
        self._charger_stop_unsub = None
        if self._charger_charging() is not False:
            return
        if not self._charger_polls_now():
            return
        prefix = self._charger_log_prefix()
        if self._full_at_recent_reading():
            LOGGER.debug(
                "%s: %s stopped charging; VIN %s was already full, no poll",
                prefix,
                self.quiet_charger_entity,
                self.vin,
            )
            return
        LOGGER.info(
            "%s: %s stopped charging; one live poll for VIN %s",
            prefix,
            self.quiet_charger_entity,
            self.vin,
        )
        await self.async_request_refresh()

    def _full_at_recent_reading(self) -> bool:
        """Was the battery full (at its target) at a live reading under
        FULL_READING_MAX_AGE old? Then a charger saying "charging" is a blip,
        not a charge worth a poll."""
        data = getattr(self, "data", None) or {}
        status = data.get("status")
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        soc = self._extract_soc_pct(basic, data.get("charging"))
        reading = getattr(self, "_last_status_time", None)
        if india_measurements(basic, data.get("charging")):
            _, reading = india_measurement(basic, data.get("charging"), "soc")
        if soc is None or reading is None:
            return False
        target = self._target_soc_pct(charging_data_for_controls(self))
        if soc < target:
            return False
        return full_at_recent_reading(soc, target, reading, utcnow().timestamp())

    def _quiet_charge_context(self):
        """From the last live poll: plugged in?, battery %, target %, lock."""
        data = self.data or {}
        charging_data = data.get("charging")
        status = data.get("status")
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        gun = getattr(rcs, "chargingGunState", None) if rcs is not None else None
        plugged_in = isinstance(gun, (int, bool)) and bool(gun)
        lock = getattr(basic, "lockStatus", None) if basic is not None else None
        if isinstance(lock, bool) or lock not in (0, 1):
            lock = None
        return (
            plugged_in,
            self._extract_soc_pct(basic, charging_data),
            self._target_soc_pct(charging_data),
            lock,
        )

    def _quiet_charge_reading(self, data):
        """For Quiet Charging: (charging?, charging data to time it from, age).

        The poll's own charging data when it came back. When the charging
        request failed, the integration counts the car as not charging, but
        the charging sensors still show the last good reading. A Cyberster
        often doesn't answer that request (#269): taken as "not charging",
        Quiet Charging started with no finish check and the car wasn't
        polled again until the end time, so the sensors said "charging" all
        day. So then the last good reading decides, with its age, so the
        check is timed from when it was taken.
        """
        data = data or {}
        latest = data.get("charging")
        if latest is not None or self.is_charging:
            return bool(self.is_charging), latest, None
        held = getattr(self, "last_charging_data", None)
        chrg = getattr(held, "chrgMgmtData", None) if held is not None else None
        if chrg is None or getattr(chrg, "bmsChrgSts", None) not in CHARGING_STATUS_CODES:
            return False, None, None
        freshness = getattr(self, "charging_freshness", None)
        taken = getattr(freshness, "last_success", None)
        if taken is None:
            # Unknown age: nothing to time it from (the 2-hour fallback).
            return True, None, timedelta(0)
        return True, held, max(utcnow() - taken, timedelta(0)) or timedelta(seconds=1)

    def _after_quiet_live_poll(self, data) -> None:
        """After a live poll in quiet hours: when to check for the end of a charge."""
        if not self.quiet_active:
            return
        charging, charging_data, age = self._quiet_charge_reading(data)
        if charging and age is not None:
            # The charging request failed again: retry from the old reading,
            # but only so many times.
            used = getattr(self, "_quiet_checks_from_old_reading", 0) + 1
            self._quiet_checks_from_old_reading = used
            if used > MAX_FINISH_CHECKS_FROM_OLD_READING:
                LOGGER.info(
                    "Quiet charging: no charging data from VIN %s on the last "
                    "%d checks; waiting for the end time rather than waking it again",
                    self.vin,
                    used - 1,
                )
                self._quiet_finish_check_at = None
                charging = False
            else:
                self._schedule_quiet_finish_check(
                    charging_data, (data or {}).get("status"), age=age
                )
        elif charging:
            self._quiet_checks_from_old_reading = 0
            self._schedule_quiet_finish_check(charging_data, (data or {}).get("status"))
        else:
            # Finished, or paused (a smart tariff holding it back). A restart
            # shows up in the stored status's charging flag.
            self._quiet_finish_check_at = None
        if not getattr(self, "_action_interval_active", False):
            self._adjust_update_interval()

    def estimated_remaining_charge(self) -> timedelta | None:
        """How long the charge in progress should take, worked out from the
        battery left to fill at the power going in now -- for when the car
        gives no time remaining of its own (Remaining Charging Time)."""
        data = self.data or {}
        charging_data = data.get("charging")
        status = data.get("status")
        chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        if chrg is None:
            return None
        if self.charging_but_full():
            return timedelta(0)
        return remaining_charge_time(
            soc_pct=self._extract_soc_pct(basic, charging_data),
            target_pct=self._target_soc_pct(charging_data),
            capacity_kwh=self.resolve_battery_capacity_for(charging_data)[0],
            power_kw=self._pack_power_kw(chrg),
        )

    def charging_but_full(self) -> bool:
        """The battery is already at its target (100% with none), whatever
        the charging status says.

        @HarryFlatter's HS PHEV, 22 Nov 2026 (#488): at 21:01 the car said
        "charging" (bmsChrgSts 3) at 100% with no current going in, after a
        charge it said ended at 20:55, and gave no time remaining. The
        estimate needs power going in, so Remaining Charging Time went to
        unknown and Charging Completion Time kept the afternoon's 15:32. A
        full battery has nothing left to charge: 0 minutes.
        """
        data = self.data or {}
        charging_data = data.get("charging")
        status = data.get("status")
        if charging_data is None:
            return False
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        soc = self._extract_soc_pct(basic, charging_data)
        if not isinstance(soc, (int, float)) or isinstance(soc, bool):
            return False
        return soc >= self._target_soc_pct(charging_data)

    def _schedule_quiet_finish_check(self, charging_data, status, age=None) -> None:
        """Set the "has the charge finished?" live poll from this reading.

        ``age``: how old the reading is, when it's an older one (#269). The
        time left it gave is counted from when it was taken.
        """
        chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        remaining = remaining_charge_time(
            remaining_minutes=getattr(chrg, "chrgngRmnngTime", None),
            remaining_valid_flag=getattr(chrg, "chrgngRmnngTimeV", None),
            soc_pct=self._extract_soc_pct(basic, charging_data),
            target_pct=self._target_soc_pct(charging_data),
            capacity_kwh=self.resolve_battery_capacity_for(charging_data)[0],
            power_kw=self._pack_power_kw(chrg) if chrg is not None else None,
        )
        if age and remaining is not None:
            remaining = max(remaining - age, timedelta(0))
        delay = finish_check_delay(remaining)
        self._quiet_finish_check_at = utcnow() + delay
        LOGGER.info(
            "Quiet charging: VIN %s should finish charging in %s; checking in %s%s",
            self.vin,
            remaining if remaining is not None else "an unknown time",
            delay,
            f" (from charging data {age} old; the latest request got none)" if age else "",
        )

    @property
    def allow_negative_charging_power(self) -> bool:
        """Show negative Charging Power / Current under a charging status (#442).

        Only while the Negative Charging Values switch exists (the option is
        ticked) and is on.
        """
        return bool(
            getattr(self, "negative_charging_switch", False)
            and getattr(self, "negative_charging_values", False)
        )

    async def async_set_negative_charging_values(self, enabled: bool) -> None:
        """Turn Negative Charging Values on/off and persist it (#442).

        Kept in the options like Holiday Mode, so it survives a restart. Only
        the sensors' display changes; nothing is sent to the car.
        """
        self.negative_charging_values = enabled
        new_options = {
            **self.config_entry.options,
            CONF_NEGATIVE_CHARGING_VALUES: enabled,
        }
        self.hass.config_entries.async_update_entry(
            self.config_entry, options=new_options
        )
        LOGGER.info(
            "Negative Charging Values %s for VIN %s",
            "on" if enabled else "off",
            getattr(self, "vin", "?"),
        )
        self.async_update_listeners()

    @property
    def holiday_fully_quiet_active(self) -> bool:
        """Holiday Mode and its Fully Quiet setting are both on: no live polls
        at all, even with the car switched on or charging (#460)."""
        return bool(getattr(self, "holiday_mode", False)) and bool(
            getattr(self, "holiday_fully_quiet", False)
        )

    def _write_options(self, **changes) -> None:
        """Update Holiday Mode's settings in the options (None removes one)."""
        new_options = dict(self.config_entry.options)
        for key, value in changes.items():
            if value is None:
                new_options.pop(key, None)
            else:
                new_options[key] = value
        self.hass.config_entries.async_update_entry(
            self.config_entry, options=new_options
        )

    async def async_set_holiday_fully_quiet(self, enabled: bool) -> None:
        """Turn Holiday Mode Fully Quiet on/off and persist it."""
        self.holiday_fully_quiet = bool(enabled)
        self._write_options(**{CONF_HOLIDAY_FULLY_QUIET: bool(enabled)})
        LOGGER.info(
            "Holiday Mode Fully Quiet %s for VIN %s",
            "on" if enabled else "off",
            getattr(self, "vin", "?"),
        )

    async def async_set_holiday_until(self, until) -> None:
        """Set when Holiday Mode turns itself off (#460).

        It belongs to one holiday: it's cleared when Holiday Mode is turned
        off, however that happens. A time in the past is refused.
        """
        value = parse_holiday_until(until)
        if value is None:
            raise ValueError("Holiday Mode Until needs a date and time")
        if value <= datetime.now(timezone.utc):
            raise ValueError("Holiday Mode Until must be in the future")
        self.holiday_mode_until = value
        self._write_options(**{CONF_HOLIDAY_MODE_UNTIL: value.isoformat()})
        self._arm_holiday_until()
        LOGGER.info(
            "Holiday Mode Until set to %s for VIN %s",
            value.isoformat(),
            getattr(self, "vin", "?"),
        )

    def _arm_holiday_until(self) -> None:
        """(Re)arm the timer that turns Holiday Mode off at its end time."""
        unsub = getattr(self, "_holiday_until_unsub", None)
        if unsub is not None:
            unsub()
        self._holiday_until_unsub = None
        until = getattr(self, "holiday_mode_until", None)
        if until is None:
            return
        hass = getattr(self, "hass", None)
        if hass is None:
            return
        if until <= datetime.now(timezone.utc):
            # It passed while Home Assistant was down (or just now).
            hass.async_create_task(self._holiday_until_reached())
            return
        self._holiday_until_unsub = async_track_point_in_utc_time(
            hass, self._holiday_until_reached, until
        )

    async def _holiday_until_reached(self, _now=None) -> None:
        """Holiday Mode Until has come: turn Holiday Mode off."""
        self._holiday_until_unsub = None
        if self.holiday_mode:
            LOGGER.info(
                "Holiday Mode Until reached for VIN %s; turning Holiday Mode off",
                getattr(self, "vin", "?"),
            )
            await self.async_set_holiday_mode(False)
        elif getattr(self, "holiday_mode_until", None) is not None:
            self.holiday_mode_until = None
            self._write_options(**{CONF_HOLIDAY_MODE_UNTIL: None})

    async def async_set_holiday_mode(self, enabled: bool) -> None:
        """Turn holiday mode on/off and persist it.

        Writes ONLY the holiday_mode flag into the config entry options (never
        the user's configured intervals), which triggers the options update
        listener -> async_update_options, re-reading the flag and rescheduling
        the next poll at the holiday (or normal) cadence. Persisting to options
        means the setting survives a Home Assistant restart — important, since
        the whole point is to leave the car alone while you're away.
        """
        self.holiday_mode = enabled
        if enabled:
            self._cancel_parked_lock_check()
        changes = {"holiday_mode": enabled}
        if not enabled:
            # Holiday Mode Until belongs to the holiday that's just ended.
            self.holiday_mode_until = None
            changes[CONF_HOLIDAY_MODE_UNTIL] = None
        self._write_options(**changes)
        if not enabled:
            self._arm_holiday_until()
        LOGGER.info(
            "Holiday mode %s for VIN %s",
            "enabled" if enabled else "disabled",
            getattr(self, "vin", "?"),
        )

    def note_command_ok(self) -> None:
        """Clear the unreachable flag after a command SUCCEEDS.

        A successful remote command is positive proof the car is reachable, so
        it clears the flag immediately (unlike a status poll, which can be
        served from cache while the car is asleep).
        """
        if self._last_command_unreachable:
            LOGGER.debug(
                "Command succeeded; clearing unreachable flag for VIN %s",
                getattr(self, "vin", "?"),
            )
        self._mark_reachable()
        self._clear_failure_notifications()

    @property
    def car_unreachable(self) -> bool:
        """Flagged unreachable: several polls in a row got code 4 (#238)."""
        return bool(getattr(self, "_last_command_unreachable", False))

    def _mark_reachable(self) -> None:
        """Clear the unreachable flag and reset the debounce counter.

        Called on positive proof the car is reachable: a status response with a
        fresh (advanced) statusTime, genuine detected activity, or a successful
        live command.
        """
        self._last_command_unreachable = False
        self._last_command_unreachable_time = None
        self._consecutive_unreachable_polls = 0

    def _update_reachability_after_poll(self, fresh_status: bool) -> None:
        """Apply the code-4 debounce at the end of a poll cycle.

        - Fresh status this cycle → proof of reachability, reset everything.
        - Otherwise, if this cycle saw a code 4 with no fresh data, count it;
          flag 'unreachable' only once enough consecutive polls have failed, so
          a transient mid-drive hiccup doesn't flip the sensor (#238).
        """
        if fresh_status:
            self._mark_reachable()
        elif self._code4_this_cycle:
            self._consecutive_unreachable_polls += 1
            if (
                self._consecutive_unreachable_polls
                >= UNREACHABLE_CONSECUTIVE_POLL_THRESHOLD
                and not self._last_command_unreachable
            ):
                self._last_command_unreachable = True
                self._last_command_unreachable_time = datetime.now(timezone.utc)
                LOGGER.debug(
                    "Vehicle flagged unreachable after %s consecutive failed "
                    "polls for VIN %s",
                    self._consecutive_unreachable_polls,
                    getattr(self, "vin", "?"),
                )

    def note_command_unreachable(self) -> None:
        """Record that a live command/poll failed with the 'can't reach car'
        code (4) this cycle.

        This no longer flips the Vehicle Reachability sensor on its own. A single
        code 4 ("remote control instruction failed, please try again later") is
        often just a transient backend hiccup — flagging on the first one made
        the sensor flip-flop to 'unreachable' and back throughout a drive
        (reported by @SteveMSJ on #238). Instead we mark that this cycle saw a
        code 4; only after several consecutive polls fail to bring fresh data
        (see the debounce in _run_update_cycle) is the car flagged unreachable.
        This also fixes the related edge case Steve raised — a car that stops in
        a no-signal spot right after a drive: is_powered_on is still 'on' from
        the last good poll, but because fresh data stops arriving the consecutive
        failures still cross the threshold and it correctly reads 'unreachable'.
        """
        self._code4_this_cycle = True
        LOGGER.debug(
            "Return code %s seen this cycle for VIN %s (consecutive so far: %s)",
            SAIC_RETURN_CODE_UNREACHABLE,
            getattr(self, "vin", "?"),
            self._consecutive_unreachable_polls,
        )

    @property
    def current_remote_climate_status(self):
        """The car's raw remoteClimateStatus value, or None if unavailable."""
        status = self.data.get("status") if self.data else None
        basic = getattr(status, "basicVehicleStatus", None) if status else None
        return getattr(basic, "remoteClimateStatus", None) if basic else None

    def climate_mode_from_status(self):
        """Decode remoteClimateStatus into a mode string.

        Returns one of "off", "cool", "fan_only", "heat", "heat_cool",
        "defrost", "on_local", "unknown", or None when no status is
        available. Uses the same per-model reverse maps the climate entity
        uses, so the A/C switch and the Climate Mode sensor agree with the
        climate entity's hvac_mode.
        """
        s = self.current_remote_climate_status
        if s is None:
            return None
        # Ambiguous status: cool and heat share this exact status code on this
        # car (mode_select cars where one status value covers the whole
        # temperature range -- e.g. AH4EM's mode 2, confirmed #336, #243).
        # climate_status_heat/climate_status_cool can't disambiguate a value
        # both point at, so trust what was actually last requested instead of
        # guessing -- checked first since the sets below would otherwise
        # always resolve it to whichever is checked first, regardless of
        # which was really sent.
        #
        # AC On (HEAT_COOL) sends this exact same ambiguous byte too, and
        # requested_hvac_mode records it the same way the climate entity
        # does -- without checking for it here, a genuine AC On selection
        # fell through to the "cool" default the moment status caught up,
        # exactly the bug already fixed on the climate entity itself.
        # Classic fan_speed cars (#495): the car echoes the fan byte HA sent,
        # so that byte means whatever HA asked for -- see the climate entity.
        if (
            getattr(self, "requested_climate_byte", None) is not None
            and s == self.requested_climate_byte
            and self.requested_hvac_mode in ("cool", "heat", "heat_cool")
        ):
            return self.requested_hvac_mode
        if (
            self.climate_mode_cool == self.climate_mode_heat
            and s == self.climate_mode_cool
        ):
            if self.requested_hvac_mode in ("cool", "heat", "heat_cool"):
                return self.requested_hvac_mode
            # Not requested by HA this session (e.g. started from the app):
            # direction unknown -- see the climate entity's hvac_mode.
            return "heat_cool"
        if s in self.climate_status_heat:
            return "heat"
        if s in self.climate_status_defrost:
            return "defrost"
        if s in self.climate_status_cool:
            return "cool"
        if s in self.climate_status_fan_only:
            return "fan_only"
        if s == 0:
            return "off"
        if s == CLIMATE_STATUS_LOCAL_CONTROL:
            # 6 = the climate is running under LOCAL control — i.e. the driver
            # is operating it from the dashboard (typically while driving), not
            # a remote command. Confirmed SAIC-wide, not tied to a profile.
            return "on_local"
        return "unknown"

    @property
    def vehicle_reachability(self) -> str:
        """Inferred reachability state for the Vehicle Reachability sensor.

        - unreachable:   a live command recently failed with code 4
        - awake:         car powered on, or the car reported recently
        - likely_asleep: the car has not reported for longer than the
                         stale-data threshold

        The staleness basis is the vehicle's OWN status timestamp
        (`statusTime` — when the car last reported to SAIC), NOT our polling
        cadence, so slowing polling (holiday mode) cannot falsely flip it to
        asleep. Using statusTime rather than our activity detection also means
        a car that is awake and returning fresh data reads "awake" even if
        none of the monitored fields happened to change between polls — the
        previous behaviour left such a car stuck on "likely_asleep" (reported
        by @SteveMSJ on #238).
        """
        if self._last_command_unreachable:
            return VEHICLE_REACHABILITY_UNREACHABLE
        if self.is_powered_on:
            return VEHICLE_REACHABILITY_AWAKE

        # Prefer the car's own reported timestamp; fall back to detected
        # activity if the response didn't carry one.
        reference = None
        status = self.data.get("status") if self.data else None
        status_time = getattr(status, "statusTime", None)
        if is_india_backend(getattr(self, "client", None)):
            status_time = getattr(getattr(status, "basicVehicleStatus", None), "measurement_time", None)
        if status_time is not None:
            try:
                reference = datetime.fromtimestamp(status_time, tz=timezone.utc)
            except (ValueError, OSError, OverflowError):
                reference = None
        if reference is None:
            reference = self.last_vehicle_activity

        if reference is not None:
            stale_for = datetime.now(timezone.utc) - reference
            if stale_for >= self.stale_data_threshold:
                return VEHICLE_REACHABILITY_LIKELY_ASLEEP
        return VEHICLE_REACHABILITY_AWAKE

    @property
    def data_freshness(self) -> str | None:
        """How current the data from the most recent poll was (#238).

        A separate axis from vehicle_reachability:
        - live:   the poll returned a status whose timestamp advanced (proof of
                  live contact with the car).
        - cached: the poll succeeded but SAIC served the same, unchanged status
                  (the car is asleep / not reporting fresh data).
        - failed: the poll errored (e.g. a transient "return code 4").

        None until the first poll cycle completes.
        """
        return self._last_poll_result

    @property
    def charging_data_applies(self) -> bool:
        """Whether this vehicle has a charging endpoint to poll at all.

        EV/PHEV only, and only where the backend provides charging data (MG
        India's platform has none -- #169). Gates both the fetch and the
        Charging Data Freshness entities, so they can't disagree.
        """
        return self.vehicle_type in ("BEV", "PHEV") and self.backend_supports(
            Feature.CHARGING_DATA
        )

    def _apply_counter_reset_guard(self, charging, now) -> None:
        """Hold the since-charge counters through a phantom reset (#262).

        Rewrites mileageSinceLastCharge / powerUsageSinceLastCharge /
        lastChargeEndingPower on the payload in place, before anything reads
        it, so the sensors, Efficiency Since Last Charge, trip stats and
        Last Charge Energy all see the same figures. The raw response is
        still in the client library's own debug log.

        Never raises: a guard problem must not cost a poll -- the payload is
        simply left as SAIC sent it.
        """
        try:
            rcs = getattr(charging, "rvsChargeStatus", None)
            cm = getattr(charging, "chrgMgmtData", None)
            if rcs is None:
                return
            soc_raw = getattr(cm, "bmsPackSOCDsp", None) if cm else None
            soc = (
                soc_raw * DATA_DECIMAL_CORRECTION_SOC
                if isinstance(soc_raw, (int, float)) and 0 <= soc_raw <= 1000
                else None
            )
            sts = getattr(cm, "bmsChrgSts", None) if cm else None
            plugged = bool(
                getattr(rcs, "chargingGunState", 0)
                or (sts not in (None, 0))
                or (cm and getattr(cm, "ccuOnbdChrgrPlugOn", 0))
                or (cm and getattr(cm, "ccuOffBdChrgrPlugOn", 0))
            )
            reading = {
                "km": getattr(rcs, "mileageSinceLastCharge", None),
                "kwh": getattr(rcs, "powerUsageSinceLastCharge", None),
                "ending": getattr(rcs, "lastChargeEndingPower", None),
                "start": getattr(rcs, "startTime", None),
                "end": getattr(rcs, "endTime", None),
                "soc": soc,
                "odo": getattr(rcs, "mileage", None),
                "plugged": plugged,
            }
            guard = self.counter_reset_guard
            was_odometer = guard.odometer_in_km
            india = (is_india_backend(getattr(self, "client", None))
                     and getattr(charging, "india", False) is True)
            if india:
                origins = compact_india_provenance(
                    getattr(guard, "india_provenance", None), kind="guard"
                ) or {}
                offsets_before = {"km": guard.offset_km, "kwh": guard.offset_kwh}
                held_before = guard.held_ending
            adjusted, event, persist = guard.process(now.isoformat(), reading)
            if india:
                raw_origins = {
                    key: compact_india_origin(india_field_provenance(rcs, field))
                    for field, key in (("mileageSinceLastCharge", "km"),
                                       ("powerUsageSinceLastCharge", "kwh"),
                                       ("lastChargeEndingPower", "ending"), ("mileage", "odo"))
                }
                # Offsets consume guard.last, including held wobble values
                # and substituted odometer deltas, with their original inputs.
                previous_last = origins.get("last", {})
                unknown = {"source": "unknown", "measurement_time": None}
                selected = dict(raw_origins)
                for key in guard.wobbled:
                    selected[key] = {**previous_last.get(key, unknown), "held": True}
                state = {"raw": raw_origins, "last": dict(selected)}
                for key, offset in (("km", guard.offset_km), ("kwh", guard.offset_kwh)):
                    if not offset:
                        state["offset_" + key] = {"source": "constant", "value": 0}
                        continue
                    offset_origin = origins.get("offset_" + key, {"source": "constant", "value": 0} if offsets_before[key] == 0 else unknown)
                    if offset != offsets_before[key]:
                        offset_origin = {
                            "source": "derived", "operation": "counter reset offset",
                            "value": offset,
                            "updated_at": now.timestamp(),
                            "reset_count": guard.ignored_count,
                            "inputs": {"previous_raw": previous_last.get(key, unknown)},
                        }
                    # The numeric guard already preserves the accumulated
                    # offset. Its provenance needs only the latest origin,
                    # not an ancestry tree containing every earlier reset.
                    offset_origin = compact_india_origin({**offset_origin, "value": offset})
                    state["offset_" + key] = offset_origin
                    selected[key] = {
                        "source": "derived", "operation": "raw counter + reset offset",
                        "measurement_time": state["last"][key].get("measurement_time"),
                        "inputs": {"raw": state["last"][key], "offset": offset_origin},
                    }
                if guard.held_ending is not None:
                    state["held_ending"] = (previous_last.get("ending", unknown) if held_before is None
                                            else origins.get("held_ending", unknown))
                    selected["ending"] = {**state["held_ending"], "held": True}
                baseline_origin = origins.get("baseline_odo", unknown)
                if adjusted.get("km_from_odometer"):
                    if guard._accepted_reset:
                        baseline_origin = raw_origins["odo"]
                elif adjusted.get("km") is not None and reading.get("odo"):
                    baseline_origin = {
                        "source": "derived", "operation": "odometer - since-charge distance",
                        "inputs": {"odometer": raw_origins["odo"], "distance": selected["km"]},
                    }
                state["baseline_odo"] = baseline_origin
                if adjusted.get("km_from_odometer"):
                    selected["km"] = {
                        "source": "derived", "operation": "odometer - charge baseline odometer",
                        "measurement_time": raw_origins["odo"].get("measurement_time"),
                        "inputs": {"odometer": raw_origins["odo"], "baseline": baseline_origin},
                    }
                    state["last"]["km"] = selected["km"]
                rcs.india_provenance = {
                    field: compact_india_origin(selected[key]) for field, key in (
                        ("mileageSinceLastCharge", "km"), ("powerUsageSinceLastCharge", "kwh"),
                        ("lastChargeEndingPower", "ending"))
                }
                guard.india_provenance = compact_india_provenance(state, kind="guard")
                # Original input clocks must survive guard restoration, but
                # unchanged metadata alone does not require another save.
                persist = persist or guard.india_provenance != origins

            if adjusted.get("km_from_odometer") and not was_odometer:
                # INFO when it's handled: an S9 PHEV owner reported the
                # WARNING as a fault (#468) when the figure shown was right.
                # Still a WARNING when there's no odometer at the last charge
                # to work it out from, as the figure shown is then a held one.
                no_figure = reading["km"] == SINCE_CHARGE_KM_NO_FIGURE
                LOGGER.log(
                    logging.INFO if adjusted["km"] is not None else logging.WARNING,
                    "VIN %s: SAIC is reporting %s (%s) as Mileage Since Last "
                    "Charge -- showing %s instead, worked out from the "
                    "odometer at the last charge (%s)",
                    self.vin,
                    "no figure" if no_figure else "the odometer",
                    reading["km"],
                    adjusted["km"] if adjusted["km"] is not None
                    else "the last value (no charge baseline yet)",
                    "#555" if no_figure else "#262",
                )
            elif was_odometer and not adjusted.get("km_from_odometer"):
                LOGGER.info(
                    "VIN %s: SAIC's Mileage Since Last Charge is sane again (%s)",
                    self.vin, reading["km"],
                )

            if event == "ignored":
                LOGGER.warning(
                    "VIN %s: since-charge counters reset without a charge "
                    "(no SOC rise, never plugged in, charge record start=%s) -- "
                    "ignoring it and holding the previous figures. Raw: "
                    "mileage %s, power usage %s, ending power %s -> shown: "
                    "%s, %s, %s (#262)",
                    self.vin, reading["start"], reading["km"], reading["kwh"],
                    reading["ending"], adjusted["km"], adjusted["kwh"],
                    adjusted["ending"],
                )
            elif event == "accepted":
                LOGGER.info(
                    "VIN %s: genuine charge detected -- since-charge counters "
                    "no longer held over the earlier phantom reset (#262)",
                    self.vin,
                )
            if getattr(guard, "wobbled", None):
                LOGGER.debug(
                    "VIN %s: since-charge %s dipped slightly (raw %s, %s) -- "
                    "keeping the previous figure (#436)",
                    self.vin, " and ".join(guard.wobbled), reading["km"],
                    reading["kwh"],
                )

            for field, key in (
                ("mileageSinceLastCharge", "km"),
                ("powerUsageSinceLastCharge", "kwh"),
                ("lastChargeEndingPower", "ending"),
            ):
                if adjusted[key] is not None and adjusted[key] != reading[key]:
                    setattr(rcs, field, adjusted[key])
            if adjusted.get("km_from_odometer") and adjusted["km"] is None:
                # SAIC sent the odometer or 65535 and there's no baseline to
                # work the real figure out from: pass nothing on (sensors hold
                # their last value) rather than showing it.
                rcs.mileageSinceLastCharge = None

            trip_stats = getattr(self, "trip_stats", None)
            if persist and trip_stats is not None:
                trip_stats.counter_reset_guard = guard.to_dict(india=india)
                self._schedule_trip_save()
        except Exception as err:  # noqa: BLE001 - must never cost a poll
            LOGGER.debug(
                "Counter reset guard skipped for VIN %s: %s",
                getattr(self, "vin", None),
                err,
            )

    def _note_cycle_failed_for_charging(self, err) -> None:
        """Mark charging data stale when a whole update cycle fails.

        The cycle never refreshed charging data, so the charging sensors are
        still showing the previous cycle's values -- stale, even though the
        charging endpoint itself wasn't the culprit. Skipped if this cycle
        already recorded a charging outcome (it failed *after* the fetch).

        Called last in the failure handler and never raises: this is
        diagnostic bookkeeping and must not be able to stop the #238
        fast-retry interval logic, or the re-raise, from running.
        """
        try:
            if self.charging_data_applies and not self._charging_outcome_recorded:
                self._record_charging_outcome(
                    datetime.now(timezone.utc), f"Update cycle failed: {err}"
                )
        except Exception as bookkeeping_err:  # pragma: no cover - defensive
            LOGGER.debug(
                "Charging freshness bookkeeping skipped for VIN %s: %s",
                getattr(self, "vin", None),
                bookkeeping_err,
            )

    def _record_charging_outcome(self, now, failure=None) -> None:
        """Record a charging fetch outcome, logging when freshness changes.

        ``failure`` is the reason when there was no charging data this cycle;
        leave it out for a success. One INFO line when charging data goes and
        one when it comes back, with how long it was gone (#445).
        """
        tracker = self.charging_freshness
        before_state, before_since = tracker.state, tracker.stale_since
        if failure is None:
            tracker.record_success(now)
        else:
            tracker.record_failure(now, failure)
        # Only a log line: never let it get in the way of the update.
        try:
            tz = getattr(local_now(), "tzinfo", None)
            message = charging_freshness_change(
                before_state, before_since, tracker, now,
                tz=tz if isinstance(tz, tzinfo) else None,
            )
        except Exception as err:  # pragma: no cover - defensive
            LOGGER.debug("Charging freshness log skipped: %s", err)
            message = None
        if message:
            LOGGER.info("Charging data for VIN %s: %s", self.vin, message)

    @property
    def charging_data_freshness(self) -> str | None:
        """How current the charging figures are (#262): live / stale /
        no_data, or None before the first attempt. A separate axis from
        data_freshness, which only reflects the vehicle-status poll."""
        return self.charging_freshness.state

    def record_command_error(self, source: str, error: Exception | str) -> None:
        """Record a generic command failure via the command-error Event entity.

        This is a lightweight, fire-and-forget complement to the existing
        LOGGER.error calls already present in every entity's except block —
        it does not replace logging, it adds a queryable Logbook entry so
        users without debug logging enabled can see command failures too.

        Safe to call even if the event entity hasn't loaded yet (no-op in
        that case) — never raises, so it can't break the calling command's
        own error handling.

        Args:
            source: short identifier of what failed, e.g.
                "climate.set_hvac_mode" or "switch.sunroof.turn_on".
            error: the exception or error message that occurred.
        """
        # A refusal (code 8) has its own notification and event, which say
        # what SAIC said. Every way of sending a command ends up here or
        # there, so they're handled alike whichever way it was sent.
        vin = getattr(self, "vin", "")
        hass = getattr(self, "hass", None)
        rejected = None
        if isinstance(error, VehicleNotLockedException) or is_vehicle_not_locked(error):
            rejected = self.notify_vehicle_not_locked
        elif isinstance(error, CommandsLimitReachedException) or is_request_rejected(error):
            rejected = self.notify_command_limit_reached
        if rejected is not None:
            if hass is not None:
                try:
                    hass.async_create_task(rejected(vin, source))
                except Exception as e:  # noqa: BLE001 - supplementary
                    LOGGER.debug("Could not raise the rejection notification: %s", e)
            return

        # Detect the "can't reach the car" return code (4) from any command
        # failure and flag reachability. All command errors flow through here,
        # so this single hook covers every entity without per-handler changes.
        if is_vehicle_unreachable(error):
            self.note_command_unreachable()

        if hass is not None:
            try:
                hass.async_create_task(self.notify_command_failure(source, error))
            except Exception as e:  # noqa: BLE001 - supplementary
                LOGGER.debug("Could not raise the command failure notification: %s", e)

        if self._command_error_event_entity is None:
            return
        try:
            self._command_error_event_entity.record_command_error(
                source, str(error)
            )
        except Exception as e:
            # The event entity is supplementary — never let a failure here
            # mask the original error or break the calling command.
            LOGGER.debug("Could not record command error event: %s", e)

    async def async_shutdown(self):
        """Release coordinator resources when the entry is unloaded.

        Note: the SAICMGAccountPoller is NOT stopped here.  It is managed by
        __init__.async_unload_entry, which stops the poller only when the last
        coordinator for that account is unloaded.
        """
        task = getattr(self, "_parked_lock_task", None)
        self._set_parked_lock_watch(False)
        if task is not None:
            with suppress(asyncio.CancelledError):
                await task
        for name in ("_charger_unsub", "_charger_stop_unsub", "_holiday_until_unsub"):
            unsub = getattr(self, name, None)
            if unsub is not None:
                unsub()
                setattr(self, name, None)
        if self._shutdown_refresh_task and not self._shutdown_refresh_task.done():
            self._shutdown_refresh_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._shutdown_refresh_task

        self._action_refresh_generation += 1

        if self._action_refresh_task and not self._action_refresh_task.done():
            self._action_refresh_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._action_refresh_task
        self._action_refresh_task = None

        if self._unsub_refresh:
            self._unsub_refresh()
            self._unsub_refresh = None

        for unsub in getattr(self, "_quiet_unsubs", []):
            unsub()
        self._quiet_unsubs = []

    def _schedule_refresh(self):
        """Schedule the next refresh and update listeners."""
        if self._unsub_refresh:
            self._unsub_refresh()
            self._unsub_refresh = None

        if self.update_interval and self.update_interval > timedelta(0):
            if not self._confirming_parked_lock() or self.next_update_time is None:
                self.next_update_time = utcnow() + self.update_interval
            self._unsub_refresh = async_track_point_in_utc_time(
                self.hass, self._handle_refresh_interval, self.next_update_time
            )
            LOGGER.debug(
                "Next update scheduled in %s.",
                self.update_interval,
            )
        else:
            self.next_update_time = None
            LOGGER.debug("Update interval is None or zero; no refresh scheduled.")

    async def _handle_refresh_interval(self, now):
        """Handle a scheduled refresh."""
        self._unsub_refresh = None
        self._scheduled_refresh = True
        try:
            await self.async_refresh()
        finally:
            self._scheduled_refresh = False

    def _car_asleep_single_attempt(self) -> bool:
        """Whether a failed 'can't reach the car' fetch should stop retrying.

        Only on a scheduled refresh, and only once the car is already flagged
        unreachable (UNREACHABLE_CONSECUTIVE_POLL_THRESHOLD failed polls in a
        row). A one-off code 4 mid-drive, a user refresh and an event-driven
        refresh all keep the full retries.
        """
        # At startup a car that isn't answering is asleep for all we know:
        # one attempt, so setup isn't held up by retries (#425).
        if getattr(self, "is_initial_setup", False):
            return True
        return self._scheduled_refresh and self._last_command_unreachable

    async def _fetch_with_retries(self, fetch_func, is_generic_func, data_name):
        """Fetch data with retries and handle generic responses.

        On a 401 (token expired/invalidated), re-login immediately and retry
        without waiting for the full RETRY_BACKOFF_FACTOR delay.  This handles
        the race where the message poller re-auths and invalidates the
        coordinator's token a fraction of a second before an event-driven
        refresh fires — previously this caused a 15-second delay and noisy
        ERROR log entries on every engine-start event for two-car accounts.
        """
        india = is_india_backend(getattr(self, "client", None))
        terminal = getattr(self, "_india_login_terminal", None) if india else None
        if terminal is not None:
            raise_india_login_error(terminal)
        retries = 0
        while retries < RETRY_LIMIT:
            self._note_refresh_step(data_name, retries + 1)
            try:
                data = await fetch_func()
                if data is None:
                    LOGGER.warning("%s returned None.", data_name.capitalize())
                    raise UpdateFailed(f"{data_name.capitalize()} is None.")
                if is_generic_func(data):
                    LOGGER.warning("Generic %s response received.", data_name)
                    raise GenericResponseException(f"Generic {data_name} response.")
                return data
            except (UpdateFailed, GenericResponseException, Exception) as e:
                if india and india_login_rejection(e) is not None:
                    self._india_login_terminal = e
                    raise_india_login_error(e)
                retries += 1

                # Return code 4 = "can't reach the car". Previously only failed
                # *commands* set the Reachability sensor to 'unreachable'; a
                # failed *status* poll (manual or scheduled refresh) left it
                # showing 'awake' for the whole retry window. Flag it as soon as
                # the car rejects the fetch so the sensor reflects reality
                # immediately (reported by @SteveMSJ, #238). Cleared again by a
                # fresh status response or a successful command.
                if is_vehicle_unreachable(e):
                    self.note_command_unreachable()
                    if self._car_asleep_single_attempt():
                        self._gave_up_car_asleep = True
                        LOGGER.info(
                            "VIN %s still isn't answering (likely asleep) — one "
                            "attempt per scheduled update until it does; %s not "
                            "retried",
                            self.vin,
                            data_name,
                        )
                        return None

                # 401 means our token was invalidated — re-login immediately
                # rather than waiting RETRY_BACKOFF_FACTOR seconds.  This is
                # the common case when the poller re-auths concurrently.
                if is_session_expired(e):
                    LOGGER.debug(
                        "401 on %s fetch for VIN %s — re-logging in before retry "
                        "(attempt %d/%d)",
                        data_name,
                        self.vin,
                        retries,
                        RETRY_LIMIT,
                    )
                    try:
                        await self.client.login()
                    except Exception as login_exc:
                        if india and india_login_rejection(login_exc) is not None:
                            self._india_login_terminal = login_exc
                            raise_india_login_error(login_exc)
                        LOGGER.warning(
                            "Re-login failed for VIN %s: %s", self.vin, login_exc
                        )
                    # No sleep — retry immediately after re-auth
                    continue

                delay = RETRY_BACKOFF_FACTOR
                LOGGER.warning(
                    "Error fetching %s: %s. Retrying in %s seconds... (Attempt %d/%d)",
                    data_name,
                    e,
                    delay,
                    retries,
                    RETRY_LIMIT,
                )
                await asyncio.sleep(delay)
        LOGGER.error("Failed to fetch %s after %d retries.", data_name, RETRY_LIMIT)
        return None

    def _is_generic_response_vehicle_info(self, vehicle_info):
        """Check if the vehicle info response is generic (placeholder if needed)."""
        return False  # Vehicle info doesn't have known generic responses

    def _is_generic_response_vehicle_status(self, status):
        """Check if the vehicle status response is generic.

        A response is considered generic (placeholder/incomplete) when:
        - All three of fuelRange, fuelRangeElec, and mileage are zero, OR
        - Temperature fields return the sentinel value (-40)

        Previously this method had an operator precedence bug where
        `or mileage <= 0` was evaluated independently of the `and` chain,
        causing any response with mileage=0 (legitimate during charging) to
        be incorrectly flagged as generic. Fixed by wrapping the all-zero
        condition in explicit parentheses.
        """
        if is_india_backend(getattr(self, "client", None)):
            return False
        try:
            if not hasattr(status, "basicVehicleStatus"):
                return False
            basic = status.basicVehicleStatus
            # All three placeholder fields are zero — classic deep-sleep response
            all_zero = (
                basic.fuelRange == GENERIC_RESPONSE_STATUS_THRESHOLD
                and basic.fuelRangeElec == GENERIC_RESPONSE_STATUS_THRESHOLD
                and basic.mileage == GENERIC_RESPONSE_STATUS_THRESHOLD
            )
            # Temperature sentinel values
            bad_temp = (
                basic.interiorTemperature == GENERIC_RESPONSE_TEMPERATURE
                or basic.exteriorTemperature == GENERIC_RESPONSE_TEMPERATURE
            )
            if all_zero or bad_temp:
                LOGGER.debug(
                    "Generic Vehicle Status Data: %s", basic
                )
                return True
            return False
        except Exception as e:
            LOGGER.error("Error. Generic Vehicle Status Data: %s", e)
            raise

    def _is_status_timestamp_valid(self, status) -> bool:
        """Sanity-check the statusTime field on a vehicle status response.

        The SAIC API occasionally returns a response with a bogus or stale
        statusTime — for example far in the past (a cached/stuck response)
        or in the future (clock skew on the backend). Trusting such a
        response could confuse the activity-detection and interval-adjustment
        logic, which relies on knowing how fresh the data actually is.

        Returns True if the timestamp looks sane (or is absent, since not
        all responses are guaranteed to include it), False if it should be
        treated as untrustworthy.
        """
        if getattr(status, "india", False) is True:
            return True
        status_time = getattr(status, "statusTime", None)
        if status_time is None:
            # Field not present on this response — nothing to validate against,
            # don't reject the response just because it's missing.
            return True

        try:
            status_dt = datetime.fromtimestamp(status_time, tz=timezone.utc)
        except (ValueError, OSError, OverflowError) as e:
            LOGGER.warning(
                "Vehicle status statusTime %s could not be parsed: %s — "
                "treating response as untrustworthy.",
                status_time,
                e,
            )
            return False

        now = datetime.now(timezone.utc)

        if status_dt > now + STATUS_TIMESTAMP_FUTURE_TOLERANCE:
            LOGGER.warning(
                "Vehicle status statusTime %s is %s in the future — "
                "treating response as untrustworthy.",
                status_dt,
                status_dt - now,
            )
            return False

        if status_dt < now - STATUS_TIMESTAMP_MAX_AGE:
            LOGGER.warning(
                "Vehicle status statusTime %s is %s old (older than the "
                "%s sanity limit) — treating response as untrustworthy.",
                status_dt,
                now - status_dt,
                STATUS_TIMESTAMP_MAX_AGE,
            )
            return False

        return True

    def _is_generic_response_charging(self, charging_info):
        """Check if the charging response is generic."""
        try:
            chrgMgmtData = getattr(charging_info, "chrgMgmtData", None)
            if chrgMgmtData:
                if (
                    chrgMgmtData.bmsPackSOCDsp is not None
                    and chrgMgmtData.bmsPackSOCDsp > GENERIC_RESPONSE_SOC_THRESHOLD
                ):
                    LOGGER.debug("Generic Charging Data: %s", chrgMgmtData)
                    return True
            return False
        except Exception as e:
            LOGGER.error("Error. Generic Charging Data: %s", e)
            raise

    def _determine_vehicle_type(self, vehicle_info):
        """Determine the type of vehicle based on its information."""
        vin_info = next((v for v in vehicle_info if v.vin == self.vin), None)
        is_electric = False
        is_combustion = False
        is_hybrid = False

        if not vin_info:
            LOGGER.error(f"No vehicle info found for VIN: {self.vin}")
            return "ICE"  # Default to ICE if unknown

        try:
            for config in vin_info.vehicleModelConfiguration:
                if config.itemCode == "EV":
                    if config.itemValue == "1":
                        is_electric = True
                    elif config.itemValue == "0":
                        is_combustion = True
                if config.itemCode == "BType":
                    if config.itemValue == "1":
                        is_electric = True
                    elif config.itemValue == "0":
                        is_combustion = True
                if config.itemCode == "ENERGY":
                    if config.itemValue == "1":
                        is_hybrid = True
        except Exception as e:
            LOGGER.error("Error determining vehicle type: %s", e)

        # Additional checks
        if (
            "electric" in vin_info.modelName.lower()
            or "ev" in vin_info.modelName.lower()
        ):
            is_electric = True
            is_combustion = False

        if "electric" in vin_info.series.lower() or "ev" in vin_info.series.lower():
            is_electric = True
            is_combustion = False

        if is_electric and not is_combustion:
            return "BEV"
        if is_electric and is_combustion and is_hybrid:
            return "PHEV"
        if is_hybrid and not is_electric:
            return "HEV"
        if not is_electric and is_combustion:
            return "ICE"

        return "ICE"

    def get_sensor_value(self, sensor_name):
        """Retrieve the value for specific sensors."""
        if sensor_name == "last_powered_on":
            return self.last_powered_on_time
        elif sensor_name == "last_powered_off":
            return self.last_powered_off_time
        elif sensor_name == "last_vehicle_activity":
            return self.last_vehicle_activity
        return None

    # ---- AC Temperature Handling ----
    def get_ac_temperature_idx(self, desired_temp: int) -> int:
        """Calculate the temperature index for the SAIC climate control API.

        If the vehicle profile provides a temp_index_map (an explicit
        {temperature: index} lookup), that takes priority — some models (e.g.
        the MGS6 EV / MIS3E) have a non-linear mapping with special values at
        the extremes that no simple formula reproduces. The map was built from
        decrypted iSmart app traffic.

        Otherwise the index is computed from a linear formula, with direction
        set by self.temp_idx_inverted (from VEHICLE_PROFILES):

        Standard (temp_idx_inverted=False) — e.g. MG4, default/unknown models:
            temperature_idx = temp_offset + (desired_temp - min_temp)
            Low temp -> low index, high temp -> high index.

        Inverted (temp_idx_inverted=True):
            temperature_idx = max_idx - (desired_temp - min_temp)
            Low temp -> high index.
        """
        desired_temp = int(max(self.min_temp, min(self.max_temp, desired_temp)))

        # Prefer an explicit lookup map if the profile defines one.
        if self.temp_index_map:
            if desired_temp in self.temp_index_map:
                idx = self.temp_index_map[desired_temp]
            else:
                # Nearest available temperature in the map (defensive; the map
                # should cover the whole min..max range).
                nearest = min(
                    self.temp_index_map.keys(), key=lambda t: abs(t - desired_temp)
                )
                idx = self.temp_index_map[nearest]
            LOGGER.debug(
                "Temperature index (map): %s for desired_temp: %s°C", idx, desired_temp
            )
            return idx

        if self.temp_idx_inverted:
            max_idx = self.temp_offset + (self.max_temp - self.min_temp)
            temperature_idx = max_idx - (desired_temp - self.min_temp)
        else:
            temperature_idx = self.temp_offset + (desired_temp - self.min_temp)
        LOGGER.debug(
            f"Calculated temperature index: {temperature_idx} for desired_temp: {desired_temp}°C"
        )
        return temperature_idx


class GenericResponseException(Exception):
    """Exception raised when a generic response is received."""
