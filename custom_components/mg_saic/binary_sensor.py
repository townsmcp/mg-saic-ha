# File: binary_sensor.py

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorDeviceClass,
)
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .backends import Feature
from .const import (
    CONF_TYRE_LOW_THRESHOLD,
    V2L_ADAPTER_CHARGING_STATUSES,
    DOMAIN,
    LOGGER,
    PRESSURE_TO_BAR,
    PSI_PER_BAR,
    TYRE_LOW_DEFAULT,
    parse_tyre_threshold,
)
from .utils import create_device_info


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up MG SAIC binary sensors."""
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]

    try:
        if not coordinator.data.get("info"):
            LOGGER.error("Failed to retrieve vehicle info.")
            return

        vin_info = coordinator.vin_info

        # Determine if vehicle is RHD
        lrd_value = None
        for config_item in vin_info.vehicleModelConfiguration:
            if config_item.itemCode == "LRD":
                lrd_value = config_item.itemValue
                break

        is_rhd = lrd_value == "1"

        # Set door and window names based on LHD/RHD. The SAIC API reports the
        # front doors and windows as "driver"/"passenger" (driverWindow,
        # passengerWindow), NOT as left/right — so the physical side depends on
        # which side the car is driven from. On a RHD car the driver sits front
        # right, so driverWindow is the FRONT RIGHT window. Previously the front
        # windows were hardcoded to the LHD assumption (driver = left), which
        # inverted them on RHD cars (issues #235 and the related report — rear
        # windows were unaffected because they use explicit left/right fields).
        if is_rhd:
            driver_door_name = "Door Front Right"
            passenger_door_name = "Door Front Left"
            driver_window_name = "Window Front Right"
            passenger_window_name = "Window Front Left"
        else:
            driver_door_name = "Door Front Left"
            passenger_door_name = "Door Front Right"
            driver_window_name = "Window Front Left"
            passenger_window_name = "Window Front Right"

        binary_sensors = [
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Bonnet Status",
                "bonnetStatus",
                BinarySensorDeviceClass.DOOR,
                "mdi:car",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Boot Status",
                "bootStatus",
                BinarySensorDeviceClass.DOOR,
                "mdi:car-back",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Dipped Beam Status",
                "dippedBeamStatus",
                BinarySensorDeviceClass.LIGHT,
                "mdi:car-light-dimmed",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                driver_door_name,
                "driverDoor",
                BinarySensorDeviceClass.DOOR,
                "mdi:car-door",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                passenger_door_name,
                "passengerDoor",
                BinarySensorDeviceClass.DOOR,
                "mdi:car-door",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Engine Status",
                "engineStatus",
                BinarySensorDeviceClass.POWER,
                "mdi:engine",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "HVAC Status",
                "remoteClimateStatus",
                BinarySensorDeviceClass.RUNNING,
                "mdi:air-conditioner",
                "status",
            ),
            SAICMGVentilationBinarySensor(coordinator, entry),
            SAICMGDataRefreshBinarySensor(coordinator, entry),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Lock Status",
                "lockStatus",
                BinarySensorDeviceClass.LOCK,
                "mdi:car-key",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Main Beam Status",
                "mainBeamStatus",
                BinarySensorDeviceClass.LIGHT,
                "mdi:car-light-high",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                "Side Light Status",
                "sideLightStatus",
                BinarySensorDeviceClass.LIGHT,
                "mdi:car-parking-lights",
                "status",
            ),
            SAICMGWheelTyreMonitorBinarySensor(
                coordinator,
                entry,
                "Wheel Tyre Monitor Status",
                "wheelTyreMonitorStatus",
                BinarySensorDeviceClass.PROBLEM,
                "mdi:car-tire-alert",
                "status",
            ),
            SAICMGBinarySensor(
                coordinator,
                entry,
                driver_window_name,
                "driverWindow",
                BinarySensorDeviceClass.WINDOW,
                "mdi:car-door",
                "status",
            ),
        ]

        # Front passenger window — suppressed on models that only track the
        # driver window (e.g. MG3 Hybrid / ZP22: the car returns a phantom
        # passengerWindow reading, stuck at 1, and the iSmart app itself shows
        # only the driver window). coordinator.has_front_passenger_window comes
        # from the per-model VEHICLE_PROFILES entry. See #258.
        if coordinator.has_front_passenger_window:
            binary_sensors.append(
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    passenger_window_name,
                    "passengerWindow",
                    BinarySensorDeviceClass.WINDOW,
                    "mdi:car-door",
                    "status",
                )
            )

        # Handbrake -- only on models where the car's handBrake field has been
        # seen to follow the parking brake (#408). Elsewhere it sits at 0
        # whatever the brake is doing, which would read as "released" forever.
        if getattr(coordinator, "handbrake_reported", False):
            binary_sensors.append(
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    "Handbrake",
                    "handBrake",
                    None,
                    "mdi:car-brake-parking",
                    "status",
                )
            )

        # Rear doors — only present on 4-door vehicles (not e.g. Cyberster EC32).
        # coordinator.has_rear_doors comes from the per-model VEHICLE_PROFILES
        # entry in const.py, not the SAIC API's own DOOR bitmask — that field
        # proved unreliable for the related WINDOW bitmask (issue #203), so
        # both are now handled the same, explicit, way.
        if coordinator.has_rear_doors:
            binary_sensors.extend([
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    "Door Rear Left",
                    "rearLeftDoor",
                    BinarySensorDeviceClass.DOOR,
                    "mdi:car-door",
                    "status",
                ),
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    "Door Rear Right",
                    "rearRightDoor",
                    BinarySensorDeviceClass.DOOR,
                    "mdi:car-door",
                    "status",
                ),
            ])

        # Rear windows — only present when the car has tracked rear windows.
        # coordinator.has_rear_windows comes from the per-model VEHICLE_PROFILES
        # entry (const.py), not the SAIC API's WINDOW bitmask. That API field
        # was found to be unreliable: MG4 and MGS5 (genuine 4-window cars)
        # report WINDOW='0000' identically to the Cyberster's soft-top, which
        # incorrectly suppressed their rear window entities (issue #203).
        if coordinator.has_rear_windows:
            binary_sensors.extend([
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    "Window Rear Left",
                    "rearLeftWindow",
                    BinarySensorDeviceClass.WINDOW,
                    "mdi:car-door",
                    "status",
                ),
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    "Window Rear Right",
                    "rearRightWindow",
                    BinarySensorDeviceClass.WINDOW,
                    "mdi:car-door",
                    "status",
                ),
            ])

        # Tyre Pressure Low (#497): worked out from the four pressures, as the
        # car's own wheelTyreMonitorStatus stayed 0 through a real low-tyre
        # alarm on an MGS5.
        binary_sensors.append(SAICMGTyrePressureLowBinarySensor(coordinator, entry))

        # Add charging-related binary sensors
        if coordinator.vehicle_type in ["BEV", "PHEV"] and coordinator.backend_supports(
            Feature.CHARGING_DATA
        ):
            charging_binary_sensors = [
                SAICMGChargingBinarySensor(
                    coordinator,
                    entry,
                    "Charging Gun State",
                    "chargingGunState",
                    BinarySensorDeviceClass.PLUG,
                    "mdi:ev-plug-type2",
                    "rvsChargeStatus",
                    "charging",
                ),
            ]

            binary_sensors.extend(charging_binary_sensors)

        # Sunroof status sensor — gated behind has_sunroof (off by default).
        # NOTE: on tested models (MGS6 EV) the SAIC API reports sunroofStatus=0
        # permanently regardless of the actual roof position, so this sensor is
        # non-functional there and effectively experimental. Retained for
        # existing users and possible future re-test. See switch.py for detail.
        if coordinator.has_sunroof:
            binary_sensors.append(
                SAICMGBinarySensor(
                    coordinator,
                    entry,
                    "Sunroof Status",
                    "sunroofStatus",
                    BinarySensorDeviceClass.WINDOW,
                    "mdi:car-door",
                    "status",
                ),
            )

        async_add_entities(binary_sensors)

    except Exception as e:
        LOGGER.error("Error setting up MG SAIC binary sensors: %s", e)


# GENERAL VEHICLE BINARY SENSORS
class SAICMGBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Representation of a MG SAIC binary sensor."""

    def __init__(self, coordinator, entry, name, field, device_class, icon, data_type):
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._name = name
        self._field = field
        self._device_class = device_class
        self._icon = icon
        self._data_type = data_type
        # Last known good state, retained so the entity does not drop to
        # 'unavailable' when a poll returns no data (e.g. the car was
        # unreachable and the status fetch failed with return code 4).
        # Mirrors the numeric-sensor retention in sensor.py. See #238.
        self._last_valid_state: bool | None = None
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}_binary_sensor"

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        """Return the unique ID of the binary sensor."""
        return self._unique_id

    @property
    def name(self):
        vin_info = self.coordinator.vin_info
        return f"{vin_info.brandName} {vin_info.modelName} {self._name}"

    @property
    def available(self):
        """Return True if the entity is available.

        Once we have a retained last-known state, keep the entity available even
        when the current poll returned no data (e.g. the car was unreachable and
        the status fetch failed with return code 4). Staleness is surfaced
        separately by the Vehicle Reachability sensor, so dependent automations
        keep their reference instead of the entity flapping to 'unavailable'.
        Mirrors the retention already applied to the numeric sensors in
        sensor.py (reported by @SteveMSJ, #238).
        """
        if self._last_valid_state is not None:
            return True
        required_data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and required_data is not None

    @property
    def is_on(self):
        data = self.coordinator.data.get(self._data_type)
        if data:
            if self._data_type == "status":
                status_data = getattr(data, "basicVehicleStatus", None)
                if status_data:
                    value = getattr(status_data, self._field, None)
                    if value is not None:
                        if self._field == "lockStatus":
                            state = value == 0
                        else:
                            state = bool(value)
                        self._last_valid_state = state
                        return state
            elif self._data_type == "charging":
                charging_status_data = getattr(data, "rvsChargeStatus", None)
                if charging_status_data:
                    value = getattr(charging_status_data, self._field, None)
                    if value is not None:
                        state = bool(value)
                        self._last_valid_state = state
                        return state
        # No fresh reading this cycle — retain the last known state rather than
        # falsely reporting 'off' (or dropping to 'unavailable') while the car
        # is temporarily unreachable. Returns None only before the first-ever
        # successful reading, which correctly shows as unknown.
        return self._last_valid_state

    @property
    def device_class(self):
        """Return the device class of this binary sensor."""
        return self._device_class

    @property
    def icon(self):
        """Return the icon to use in the frontend."""
        return self._icon

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info


