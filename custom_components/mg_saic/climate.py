# File: climate.py

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
import time
from homeassistant.components.climate.const import (
    FAN_LOW,
    FAN_MEDIUM,
    FAN_HIGH,
)
from homeassistant.const import (
    UnitOfTemperature,
    ATTR_TEMPERATURE,
)
import homeassistant.const as ha_const
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .logic import status_for_controls
from .api import CommandsLimitReachedException, VehicleNotLockedException
from .const import (
    CLIMATE_STATUS_LOCAL_CONTROL,
    DOMAIN,
    FRONT_DEFROST_TEMP_C,
    LOGGER,
)
from .backends import Feature, backend_supports
from .errors import is_india_backend, raise_india_command_error
from .utils import create_device_info
from .naming import use_translated_name

# Home Assistant 2026.11 renamed the climate temperature properties with a
# native_ prefix (temperature_unit -> native_temperature_unit, and the same for
# current_temperature and target_temperature). Versions before 2026.11 only
# know the old names; 2026.11 and later still accept them until 2027.11 but log
# a deprecation warning. We support Home Assistant from 2025.12, so the climate
# entity hands its temperatures over under whichever names this version uses
# (see the end of SAICMGClimateEntity). Once the minimum Home Assistant version
# is 2026.11 or later, drop this and keep only the native_ names.
NATIVE_TEMPERATURE_NAMES = (
    getattr(ha_const, "MAJOR_VERSION", 0),
    getattr(ha_const, "MINOR_VERSION", 0),
) >= (2026, 11)

# Preset names used by the "mode_select" climate scheme (e.g. IS31P / MG S9 PHEV).
# These are exposed as HA preset_modes for modes that don't map cleanly onto a
# standard HVACMode — a fast strong-fan cool-down, and windscreen defrost.
PRESET_NONE = "none"
# Preset VALUES are snake_case because Home Assistant requires it for icon
# and text translation of state attributes -- the frontend looks the value
# up verbatim as a translation key, with no normalisation step, so a value
# like "Front Windscreen" can never resolve to an icon or a translated
# label (#380). The user-facing text is restored by translations/*.json,
# which maps each of these back to the iSmart app's own wording ("LOW",
# "Front Windscreen", ...) -- so the UI reads exactly as it did before,
# while automations now use the snake_case value.
PRESET_LOW = "low"
PRESET_HIGH = "high"
PRESET_FRONT_WINDSCREEN = "front_windscreen"
PRESET_REAR_WINDSCREEN = "rear_windscreen"