from .tyres import TYRE_FIELDS, tyre_pressures_bar, tyre_readings  # noqa: E402,F401


# The car's own tyre warnings in alertDataSum (#497, @SteveMSJ): one slot per
# tyre, anticlockwise from the front right seen from above, and a non-zero
# value while the car warns about that tyre (2 for low pressure; another value
# may mean high pressure or a fast leak, so any non-zero counts):
#   MG4 front right let down to 2.04 bar   -> slot 1 = 2   (21 Nov 2026)
#   MG4 front left let down to 1.88 bar    -> slot 2 = 2   (20 Nov)
#   MG4 rear left let down to 2.24 bar     -> slot 3 = 2   (20 Nov)
#   MGS5 puncture, rear right at 0.88 bar  -> slot 4 = 2   (18 Nov)
# All 0 with good tyres (MGS6, MG4, HS PHEV) and once repaired. The car's own
# wheelTyreMonitorStatus stayed 0 through all four warnings. Slot 5, read as
# the front right in beta06 while it was untested, is not a tyre.
CAR_TYRE_WARNING_SLOTS = {
    1: "Front Right",
    2: "Front Left",
    3: "Rear Left",
    4: "Rear Right",
}


def car_warning_tyres(alerts):
    """The tyres the car itself is warning about, from car_alert_slots().

    None when the car hasn't sent its alert list; [] when it warns about none.
    """
    if alerts is None:
        return None
    names = []
    for slot in sorted(alerts):
        name = CAR_TYRE_WARNING_SLOTS.get(slot)
        if name and name not in names:
            names.append(name)
    return names


def car_alert_slots(status):
    """The non-zero alertDataSum slots, as {slot: value}, or None if not sent.

    alertDataSum is a list of 64 alert slots in extendedVehicleStatus. All 0
    normally, so only the non-zero ones are kept.
    """
    extended = getattr(status, "extendedVehicleStatus", None)
    alerts = getattr(extended, "alertDataSum", None)
    if not isinstance(alerts, (list, tuple)):
        return None
    return {
        i: v
        for i, v in enumerate(alerts)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v != 0
    }


def low_tyres(pressures, threshold_bar):
    """The tyres below the threshold, lowest first."""
    return sorted(
        (
            {"tyre": name, "bar": bar, "psi": round(bar * PSI_PER_BAR, 1)}
            for name, bar in (pressures or {}).items()
            if bar < threshold_bar
        ),
        key=lambda t: t["bar"],
    )


class SAICMGWheelTyreMonitorBinarySensor(SAICMGBinarySensor):
    """Wheel Tyre Monitor Status: on while the car itself warns about a tyre.

    Until 1.6.0-beta06 this read only wheelTyreMonitorStatus, which stayed 0
    through a puncture on an MGS5 and two low-pressure warnings on an MG4 while
    the car and iSmart were warning (#497). The car's per-tyre warnings are in
    alertDataSum (see CAR_TYRE_WARNING_SLOTS), so it is now on when either is
    set, and ``warning_tyres`` says which tyre. Same entity and unique_id as
    before. The last state is kept through a poll with no status.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._last_attrs = None

    def _read(self):
        """(state, attrs) from this poll, or None if it brought no status."""
        status = (self.coordinator.data or {}).get("status")
        basic = getattr(status, "basicVehicleStatus", None)
        flag = getattr(basic, "wheelTyreMonitorStatus", None)
        alerts = car_alert_slots(status)
        if flag is None and alerts is None:
            return None
        tyres = car_warning_tyres(alerts) or []
        state = bool(flag) or bool(tyres)
        attrs = {
            "warning_tyres": tyres,
            "car_tyre_monitor_flag": flag,
            "car_alert_slots": alerts,
        }
        return state, attrs

    @property
    def is_on(self):
        reading = self._read()
        if reading is not None:
            self._last_valid_state, self._last_attrs = reading
        return self._last_valid_state

    @property
    def extra_state_attributes(self):
        reading = self._read()
        if reading is not None:
            self._last_valid_state, self._last_attrs = reading
        return getattr(self, "_last_attrs", None)


class SAICMGTyrePressureLowBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Tyre Pressure Low: on when any tyre is below the owner's threshold.

    Worked out from the four tyre pressures rather than the car's own flag
    (#497, @SteveMSJ): his MGS5's rear right was at 0.88 bar with the car and
    iSmart both warning, but wheelTyreMonitorStatus stayed 0, so Wheel Tyre
    Monitor Status said OK. And a slow leak can stay above the car's own alarm
    level altogether: a nail in James's MGS6 took a rear tyre to 33 psi
    (normally 37-39) with no warning from the car, but a 34 psi automation
    caught it.

    The threshold is set under Configure, default 34 psi, and is read from the
    options on every update, so a change applies at once. When a poll has no
    tyre readings the last state is kept.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._entry = entry
        self._attr_device_class = BinarySensorDeviceClass.PROBLEM
        self._attr_icon = "mdi:car-tire-alert"
        self._last_pressures = None
        self._last_alerts = None
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_tyre_pressure_low"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id

    @property
    def name(self):
        vin_info = self.coordinator.vin_info
        return f"{vin_info.brandName} {vin_info.modelName} Tyre Pressure Low"

    @property
    def device_info(self):
        return self._device_info

    def _threshold(self):
        raw = (getattr(self._entry, "options", None) or {}).get(CONF_TYRE_LOW_THRESHOLD)
        return parse_tyre_threshold(raw) or parse_tyre_threshold(TYRE_LOW_DEFAULT)

    def _pressures(self):
        # The same values as the four tyre sensors: the Marvel R's filler
        # (#504) and polls without a status keep the last real reading, and
        # they're restored after a restart.
        return tyre_readings(self.coordinator).pressures()

    def _alerts(self):
        status = (self.coordinator.data or {}).get("status")
        current = car_alert_slots(status)
        if current is not None:
            self._last_alerts = current
        return getattr(self, "_last_alerts", None)

    @property
    def available(self):
        return self._pressures() is not None

    @property
    def is_on(self):
        pressures = self._pressures()
        if pressures is None:
            return None
        return bool(low_tyres(pressures, self._threshold()[0]))

    @property
    def extra_state_attributes(self):
        threshold_bar, threshold_text = self._threshold()
        alerts = self._alerts()
        return {
            "threshold": threshold_text,
            "threshold_bar": round(threshold_bar, 2),
            "threshold_psi": round(threshold_bar * PSI_PER_BAR, 1),
            "low_tyres": low_tyres(self._pressures(), threshold_bar),
            # The car's own warnings (#497), shown alongside: this sensor
            # still follows the owner's threshold. None until the car has
            # sent its alert list. Wheel Tyre Monitor Status follows them.
            "car_warning_tyres": car_warning_tyres(alerts),
            "car_alert_slots": alerts,
        }


class SAICMGDataRefreshBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Diagnostic: on (Running) while the integration is polling the car.

    A poll of a car that isn't answering can take about 4 minutes, and until
    now nothing changed on screen until it ended. The ``step`` attribute says
    which request it's on and which try ("vehicle status, try 3 of 5").
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        vin_info = self.coordinator.vin_info
        self._attr_unique_id = f"{entry.entry_id}_{vin_info.vin}_data_refresh"
        self._attr_name = f"{vin_info.brandName} {vin_info.modelName} Data Refresh"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        """Always: it describes the integration, not the car."""
        return True

    @property
    def is_on(self):
        return bool(getattr(self.coordinator, "refresh_in_progress", False))

    @property
    def extra_state_attributes(self):
        c = self.coordinator
        started = getattr(c, "refresh_started", None)
        return {
            "step": getattr(c, "refresh_step", None),
            "started": started.isoformat() if started and self.is_on else None,
            "last_duration_s": getattr(c, "last_refresh_duration_s", None),
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        add = getattr(self.coordinator, "add_refresh_listener", None)
        if add is not None:
            self.async_on_remove(add(self.async_write_ha_state))


class SAICMGVentilationBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Binary sensor: is the vehicle currently ventilating?

    The vehicle exposes NO reliable ventilation status field. Captures showed
    remoteClimateStatus=2 reports the A/C (it stays 0 when ventilating from
    cold), and the window status cannot distinguish "ventilated" from "fully
    open". So this sensor reflects the last ventilate command sent FROM HOME
    ASSISTANT (optimistic state, tracked in the coordinator):

    - ON  after the Ventilate Windows button is pressed
    - OFF after an Open/Close Windows command, or once the windows report
      closed (having first been seen open, so the brief lag before the car
      actions ventilate doesn't switch it off prematurely)

    KNOWN GAP: ventilation triggered from the iSmart app (not from Home
    Assistant) is not reflected here — HA has no way to detect it. In that case
    the window sensors will show the windows open, but this sensor stays off.
    """

    def __init__(self, coordinator, entry):
        """Initialize the ventilation binary sensor."""
        super().__init__(coordinator)
        self._attr_device_class = BinarySensorDeviceClass.RUNNING
        self._attr_icon = "mdi:weather-windy"
        vin_info = self.coordinator.vin_info
        self._attr_unique_id = f"{entry.entry_id}_{vin_info.vin}_ventilation_binary_sensor"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def name(self):
        vin_info = self.coordinator.vin_info
        return f"{vin_info.brandName} {vin_info.modelName} Ventilation"

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info

    @property
    def available(self):
        """Return True if the coordinator has data."""
        return self.coordinator.last_update_success

    @property
    def is_on(self):
        """True while a ventilate command sent from HA is considered active."""
        return bool(getattr(self.coordinator, "ventilation_active", False))