# How long (seconds) to keep showing a locally-set HVAC mode after we send a
# command, while the car catches up and starts reporting the matching status.
# During this window a remoteClimateStatus of 0 is treated as "car hasn't
# responded yet" rather than "climate is off", to avoid the UI flickering back
# to Off immediately after the user turns the AC on. Once the window expires, a
# reported 0 is trusted as genuinely Off — this prevents the entity getting
# stuck on Cool when the car's climate stops via a path other than our command
# (e.g. the driver powering the car on, issue #204).
COMMAND_SYNC_GRACE_SECONDS = 90
# After the car accepts a stop, show Off for up to this long while the status
# HA holds still says the climate is running. Covers the refresh that follows
# a stop (after_action_delay, plus the fetch); short, so a session started
# from the app soon afterwards is not hidden for long.
STOP_SYNC_GRACE_SECONDS = 45


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the MG SAIC climate entity."""
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]
    client = hass.data[DOMAIN][entry.entry_id]

    if not coordinator.data.get("info"):
        LOGGER.error("Vehicle info is not available. Climate cannot be set up.")
        return

    vin_info = coordinator.vin_info
    vin = vin_info.vin

    climate_entity = SAICMGClimateEntity(coordinator, client, entry, vin_info, vin)
    async_add_entities([climate_entity])



def _build_preset_modes(coordinator, client):
    """Presets offered for a vehicle, gated on what it can actually do.

    LOW and HIGH mirror the iSmart app's one-tap coldest/warmest buttons and
    are offered on every car, because every car can reach both ends of its own
    temperature range even when it has no dedicated max mode -- where a
    dedicated mode exists it is used, otherwise the range end is sent instead
    (see async_set_preset_mode).

    The windscreen presets are gated: they need a real command behind them.
    Front Windscreen needs a defrost status in the profile; Rear Windscreen
    needs the backend to support the separate rear-window heat command, which
    is a different API call rather than a climate mode.
    """
    presets = [PRESET_NONE, PRESET_LOW]
    # HIGH is only meaningful where the car can actually heat. Cars with no
    # heat capability at all would otherwise show a warm preset that silently
    # does nothing.
    if coordinator.climate_status_heat or coordinator.cool_uses_start_ac:
        presets.append(PRESET_HIGH)
    if coordinator.climate_status_defrost:
        presets.append(PRESET_FRONT_WINDSCREEN)
    if backend_supports(client, Feature.REAR_WINDOW_HEAT):
        presets.append(PRESET_REAR_WINDSCREEN)
    return presets


class SAICMGClimateEntity(CoordinatorEntity, ClimateEntity):
    """Representation of the vehicle's climate control.

    Two control schemes are supported, selected per-model via the vehicle
    profile (coordinator.climate_control_scheme):

    * "fan_speed" (default): the classic behaviour. HA exposes a Low/Med/High
      fan slider plus Off/Cool/Fan-only HVAC modes. The chosen fan value is
      sent with each AC command. Used by MG4, MGS5, Cyberster, HS PHEV, and any
      unprofiled model.

    * "mode_select": for cars where the API's "fan_speed" byte is actually a
      climate MODE selector, not a linear fan speed (confirmed on IS31P / MG
      S9 PHEV — see const.py). HA instead exposes Off/Fan-only/Cool/Heat HVAC
      modes plus "Max Cool" and "Defrost" presets, and no fan slider. Each maps
      to a fixed mode integer; the car manages its own fan.
    """

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the climate entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info

        self._series = vin_info.series
        self._scheme = coordinator.climate_control_scheme

        # The "climate" translation key names the entity (#535) and gives the
        # LOW/HIGH/defrost presets an icon each in icons.json, instead of
        # plain dots on cards like Tile, which need an icon per preset_mode
        # value to render one at all (#380, @joaommarques).
        use_translated_name(self, "Climate", key="climate")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_climate"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Common initial state
        self._attr_min_temp = self.min_temp
        self._attr_max_temp = self.max_temp
        # target_temperature is shared with the Climate Target Temperature
        # number entity through the coordinator (see the target_temperature
        # property below), so both stay in sync. It is display-only and never
        # sends a command on its own.
        self._attr_hvac_mode = HVACMode.OFF
        # Monotonic timestamp of the last climate command we sent, used to
        # bound the "preserve local state on status 0" grace window (see
        # hvac_mode). 0.0 means "no command sent this session".
        self._last_command_ts = 0.0
        # Monotonic timestamp of the last stop the car accepted (see
        # _stop_pending). 0.0 means none is pending.
        self._off_sent_ts = 0.0

        if is_india_backend(client):
            self._attr_supported_features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
            self._attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT_COOL]
            self._attr_preset_modes = []
            self._attr_preset_mode = None
            self._attr_fan_modes = None
            self._attr_fan_mode = None
        elif self._scheme == "mode_select":
            # Mode-select cars: no fan slider. Heat and the Defrost preset are
            # only offered when the profile actually defines them. Some variants
            # (e.g. the MG4 EV URBAN, series AH4EM — see #243) have no heat mode
            # at all; offering an HVAC mode the car can't perform is misleading
            # and sending it does nothing useful.
            hvac_modes = [HVACMode.OFF, HVACMode.HEAT_COOL, HVACMode.FAN_ONLY, HVACMode.COOL]
            if coordinator.climate_status_heat:
                hvac_modes.append(HVACMode.HEAT)
            self._attr_hvac_modes = hvac_modes
            self._attr_preset_modes = _build_preset_modes(coordinator, client)
            self._attr_preset_mode = PRESET_NONE

            self._attr_supported_features = (
                ClimateEntityFeature.TARGET_TEMPERATURE
                | ClimateEntityFeature.PRESET_MODE
                | ClimateEntityFeature.TURN_ON
                | ClimateEntityFeature.TURN_OFF
            )
            self._attr_fan_modes = None
            self._attr_fan_mode = None
        elif coordinator.cool_uses_start_ac:
            # Cars that only honour the simple start_ac command (e.g. the MG3
            # Hybrid, series ZP22 — see #258). control_climate (with a fan byte)
            # is silently ignored, and there is no mode byte — start_ac just
            # drives the cabin to a target temperature, heating or cooling as
            # needed. So we expose Cool and Heat as the two ends of the range:
            # Cool = coldest (min temp), Heat = hottest (max temp), each a single
            # tap that also moves the setpoint. No fan slider, no Fan Only, no
            # Defrost (all of those need control_climate, which the car ignores).
            self._attr_supported_features = (
                ClimateEntityFeature.TARGET_TEMPERATURE
                | ClimateEntityFeature.TURN_ON
                | ClimateEntityFeature.TURN_OFF
            )
            self._attr_hvac_modes = [
                HVACMode.OFF,
                HVACMode.HEAT_COOL,
                HVACMode.COOL,
                HVACMode.HEAT,
            ]
            self._attr_supported_features |= ClimateEntityFeature.PRESET_MODE
            self._attr_preset_modes = _build_preset_modes(coordinator, client)
            self._attr_preset_mode = PRESET_NONE
            self._attr_fan_modes = None
            self._attr_fan_mode = None
        elif coordinator.climate_fan_auto is not None:
            # Cars with no remote fan control (e.g. MG HS PHEV / AS33P — #262).
            # Same control_climate cooling path as the classic scheme, but with
            # no fan slider: a fixed AUTO fan value is always sent. Fan Only maps
            # to the car's separate AC-Airflow ventilation command when the
            # profile sets climate_fan_only_airflow.
            self._attr_supported_features = (
                ClimateEntityFeature.TARGET_TEMPERATURE
                | ClimateEntityFeature.TURN_ON
                | ClimateEntityFeature.TURN_OFF
            )
            self._attr_hvac_modes = [
                HVACMode.OFF,
                HVACMode.HEAT_COOL,
                HVACMode.COOL,
                HVACMode.FAN_ONLY,
            ]
            if coordinator.climate_status_heat:
                self._attr_hvac_modes.append(HVACMode.HEAT)
            self._attr_supported_features |= ClimateEntityFeature.PRESET_MODE
            self._attr_preset_modes = _build_preset_modes(coordinator, client)
            self._attr_preset_mode = PRESET_NONE
            self._attr_fan_modes = None
            self._attr_fan_mode = None
        else:
            self._attr_supported_features = (
                ClimateEntityFeature.TARGET_TEMPERATURE
                | ClimateEntityFeature.FAN_MODE
                | ClimateEntityFeature.TURN_ON
                | ClimateEntityFeature.TURN_OFF
            )
            self._attr_hvac_modes = [
                HVACMode.OFF,
                HVACMode.HEAT_COOL,
                HVACMode.COOL,
                HVACMode.FAN_ONLY,
            ]
            # Some fan-speed cars also have a heater (e.g. the MG4's PTC
            # resistive heater — #173). Only offer Heat when the profile defines
            # a heat status, so cars without confirmed heating don't show a mode
            # that does nothing.
            if coordinator.climate_status_heat:
                self._attr_hvac_modes.append(HVACMode.HEAT)
            self._attr_supported_features |= ClimateEntityFeature.PRESET_MODE
            self._attr_preset_modes = _build_preset_modes(coordinator, client)
            self._attr_preset_mode = PRESET_NONE
            self._attr_fan_modes = [FAN_LOW, FAN_MEDIUM, FAN_HIGH]
            self._attr_fan_mode = FAN_MEDIUM

    @property
    def target_temperature_step(self) -> float:
        """Return the supported step of target temperature."""
        return 1.0

    @property
    def min_temp(self) -> float:
        """Return the minimum temperature."""
        return self.coordinator.min_temp

    @property
    def max_temp(self) -> float:
        """Return the maximum temperature."""
        return self.coordinator.max_temp

    def get_temp_offset(self):
        """Return the temperature offset."""
        return self.coordinator.temp_offset

    def _cabin_temperature(self):
        """The interior temperature, for the climate entity's current temperature.

        Handed to Home Assistant as native_current_temperature or
        current_temperature, depending on its version (end of the class).
        """
        status = status_for_controls(self.coordinator)
        if status:
            interior_temp = getattr(
                status.basicVehicleStatus, "interiorTemperature", None
            )
            if interior_temp is not None and interior_temp != -128:
                return interior_temp
        return None

    def _current_climate_status(self):
        """Return the car's current remoteClimateStatus, or None if unavailable."""
        status = status_for_controls(self.coordinator)
        if status and status.basicVehicleStatus:
            return getattr(status.basicVehicleStatus, "remoteClimateStatus", 0)
        return None

    def _stop_pending(self) -> bool:
        """True while a stop the car has accepted isn't in HA's status yet.

        The mode shown comes from the last status HA fetched. After a stop
        that status still says "running" until the next refresh, so the card
        kept showing the old mode. On 2026-10-03 it showed Heat/Cool for 22
        seconds after the car had switched off, and a second, needless stop
        was sent. While this is True the entity reports Off.

        Ends as soon as a status says off, when HA sends a start, or after
        STOP_SYNC_GRACE_SECONDS.
        """
        if self._off_sent_ts <= 0.0:
            return False
        if (
            self._last_command_ts > 0.0
            or time.monotonic() - self._off_sent_ts >= STOP_SYNC_GRACE_SECONDS
            or self._current_climate_status() in (0, None)
        ):
            self._off_sent_ts = 0.0
            return False
        return True

    @property
    def hvac_mode(self):
        """Return the current HVAC mode, derived from the car's reported status.

        The car echoes its active climate mode back via remoteClimateStatus.
        We map that to an HVAC mode using the per-model reverse maps in the
        coordinator (climate_status_cool / _fan_only / _heat / _defrost).

        When the car reports 0 (off) but we've just issued a command, we keep
        the local state briefly so the UI doesn't flicker back to Off before
        the car confirms. Any other unrecognised/inactive status resolves to
        Off, so the entity never gets stuck showing an active mode after the
        car shuts its climate off on its own (issue #204).
        """
        if is_india_backend(getattr(self, "_client", None)):
            status = self._current_climate_status()
            if self._stop_pending():
                return HVACMode.OFF
            if status is None:
                return None
            return HVACMode.HEAT_COOL if status == 2 else HVACMode.OFF

        # Climate running under the driver's own local control (status 6).
        # Reported on every car, before any scheme-specific handling: the car
        # IS running, and saying "Off" while the driver has the heater going is
        # simply wrong. HA has no "on, direction unknown" mode, and HEAT_COOL
        # is the honest fit -- it means "the system is on and managing the
        # cabin", which is exactly what is happening. Previously this fell
        # through to the unrecognised-status branch and reported Off (a
        # deliberate 1.2.0 choice, revisited here: the separate Climate Mode
        # sensor still reports "on_local" for anyone who needs the distinction).
        if self._current_climate_status() == CLIMATE_STATUS_LOCAL_CONTROL:
            self._attr_hvac_mode = HVACMode.HEAT_COOL
            return HVACMode.HEAT_COOL

        # The car has accepted a stop that the status doesn't show yet.
        if self._stop_pending():
            return HVACMode.OFF

        c = self.coordinator
        climate_status = self._current_climate_status()

        # Genuinely simple-AC-only cars (start_ac only, no mode byte at all,
        # e.g. the MG3 Hybrid): the car reports one ambiguous status
        # regardless of heating or cooling, with no other distinguishable
        # modes at all -- trust the mode we last asked for while the car
        # reports it is running, and Off when it reports off.
        #
        # This must NEVER apply to mode_select cars that also set
        # cool_uses_start_ac purely for the shared-byte disambiguation below
        # (AH4EM/MIS3E/EP21/P12L) -- those DO have other distinguishable
        # statuses (fan-only/max-cool/defrost/a dedicated max-heat) that this
        # shortcut would silently ignore, always collapsing everything to
        # whatever Cool/Heat was last requested. It also had no grace window
        # for a status still reading 0 right after a command was sent (unlike
        # the equivalent branch below), which reset _attr_hvac_mode to Off on
        # the very next poll -- so by the time the car's status actually
        # caught up, there was nothing reliable left to report (#380: this is
        # what let a Cool request start showing as Heat a few seconds in).
        if c.cool_uses_start_ac and self._scheme != "mode_select":
            if climate_status == 0:
                self._attr_hvac_mode = HVACMode.OFF
                return HVACMode.OFF
            if climate_status is None:
                return self._attr_hvac_mode or HVACMode.OFF
            if self._attr_hvac_mode in (HVACMode.COOL, HVACMode.HEAT, HVACMode.HEAT_COOL):
                return self._attr_hvac_mode
            return HVACMode.COOL

        if climate_status is not None:
            # Classic fan_speed cars (#495, @kimkha's MG4 / EH32): the car
            # reports the fan byte HA sent as its status. Cool at medium fan
            # sends 2, the same byte as the PTC heater's status (#173), so the
            # entity flipped to Heat ~6 s after Cool while the cabin cooled.
            # A status equal to the byte HA just sent means what HA asked for.
            # Anything else -- an app start, a different byte, no request this
            # session -- falls through to the status sets as before.
            requested = {
                "cool": HVACMode.COOL,
                "heat": HVACMode.HEAT,
                "heat_cool": HVACMode.HEAT_COOL,
            }.get(c.requested_hvac_mode)
            if (
                requested is not None
                and getattr(c, "requested_climate_byte", None) is not None
                and climate_status == c.requested_climate_byte
            ):
                self._attr_hvac_mode = requested
                return requested
            # Ambiguous shared mode on mode_select cars (Cool and Heat use
            # the identical wire byte, e.g. AH4EM/MIS3E/EP21/P12L): the
            # status value alone can't say which is running. Disambiguate
            # using coordinator.requested_hvac_mode -- set only by an
            # explicit command (_send_climate_command), never touched by
            # reading this property, so it can't drift the way this
            # entity's own _attr_hvac_mode could (#380).
            #
            # AC On (HEAT_COOL) shares this exact same status code and must
            # be disambiguated the same way -- omitting it here silently
            # collapsed a genuine "AC On" selection back to Cool the moment
            # the car's status caught up, since nothing distinguished
            # "never explicitly cool/heat" from "explicitly heat_cool".
            if (
                c.cool_uses_start_ac
                and c.climate_mode_cool == c.climate_mode_heat
                and climate_status == c.climate_mode_cool
            ):
                # Not requested by HA this session (e.g. started from the
                # app): the car is working towards a set temperature, but
                # nothing says which way -- so say that (Heat/Cool), rather
                # than guess Cool or reuse a request from an earlier session.
                mode = {
                    "heat": HVACMode.HEAT,
                    "cool": HVACMode.COOL,
                    "heat_cool": HVACMode.HEAT_COOL,
                }.get(c.requested_hvac_mode, HVACMode.HEAT_COOL)
                self._attr_hvac_mode = mode
                return mode
            if climate_status in c.climate_status_heat:
                self._attr_hvac_mode = HVACMode.HEAT
                return HVACMode.HEAT
            if climate_status in c.climate_status_cool:
                self._attr_hvac_mode = HVACMode.COOL
                return HVACMode.COOL
            if climate_status in c.climate_status_defrost:
                # Defrost is a preset layered on top of an active (cooling)
                # system; report COOL as the base HVAC mode.
                self._attr_hvac_mode = HVACMode.COOL
                return HVACMode.COOL
            if climate_status in c.climate_status_fan_only:
                self._attr_hvac_mode = HVACMode.FAN_ONLY
                return HVACMode.FAN_ONLY
            if climate_status == 0:
                # Car reports Off. Normally trust it — but briefly preserve a
                # locally-set active mode if we've *just* sent a command and the
                # car hasn't caught up yet, so the UI doesn't flicker to Off the
                # instant the user turns the AC on.
                #
                # Crucially this grace window is time-bounded: once it expires,
                # a reported 0 is always trusted as genuinely Off. Without the
                # time bound, the entity would stay stuck on Cool forever if the
                # car's climate stopped via any path other than our own command
                # (e.g. the driver powering the car on — issue #204).
                if self._attr_hvac_mode in (HVACMode.OFF, None):
                    return HVACMode.OFF
                within_grace = (
                    self._last_command_ts > 0.0
                    and (time.monotonic() - self._last_command_ts)
                    < COMMAND_SYNC_GRACE_SECONDS
                )
                if within_grace:
                    return self._attr_hvac_mode
                # Grace window expired — trust the car. Climate is off.
                self._attr_hvac_mode = HVACMode.OFF
                if self._scheme == "mode_select":
                    self._attr_preset_mode = PRESET_NONE
                return HVACMode.OFF
            # Unrecognised/inactive status → Off (do not preserve stale state).
            self._attr_hvac_mode = HVACMode.OFF
            return HVACMode.OFF

        # No API data — fall back to last known local state.
        return self._attr_hvac_mode if self._attr_hvac_mode is not None else HVACMode.OFF

    @property
    def preset_mode(self):
        """Return the active preset (mode_select scheme only).

        Derived from the car's reported status where the status is
        unambiguous. LOW and HIGH are deliberately NOT inferred from status:
        on most cars they send an ordinary mode with the temperature pinned to
        one end of the range, which is indistinguishable from the user having
        set that temperature themselves. Reporting them back from status would
        therefore claim a preset the user never chose, so the locally-tracked
        value stands until the car reports something that contradicts it.
        """
        if self._stop_pending():
            return PRESET_NONE
        climate_status = self._current_climate_status()
        if climate_status is not None:
            if climate_status in self.coordinator.climate_status_defrost:
                self._attr_preset_mode = PRESET_FRONT_WINDSCREEN
                return PRESET_FRONT_WINDSCREEN
            if climate_status == 0:
                # Climate off -- no preset can be active. Except just after a
                # command: the car's status lags, and without the same grace
                # window hvac_mode uses, a successful HIGH was wiped to NONE by
                # the pre-command "off" within a second -- and nothing ever
                # set it back (2026-09-24, 07:08:47 and 20:46:45).
                within_grace = (
                    self._last_command_ts > 0.0
                    and (time.monotonic() - self._last_command_ts)
                    < COMMAND_SYNC_GRACE_SECONDS
                )
                if within_grace and self._attr_preset_mode not in (None, PRESET_NONE):
                    return self._attr_preset_mode
                self._attr_preset_mode = PRESET_NONE
                return PRESET_NONE
        return self._attr_preset_mode or PRESET_NONE

    def _temperature_idx(self):
        """Return the API temperature index for the current target temp."""
        temp_clamped = int(
            max(self.min_temp, min(self.max_temp, round(self.coordinator.requested_target_temp)))
        )
        return self.coordinator.get_ac_temperature_idx(temp_clamped)

    async def _send_climate_command(
        self,
        mode_value: int,
        hvac_mode,
        preset=PRESET_NONE,
        temperature_override: int | None = None,
        ac_on: bool = True,
    ):
        """Send a climate command using a raw mode/fan integer, update state,
        and schedule the post-action refresh. Shared by both schemes.

        temperature_override forces a specific temperature (°C) instead of the
        user's target temperature — used by front defrost, which the iSmart app
        always sends at a fixed 22°C regardless of the AC temperature setting
        (confirmed by decrypted capture: slider at 26°C still sent paramId
        20=8, i.e. 22°C). The user's target temperature is deliberately NOT
        changed by this: the app keeps displaying the user's own setting too,
        and overwriting it would lose their preference when defrost auto-cancels
        after ~10 minutes.

        ac_on defaults to True (correct for every mode_select command, and for
        Cool on a classic fan_speed car). Classic-scheme Heat is the one
        exception -- PTC resistive heating only engages with the compressor
        OFF (confirmed decrypted traffic, #173) -- so the HIGH preset on a
        classic fan_speed car passes ac_on=False to match (#380).
        """
        if preset == PRESET_NONE and self.coordinator.pre_preset_target_temp is not None:
            # Leaving a preset that overrode the setpoint (LOW/HIGH): restore
            # whatever was active before it, rather than silently carrying the
            # preset's extreme value into this command (#374). Covers every
            # plain-mode entry point uniformly, since Cool/Heat/Fan-only/AC On
            # all call this with the default preset=PRESET_NONE, as does
            # explicitly clearing the preset back to PRESET_NONE.
            self.coordinator.requested_target_temp = (
                self.coordinator.pre_preset_target_temp
            )
            self.coordinator.pre_preset_target_temp = None

        if temperature_override is not None:
            temperature_idx = self.coordinator.get_ac_temperature_idx(
                temperature_override
            )
        else:
            temperature_idx = self._temperature_idx()

        await self._client.start_climate(
            self._vin,
            temperature_idx=temperature_idx,
            fan_speed=mode_value,
            ac_on=ac_on,
        )
        self._last_command_ts = time.monotonic()
        self._attr_hvac_mode = hvac_mode
        # Mirrored onto the coordinator (not just this entity) so the
        # separate Climate Mode sensor can resolve the same ambiguity this
        # entity already handles via cool_uses_start_ac -- see
        # climate_mode_from_status, which needs this for mode_select cars
        # where one status code covers both Cool and Heat (#336).
        #
        # HEAT_COOL ("AC On") is included here too -- it shares the exact
        # same ambiguous status code as Cool/Heat on these cars, but was
        # excluded until this fix. Selecting AC On correctly showed
        # heat_cool immediately, then silently flipped to Cool once the
        # car's status caught up, because there was nothing recorded to
        # disambiguate it as anything other than the Cool/Heat default. The
        # sensor's own resolution (climate_mode_from_status) already
        # recognises this value too (fixed alongside, see coordinator.py).
        # Classic fan_speed cars report this byte back as their status (#495).
        # Not for front defrost, whose own status (5) must keep reading as
        # defrost, and never for mode_select cars, whose bytes are modes.
        self.coordinator.requested_climate_byte = (
            mode_value
            if self._scheme != "mode_select"
            and preset != PRESET_FRONT_WINDSCREEN
            and hvac_mode in (HVACMode.COOL, HVACMode.HEAT, HVACMode.HEAT_COOL)
            else None
        )
        if hvac_mode in (HVACMode.COOL, HVACMode.HEAT, HVACMode.HEAT_COOL):
            self.coordinator.requested_hvac_mode = {
                HVACMode.COOL: "cool",
                HVACMode.HEAT: "heat",
                HVACMode.HEAT_COOL: "heat_cool",
            }[hvac_mode]
        if self._scheme == "mode_select":
            self._attr_preset_mode = preset
        self.async_write_ha_state()
        await self.coordinator.schedule_action_refresh(
            self._vin,
            self.coordinator.after_action_delay,
            self.coordinator.ac_long_interval,
        )

    async def async_set_hvac_mode(self, hvac_mode):
        """Set the HVAC mode."""
        try:
            if is_india_backend(getattr(self, "_client", None)):
                if hvac_mode not in (HVACMode.OFF, HVACMode.HEAT_COOL):
                    raise ValueError("India climate supports On and Off only")
                if hvac_mode == HVACMode.OFF:
                    await self._client.stop_ac(self._vin)
                    self._off_sent_ts = time.monotonic()
                    self._last_command_ts = 0.0
                else:
                    await self._client.start_ac(self._vin)
                    self._last_command_ts = time.monotonic()
                    self._off_sent_ts = 0.0
                self._attr_hvac_mode = hvac_mode
                self.async_write_ha_state()
                await self.coordinator.schedule_action_refresh(
                    self._vin, self.coordinator.after_action_delay, self.coordinator.ac_long_interval,
                )
                return
            if hvac_mode == HVACMode.OFF:
                await self._client.stop_ac(self._vin)
                # Off is a definite state — clear the grace window so any
                # subsequent status 0 from the car is trusted immediately.
                self._last_command_ts = 0.0
                # ...and show Off now, although the status HA holds still
                # says running (see _stop_pending).
                self._off_sent_ts = time.monotonic()
                self._attr_hvac_mode = HVACMode.OFF
                if self._scheme == "mode_select":
                    self._attr_preset_mode = PRESET_NONE
                self.async_write_ha_state()
                # Fetch the car's status soon, so everything else that reads
                # it (the Climate Mode sensor, HVAC Status, the A/C switch)
                # catches up too. Only the power button used to do this;
                # choosing Off from the mode list did not.
                await self.coordinator.schedule_action_refresh(
                    self._vin,
                    self.coordinator.after_action_delay,
                    self.coordinator.ac_long_interval,
                )
                return

            # Every mode below sends a remote command, which the car rejects
            # outright while the driver has local control of the climate.
            # SAIC's rejection is a generic "instruction failed", so without
            # this the user is told nothing useful and a command is wasted
            # from the vehicle's limited allowance (#336).
            if self.coordinator.is_climate_under_local_control():
                await self.coordinator.notify_climate_local_control(
                    self._vin, "climate.set_hvac_mode"
                )
                return

            if self._scheme == "mode_select":
                await self._set_hvac_mode_select(hvac_mode)
            else:
                await self._set_hvac_fan_speed(hvac_mode)

        except CommandsLimitReachedException as err:
            await self.coordinator.notify_command_limit_reached(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except VehicleNotLockedException as err:
            await self.coordinator.notify_vehicle_not_locked(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except Exception as e:
            LOGGER.error("Error setting HVAC mode for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error setting HVAC mode", e)
            raise_india_command_error(getattr(self, "_client", None), e)

    async def _set_hvac_mode_select(self, hvac_mode):
        """Handle HVAC mode changes for the mode_select scheme."""
        c = self.coordinator
        # The AC flag for the ordinary temperature-following commands. On by
        # default (what was always sent); off where a capture shows the car's
        # own app sends it off (MGS6 -- see climate_ac_flag in const.py).
        # Fan Only and the presets are not affected.
        ac_on = getattr(c, "climate_ac_flag", True)
        if hvac_mode == HVACMode.COOL:
            await self._send_climate_command(
                c.climate_mode_cool, HVACMode.COOL, ac_on=ac_on
            )
        elif hvac_mode == HVACMode.HEAT:
            await self._send_climate_command(
                c.climate_mode_heat, HVACMode.HEAT, ac_on=ac_on
            )
        elif hvac_mode == HVACMode.HEAT_COOL:
            # "AC On": run the climate at whatever target temperature is
            # currently set, letting the car decide heat or cool -- the same
            # thing the iSmart app's AC On button does. Since moving the
            # temperature slider deliberately does NOT send a command on its
            # own, this is how a chosen temperature reaches the car.
            # climate_mode_cool is the genuinely correct byte on this
            # scheme (unlike the classic fan_speed scheme below, where it's
            # a mode_select-only concept -- see _set_hvac_fan_speed).
            await self._send_climate_command(
                c.climate_mode_cool, HVACMode.HEAT_COOL, ac_on=ac_on
            )
        elif hvac_mode == HVACMode.FAN_ONLY:
            await self._send_climate_command(c.climate_mode_fan_only, HVACMode.FAN_ONLY)
        else:
            LOGGER.warning("Unsupported HVAC mode for mode_select: %s", hvac_mode)

    async def _set_hvac_fan_speed(self, hvac_mode):
        """Handle HVAC mode changes for the classic fan_speed scheme."""
        if hvac_mode in (HVACMode.COOL, HVACMode.HEAT_COOL):
            if self.coordinator.cool_uses_start_ac:
                if hvac_mode == HVACMode.COOL:
                    # "Cool" means "as cold as possible" on these cars —
                    # drive to the minimum temperature. AC On (below) does
                    # NOT override the setpoint: it runs at whatever
                    # temperature is already set, exactly like the iSmart
                    # app's AC On button and unlike an explicit Cool request.
                    self.coordinator.requested_target_temp = self.min_temp
                # start_ac is the only command this car acts on for either
                # mode (#258) -- previously AC On alone used
                # _send_climate_command -> start_climate here, which this
                # car silently ignores, so selecting AC On did nothing at
                # all on it.
                await self._client.start_ac(
                    vin=self._vin,
                    temperature_idx=self._temperature_idx(),
                )
            else:
                # climate_mode_cool (the mode_select scheme's byte) has no
                # meaning here -- this scheme's real "run at the current
                # setpoint" command is the same one Cool already uses.
                # Previously AC On sent climate_mode_cool as the fan_speed
                # byte instead, which on some cars (e.g. the MG4/EH32,
                # where byte 2 is this car's own confirmed HEAT status,
                # #173) risked silently commanding actual heating rather
                # than a neutral, temperature-following AC On.
                fan_byte = self._fan_speed_to_int()
                await self._client.start_climate(
                    self._vin,
                    temperature_idx=self._temperature_idx(),
                    fan_speed=fan_byte,
                    ac_on=True,
                )
                self._note_classic_request(hvac_mode, fan_byte)
        elif hvac_mode == HVACMode.HEAT:
            if self.coordinator.cool_uses_start_ac:
                # This car has no heat *mode* — start_ac just drives the cabin to
                # a target temperature, so "Heat" means "as hot as possible":
                # drive to the maximum temperature (same command as Cool, other
                # end of the range). Move the visible setpoint to match.
                self.coordinator.requested_target_temp = self.max_temp
                await self._client.start_ac(
                    vin=self._vin,
                    temperature_idx=self._temperature_idx(),
                )
            else:
                # PTC resistive heating (e.g. MG4). Confirmed from decrypted
                # iSmart traffic (#173): the heater engages only with the
                # compressor OFF (ac_on=False) AND the AUTO fan value; any other
                # fan value does nothing. The app drives it to the top of the
                # temperature range, so we send the max index. Only reachable
                # when the profile defines a heat status (see __init__), so cars
                # without a confirmed heater never hit this path. The Cyberster
                # heats the same way but takes the set temperature (#509), so
                # its profile sends the Climate Target Temperature instead.
                if getattr(self.coordinator, "heat_uses_target_temp", False):
                    heat_idx = self._temperature_idx()
                else:
                    heat_idx = self.coordinator.get_ac_temperature_idx(
                        int(self.max_temp)
                    )
                await self._client.start_climate(
                    self._vin,
                    temperature_idx=heat_idx,
                    fan_speed=self.coordinator.heat_fan_speed,
                    ac_on=False,
                )
                self._note_classic_request(
                    hvac_mode, self.coordinator.heat_fan_speed
                )
        elif hvac_mode == HVACMode.FAN_ONLY:
            # Not a Cool/Heat byte: let the car's own status say what it is.
            self.coordinator.requested_climate_byte = None
            if self.coordinator.climate_fan_only_airflow:
                # Separate cabin-ventilation mode (no cooling) — see #262. The
                # car requires the AC to be off first. If it's on, warn and do
                # NOT send: auto-switching the AC off (or sending an airflow
                # command the car rejects) would waste one of the 3 limited
                # remote commands. HA ignores the request but tells the user.
                if self.coordinator.is_climate_blocking_airflow():
                    await self.coordinator.notify_ac_airflow_blocked(
                        self._vin, source="climate.set_hvac_mode"
                    )
                    return
                await self._client.control_ac_airflow(self._vin)
            else:
                await self._client.start_ac(
                    vin=self._vin,
                    temperature_idx=self._temperature_idx(),
                )
        else:
            LOGGER.warning("Unsupported HVAC mode: %s", hvac_mode)
            return

        self._last_command_ts = time.monotonic()
        self._attr_hvac_mode = hvac_mode
        self.async_write_ha_state()
        await self.coordinator.schedule_action_refresh(
            self._vin,
            self.coordinator.after_action_delay,
            self.coordinator.ac_long_interval,
        )

    def _note_classic_request(self, hvac_mode, fan_byte):
        """Record a classic-scheme Cool / AC On / Heat start (#495).

        Read back by hvac_mode and the coordinator's climate_mode_from_status:
        the car echoes ``fan_byte`` as remoteClimateStatus, which alone can't
        say whether the compressor or the heater is running.
        """
        self.coordinator.requested_hvac_mode = {
            HVACMode.COOL: "cool",
            HVACMode.HEAT: "heat",
            HVACMode.HEAT_COOL: "heat_cool",
        }[hvac_mode]
        self.coordinator.requested_climate_byte = fan_byte

    def _save_pre_preset_temp(self):
        """Remember the setpoint about to be overridden by LOW/HIGH, so it can
        be restored once the user leaves the preset (see _send_climate_command).

        Only saves if nothing is already saved, so a LOW -> HIGH transition
        (no plain mode in between) doesn't overwrite the original pre-preset
        value with the previous preset's own override -- the ORIGINAL
        pre-preset temperature is what should come back, not 16°C after
        LOW -> HIGH -> Cool.
        """
        if self.coordinator.pre_preset_target_temp is None:
            self.coordinator.pre_preset_target_temp = (
                self.coordinator.requested_target_temp
            )

    async def _start_ac_preset(self, hvac_mode, preset):
        """Send LOW/HIGH on a simple-AC (start_ac-only) car.

        These cars have no mode byte at all (see cool_uses_start_ac):
        start_ac just drives to whatever temperature is set, which
        requested_target_temp already pins to min/max before this is called
        -- so this is deliberately NOT routed through _send_climate_command
        (that always sends start_climate, which these cars silently ignore,
        e.g. ZP22/MG3 Hybrid -- see its profile notes in const.py).
        """
        await self._client.start_ac(
            vin=self._vin,
            temperature_idx=self._temperature_idx(),
        )
        self._last_command_ts = time.monotonic()
        self._attr_hvac_mode = hvac_mode
        self._attr_preset_mode = preset
        self.async_write_ha_state()
        await self.coordinator.schedule_action_refresh(
            self._vin,
            self.coordinator.after_action_delay,
            self.coordinator.ac_long_interval,
        )

    async def async_set_preset_mode(self, preset_mode):
        """Apply a preset, mirroring the iSmart app's one-tap buttons.

        LOW/HIGH prefer a dedicated max-cool/max-heat mode where the car has
        one, and otherwise send an ordinary cool/heat with the setpoint pinned
        to that end of the range -- which is what the app itself does on cars
        with no dedicated mode. Either way the visible target temperature is
        moved too, because the change is persistent and user-intended and the
        card should reflect it.

        The setpoint LOW/HIGH override is temporary: whatever was active
        before the preset is restored automatically the next time a plain
        mode (Cool/Heat/Fan-only/AC On) is selected, or the preset is
        explicitly cleared back to PRESET_NONE -- see _send_climate_command
        and _save_pre_preset_temp. Without this, the preset's extreme
        temperature silently carried into the next command (#374: HIGH then
        Cool sent HIGH's 28°C, and the car genuinely heated while HA showed
        Cool selected).
        """
        if is_india_backend(getattr(self, "_client", None)):
            raise_india_command_error(getattr(self, "_client", None), ValueError("India climate has no presets"))
        c = self.coordinator
        if preset_mode not in (self._attr_preset_modes or []):
            LOGGER.warning("Unsupported preset mode: %s", preset_mode)
            return

        # The car rejects remote climate commands outright while the driver is
        # operating the climate locally, so don't spend one of the limited
        # remote commands on a request that cannot succeed (#336).
        if preset_mode != PRESET_NONE and c.is_climate_under_local_control():
            await c.notify_climate_local_control(self._vin, "climate.set_preset_mode")
            return

        # LOW/HIGH move the target temperature BEFORE the command is sent, so
        # remember it: if the command fails, HA must not keep showing a
        # setpoint the car never received (2026-09-24: a rejected HIGH left
        # the card at 30°C with the climate off).
        target_before = c.requested_target_temp
        saved_before = c.pre_preset_target_temp
        # Stamped the moment the car accepts a command (_send_climate_command
        # / _start_ac_preset). Unchanged on failure means the car never got it;
        # changed means a LATER step failed (e.g. scheduling the refresh) and
        # the car does have the new setting -- so it must not be undone.
        sent_marker = self._last_command_ts

        try:
            if preset_mode == PRESET_LOW:
                self._save_pre_preset_temp()
                self.coordinator.requested_target_temp = self.min_temp
                app_low = getattr(c, "climate_preset_low", None)
                if self._scheme == "mode_select" and isinstance(app_low, dict):
                    # The car's own confirmed LOW, byte for byte as MG's app
                    # sends it -- on the MGS6, mode 2 at min_temp with the AC
                    # flag off, not the fixed max-cool mode 3 (2026-09-25).
                    await self._send_climate_command(
                        app_low["mode"],
                        HVACMode.COOL,
                        preset=PRESET_LOW,
                        ac_on=app_low.get("ac_on", True),
                    )
                elif self._scheme == "mode_select":
                    await self._send_climate_command(
                        c.climate_mode_max_cool, HVACMode.COOL, preset=PRESET_LOW
                    )
                elif c.cool_uses_start_ac:
                    # Simple-AC cars have no mode byte at all -- min_temp via
                    # plain start_ac already IS "as cold as possible".
                    await self._start_ac_preset(HVACMode.COOL, PRESET_LOW)
                else:
                    # Classic fan_speed cars: climate_mode_cool is a
                    # mode_select concept and means nothing here -- sending it
                    # as a "fan_speed" byte collided with this car's own HEAT
                    # status on the MG4 (EH32: mode_select's default of 2 is
                    # this car's climate_status_heat), so LOW reported back
                    # as Heat despite "Cool" being requested and min_temp
                    # correctly pinned (#380). Send the strongest real fan
                    # speed instead, matching what Cool already uses on these
                    # cars, just forced to max for a genuine "LOW".
                    #
                    # climate_fan_auto cars (e.g. AS33P/HS PHEV, #262) have no
                    # meaningful fan-speed variation at all -- every command
                    # uses the one fixed value the car accepts, and silently
                    # ignores any other (see the profile's own notes). Send
                    # that same fixed value here too, exactly like regular
                    # Cool already does via _fan_speed_to_int() -- there is no
                    # "stronger" fan setting to reach for on these cars.
                    fan_speed = (
                        c.climate_fan_auto
                        if c.climate_fan_auto is not None
                        else c.fan_speed_high
                    )
                    await self._send_climate_command(
                        fan_speed, HVACMode.COOL, preset=PRESET_LOW
                    )
            elif preset_mode == PRESET_HIGH:
                self._save_pre_preset_temp()
                self.coordinator.requested_target_temp = self.max_temp
                app_high = getattr(c, "climate_preset_high", None)
                if self._scheme == "mode_select" and isinstance(app_high, dict):
                    # The car's own confirmed HIGH command, byte for byte as
                    # MG's app sends it -- on the MGS6 that's mode 2 at
                    # max_temp with the AC flag off, not the fixed max-heat
                    # mode 4 (decrypted capture, 2026-09-24).
                    await self._send_climate_command(
                        app_high["mode"],
                        HVACMode.HEAT,
                        preset=PRESET_HIGH,
                        ac_on=app_high.get("ac_on", True),
                    )
                elif self._scheme == "mode_select":
                    # Prefer a genuinely separate, setpoint-ignoring max-heat
                    # byte where one has been confirmed (e.g. EP21, #374) --
                    # falls back to climate_mode_heat exactly as before for
                    # every car that doesn't define one.
                    mode = c.climate_mode_max_heat or c.climate_mode_heat
                    await self._send_climate_command(
                        mode, HVACMode.HEAT, preset=PRESET_HIGH
                    )
                elif c.cool_uses_start_ac:
                    await self._start_ac_preset(HVACMode.HEAT, PRESET_HIGH)
                else:
                    # Classic fan_speed cars: same climate_mode_cool mismatch
                    # as LOW above, plus PTC resistive heating specifically
                    # needs the compressor OFF (#173) -- match
                    # _set_hvac_fan_speed's own HEAT handling exactly rather
                    # than the mode_select-shaped defaults this preset
                    # previously reused unconditionally (#380).
                    #
                    # climate_fan_auto cars: same fixed-value reasoning as
                    # LOW above (#262). Not currently reachable in practice --
                    # HIGH is only offered when climate_status_heat is set,
                    # which no climate_fan_auto car currently confirms -- but
                    # correct here too in case that ever changes, rather than
                    # leaving a matching latent gap next to the one just
                    # fixed for LOW.
                    fan_speed = (
                        c.climate_fan_auto
                        if c.climate_fan_auto is not None
                        else c.heat_fan_speed
                    )
                    await self._send_climate_command(
                        fan_speed,
                        HVACMode.HEAT,
                        preset=PRESET_HIGH,
                        ac_on=False,
                    )

            elif preset_mode == PRESET_FRONT_WINDSCREEN:
                # The vehicle will not start front defrost while the AC is
                # already running (the iSmart app blocks this client-side and
                # tells the user to turn AC Auto mode off first). Mirror that
                # rather than sending a command the car ignores.
                if c.is_climate_blocking_defrost():
                    await c.notify_front_defrost_blocked(
                        self._vin, "climate.set_preset_mode"
                    )
                    return
                await self._send_climate_command(
                    c.climate_mode_defrost,
                    HVACMode.COOL,
                    preset=PRESET_FRONT_WINDSCREEN,
                    temperature_override=FRONT_DEFROST_TEMP_C,
                    # The AC flag as for every other command on this car: off
                    # on the MGS6, whose app sends it off for defrost too
                    # (capture 25 Nov 2026).
                    ac_on=getattr(c, "climate_ac_flag", True),
                )
            elif preset_mode == PRESET_REAR_WINDSCREEN:
                # A separate API call, not a climate mode -- the rear screen
                # heater is its own command and does not change
                # remoteClimateStatus, so nothing else here applies to it.
                await self._client.control_rear_window_heat(self._vin, "start")
                self._attr_preset_mode = PRESET_REAR_WINDSCREEN
                self.async_write_ha_state()
            elif preset_mode == PRESET_NONE:
                # Returning to "none" means plain cool (auto fan).
                await self._send_climate_command(
                    c.climate_mode_cool,
                    HVACMode.COOL,
                    preset=PRESET_NONE,
                    ac_on=getattr(c, "climate_ac_flag", True),
                )


        except CommandsLimitReachedException as err:
            self._undo_preset_target(target_before, saved_before, sent_marker)
            await self.coordinator.notify_command_limit_reached(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except VehicleNotLockedException as err:
            self._undo_preset_target(target_before, saved_before, sent_marker)
            await self.coordinator.notify_vehicle_not_locked(self._vin)
            raise_india_command_error(getattr(self, "_client", None), err)
        except Exception as e:
            self._undo_preset_target(target_before, saved_before, sent_marker)
            LOGGER.error("Error setting preset mode for VIN %s: %s", self._vin, e)
            self.coordinator.record_command_error("Error setting preset mode", e)
            raise_india_command_error(getattr(self, "_client", None), e)

    def _undo_preset_target(self, target_before, saved_before, sent_marker):
        """Put the target temperature back after a failed preset command --
        only if the command itself failed (see async_set_preset_mode)."""
        if self._last_command_ts != sent_marker:
            return
        self.coordinator.requested_target_temp = target_before
        self.coordinator.pre_preset_target_temp = saved_before
        self.async_write_ha_state()

    async def async_turn_off(self):
        """Turn the climate entity off."""
        # async_set_hvac_mode schedules the refresh that follows a stop.
        await self.async_set_hvac_mode(HVACMode.OFF)

    def _shared_target_temperature(self):
        """The shared target temperature.

        Backed by coordinator.requested_target_temp so the climate entity and
        the Climate Target Temperature number entity always show the same
        value — changing it in either place updates both. Handed to Home
        Assistant as native_target_temperature or target_temperature,
        depending on its version (end of the class).
        """
        if is_india_backend(getattr(self, "_client", None)):
            return None
        return self.coordinator.requested_target_temp

    async def async_added_to_hass(self):
        """Register this climate entity so the A/C switch and Climate Mode
        select can delegate their commands to it (single dispatch path)."""
        await super().async_added_to_hass()
        self.coordinator.climate_entity = self

    async def async_turn_on(self):
        """Turn the A/C on at the current setpoint (no mode extreme).

        The plain on control — the climate power button and the separate A/C
        switch — means "run at whatever temperature is set", not a Cool/Heat
        extreme. For most cars that's identical to selecting Cool (which uses
        the setpoint). For simple-AC cars (e.g. the MG3) Cool means "coldest",
        so we send start_ac at the setpoint directly and report Cool as the
        on-state.
        """
        if is_india_backend(getattr(self, "_client", None)):
            await self.async_set_hvac_mode(HVACMode.HEAT_COOL)
            return
        if getattr(self.coordinator, "cool_uses_start_ac", False):
            # A failure here gets the Command Errors event and a notification
            # like every other command, and isn't raised, so it doesn't stop
            # the automation that sent it. This path had no handling at all:
            # an MG4 Urban's code 8 refusal went unrecorded and halted the
            # owner's automation (#470).
            try:
                await self._client.start_ac(
                    vin=self._vin,
                    temperature_idx=self._temperature_idx(),
                )
            except Exception as e:  # noqa: BLE001 - recorded and notified
                LOGGER.error("Error turning the A/C on for VIN %s: %s", self._vin, e)
                self.coordinator.record_command_error("Error turning the A/C on", e)
                return
            # Only shown as on once the car has accepted it.
            self._attr_hvac_mode = HVACMode.COOL
            self._last_command_ts = time.monotonic()
            self.async_write_ha_state()
            await self.coordinator.schedule_action_refresh(
                self._vin,
                self.coordinator.after_action_delay,
                self.coordinator.ac_long_interval,
            )
        else:
            await self.async_set_hvac_mode(HVACMode.COOL)

    async def async_set_temperature(self, **kwargs):
        """Update the target temperature in local state only.

        Temperature is stored locally and applied the next time the user
        explicitly changes HVAC/preset mode (which sends the actual command).
        Changing temperature alone does NOT send a command — this preserves
        the 3-command-per-day limit for intentional AC actions only.
        """
        if is_india_backend(getattr(self, "_client", None)):
            raise_india_command_error(getattr(self, "_client", None), ValueError("India climate has no temperature control"))
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return

        temp_clamped = int(max(self.min_temp, min(self.max_temp, round(temperature))))

        if temp_clamped != self.coordinator.requested_target_temp:
            LOGGER.debug(
                "Target temperature updated to %s°C (will apply on next AC command)",
                temp_clamped,
            )
            self.coordinator.requested_target_temp = temp_clamped
            # An explicit manual temperature while a preset's override is
            # pending-restore (LOW/HIGH) means the user has chosen their own
            # value in the meantime -- that becomes the new normal, not
            # whatever was active before the preset (#374).
            self.coordinator.pre_preset_target_temp = None
            self.async_write_ha_state()
            # Keep the shared Climate Target Temperature number in sync.
            self.coordinator.async_update_listeners()

    @property
    def fan_mode(self):
        """Return the current fan mode (fan_speed scheme only)."""
        if self._scheme == "mode_select":
            return None
        return self._attr_fan_mode

    async def async_set_fan_mode(self, fan_mode):
        """Update the fan mode in local state only (fan_speed scheme only).

        Fan mode is stored locally and applied the next time the user
        explicitly changes HVAC mode (which sends the actual command).
        Changing fan mode alone does NOT send a command — this preserves
        the 3-command-per-day limit for intentional AC actions only.
        """
        if is_india_backend(getattr(self, "_client", None)):
            raise_india_command_error(getattr(self, "_client", None), ValueError("India climate has no fan control"))
        if self._scheme == "mode_select":
            LOGGER.warning("Fan modes are not supported for this vehicle.")
            return

        if fan_mode in (self._attr_fan_modes or []):
            self._attr_fan_mode = fan_mode
            LOGGER.debug(
                "Fan mode updated to %s (will apply on next AC command)", fan_mode
            )
            self.async_write_ha_state()
        else:
            LOGGER.warning("Unsupported fan mode: %s", fan_mode)

    @property
    def available(self):
        """Return True if the climate entity is available."""
        return (
            self.coordinator.last_update_success
            and status_for_controls(self.coordinator) is not None
        )

    def _fan_speed_to_int(self):
        """Convert fan mode to integer value expected by the API (fan_speed scheme).

        Fan speed values are model-specific — values 4 and 5 trigger heating
        and defrost on some models, so per-model values are stored in the
        coordinator's fan_speed_low/medium/high from VEHICLE_PROFILES.
        """
        if self.coordinator.climate_fan_auto is not None:
            # No remote fan control: always send the fixed AUTO value.
            return self.coordinator.climate_fan_auto
        return {
            FAN_LOW: self.coordinator.fan_speed_low,
            FAN_MEDIUM: self.coordinator.fan_speed_medium,
            FAN_HIGH: self.coordinator.fan_speed_high,
        }.get(self._attr_fan_mode, self.coordinator.fan_speed_medium)

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    # Hand the temperatures to Home Assistant under the names this version
    # uses (see NATIVE_TEMPERATURE_NAMES at the top). What users see is the
    # same either way: Home Assistant writes the current_temperature and
    # temperature attributes itself, in the user's unit system.
    if NATIVE_TEMPERATURE_NAMES:
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
        native_current_temperature = property(_cabin_temperature)
        native_target_temperature = property(_shared_target_temperature)
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
        current_temperature = property(_cabin_temperature)
        target_temperature = property(_shared_target_temperature)