# CHARGING SENSORS
class SAICMGChargingBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Representation of a MG SAIC charging binary sensor."""

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        device_class,
        icon,
        data_source,
        data_type,
    ):
        """Initialize the charging binary sensor."""
        super().__init__(coordinator)
        self._name = name
        self._field = field
        self._device_class = device_class
        self._icon = icon
        self._data_source = data_source
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}_binary_sensor"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Last known good state, retained so the plug/charging state does not
        # drop to 'unavailable' when a poll returns no charging data (e.g. the
        # car was unreachable). Gun/plug state is persistent (not a live
        # measurement), so holding the last value is appropriate — mirrors the
        # status binary sensors. See #238.
        self._last_valid_state: bool | None = None

    @property
    def unique_id(self):
        """Return the unique ID of the binary sensor."""
        return self._unique_id

    @property
    def name(self):
        """Return the name of the binary sensor."""
        vin_info = self.coordinator.vin_info
        return f"{vin_info.brandName} {vin_info.modelName} {self._name}"

    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_state is not None:
            return True
        required_data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and required_data is not None

    @property
    def is_on(self):
        """Return true if the charging gun is connected."""
        charging_data = self.coordinator.data.get(self._data_type)
        if charging_data:
            data_source = getattr(charging_data, self._data_source, None)
            if data_source:
                value = getattr(data_source, self._field, None)
                if value is not None:
                    state = bool(value)
                    self._last_valid_state = state
                    return state
        # No charging data, but the car's status says it's charging (#520):
        # the gun is in.
        if (
            self._field == "chargingGunState"
            and getattr(self.coordinator, "charging_per_status", False) is True
        ):
            self._last_valid_state = True
            return True
        # No fresh reading — retain the last known state rather than dropping to
        # 'unavailable' while the car is temporarily unreachable. See #238.
        return self._last_valid_state

    @property
    def extra_state_attributes(self):
        """Charging Gun State: whether it's a V2L adapter in the port (#484).

        The car reports the gun connected with a V2L adapter in, which is true
        but fools automations looking for "plugged in to charge". An MG4 and
        an MGS6 both report Charging Status 11, 13 or 14 then.
        """
        if self._field != "chargingGunState":
            return None
        charging_data = self.coordinator.data.get(self._data_type)
        mgmt = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
        status = getattr(mgmt, "bmsChrgSts", None)
        if not isinstance(status, int) or isinstance(status, bool):
            return None
        return {"v2l_adapter": status in V2L_ADAPTER_CHARGING_STATUSES}

    @property
    def device_class(self):
        """Return the device class of this binary sensor."""
        return self._device_class

    @property
    def icon(self):
        """Return the icon to use in the frontend."""
        return self._icon

    @property
    def device_info(self):
        """Return device info"""
        return self._device_info
