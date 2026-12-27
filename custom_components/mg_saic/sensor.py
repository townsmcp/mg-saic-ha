# File: sensor.py

from homeassistant.components.sensor import SensorEntity, SensorDeviceClass
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.const import (
    PERCENTAGE,
    UnitOfTemperature,
    UnitOfElectricPotential,
    UnitOfLength,
    UnitOfPressure,
    UnitOfEnergy,
    UnitOfTime,
    UnitOfPower,
    UnitOfSpeed,
)
from .backends import Feature, REGION_INDIA
from .errors import is_india_backend
from datetime import datetime, timedelta, timezone

from .tyres import FIELD_TO_TYRE, tyre_readings
from .const import (
    SECONDS_TO_MINUTES,
    DOMAIN,
    LOGGER,
    TEMP_SPIKE_BASE_TOLERANCE_C,
    TEMP_SPIKE_MAX_RATE_C_PER_S,
    MILEAGE_UINT16_SATURATION,
    VEHICLE_REACHABILITY_AWAKE,
    VEHICLE_REACHABILITY_LIKELY_ASLEEP,
    VEHICLE_REACHABILITY_UNREACHABLE,
    DATA_FRESHNESS_LIVE,
    DATA_FRESHNESS_CACHED,
    DATA_FRESHNESS_FAILED,
    PRESSURE_TO_BAR,
    DATA_DECIMAL_CORRECTION,
    DATA_DECIMAL_CORRECTION_SOC,
    CHARGING_CURRENT_FACTOR,
    CHARGING_VOLTAGE_FACTOR,
    DATA_100_DECIMAL_CORRECTION,
)
from .push_logic import PushReason, PushStatus
from .quiet_hours import car_remaining_minutes
from .logic import (
    CHARGING_DATA_FRESHNESS_LIVE,
    CHARGING_DATA_FRESHNESS_STATES,
    india_measurement, india_measurements, india_field_provenance, india_not_older, ENERGY_CORRECTION_FIELDS,
    apply_energy_correction,
    charger_input_power_kw,
    corrected_aux_voltage,
    is_unreported_zero,
    v2l_enabled,
)
from .utils import create_device_info
from .naming import use_translated_name
from . import state_keys
from .trip_stats import (
    compact_india_origin,
    compact_india_provenance,
    compute_driving_since_charge,
    compute_since_charge_efficiency,
    compute_soc_since_reset_efficiency,
    HEALTH_BASELINE_CHARGES,
    battery_health,
    measured_capacity,
)


def _negative_charging_allowed(coordinator):
    """The owner wants negative Charging Power / Current shown as reported (#442)."""
    return getattr(coordinator, "allow_negative_charging_power", False) is True


def _note_charging_reading(sensor):
    """Whether Charging Power / Current is showing this poll's reading (#442).

    ``sensor._kind`` says where the value just returned came from:

    - ``fresh``: worked out from the charging reply. Counts as read only when
      Charging Data Freshness is live, so a reply kept from earlier (the saved
      one shown at startup, say) is not taken for a new reading.
    - ``status``: 0 because the car's status says it isn't charging while
      the charging reply is missing; read at that poll.
    - ``held``: the last value, kept because the figure was the car's "no
      value" (-128) or the charging reply didn't come back.
    - ``none``: nothing to show.
    """
    kind = getattr(sensor, "_kind", None)
    freshness = getattr(sensor.coordinator, "charging_freshness", None)
    state = getattr(freshness, "state", None) if freshness is not None else None
    if kind == "fresh" and freshness is not None and state != CHARGING_DATA_FRESHNESS_LIVE:
        kind = "held"
    india = is_india_backend(getattr(sensor.coordinator, "client", None))
    if india and kind in ("fresh", "status") and getattr(sensor, "_india_measurement_time", None) is None:
        kind = "held"
    if kind == "fresh":
        sensor._held = False
        sensor._reading_time = getattr(freshness, "last_success", None)
    elif kind == "status":
        sensor._held = False
        sensor._reading_time = getattr(freshness, "last_attempt", None)
    elif kind == "held":
        sensor._held = True
    else:
        sensor._held = None
    if india:
        sensor._kind = kind
        if kind in ("fresh", "status"):
            sensor._reading_time = datetime.fromtimestamp(sensor._india_measurement_time, timezone.utc)


def _charging_reading_attributes(sensor):
    """``held`` / ``reading_time`` for Charging Power and Current (#442)."""
    held = getattr(sensor, "_held", None)
    if held is None:
        return None
    reading_time = getattr(sensor, "_reading_time", None)
    return {
        "held": held,
        "reading_time": reading_time.isoformat() if reading_time else None,
    }


def _stopped_per_status(coordinator):
    """No charging data, but the car's status says it isn't charging (#269).

    Checked with ``is True`` so a stand-in coordinator never counts.
    """
    return getattr(coordinator, "charging_stopped_per_status", False) is True


def _charging_per_status(coordinator):
    """No charging data, but the car's status says it's charging (#520).

    Checked with ``is True`` so a stand-in coordinator never counts.
    """
    return getattr(coordinator, "charging_per_status", False) is True


def _india_state_attributes(sensor):
    """Project the retained value's origin without exposing recursive history."""
    origin = getattr(sensor, "_india_origin", None)
    return {
        "measurement_time": getattr(sensor, "_india_measurement_time", None),
        "india_provenance": compact_india_origin(origin) if origin is not None else None,
    }


def _india_charging_origin(sensor):
    """The charge field actually consumed, including scaling and status substitution."""
    data = sensor.coordinator.data or {}
    frame = data.get("charging")
    field = getattr(sensor, "_field", "power")
    source = getattr(frame, sensor._data_source, None)
    if source is None and _stopped_per_status(sensor.coordinator):
        basic = getattr(data.get("status"), "basicVehicleStatus", None)
        origin = india_field_provenance(basic, "extendedData2", "ordinary")
        return {**origin, "operation": "not-charging status substituted as zero"}
    origin = india_field_provenance(source, field)
    if field in ("power", "bmsPackCrnt"):
        inputs = {name: india_field_provenance(source, name)
                  for name in (("bmsPackVol", "bmsPackCrnt", "bmsChrgSts") if field == "power"
                               else ("bmsPackCrnt", "bmsChrgSts"))}
        return {"source": "derived", "measurement_time": origin.get("measurement_time"),
                "operation": "current=1000-raw_current*current_factor; power=current*raw_voltage*voltage_factor/1000",
                "method": "inactive-state zero and noise clamping",
                "current_factor": getattr(sensor, "_factor", CHARGING_CURRENT_FACTOR),
                "voltage_factor": CHARGING_VOLTAGE_FACTOR, "inputs": inputs}
    return {**origin, "factor": getattr(sensor, "_factor", None),
            "energy_correction": (getattr(sensor.coordinator, "charging_capacity_correction", None)
                                  if field in ENERGY_CORRECTION_FIELDS else None)}


# Shown by Charging Status when the charging data is missing and the car's
# status says it isn't charging: whether it finished, stopped or was
# unplugged isn't known.
NOT_CHARGING_STATUS = state_keys.NOT_CHARGING
# Shown by Charging Status when the charging data is missing and the car's
# status says it's charging (#520): AC or DC isn't known.
CHARGING_PER_STATUS = state_keys.CHARGING

# State values are translation keys from 2.0.0 (state_keys.py), so a code the
# integration doesn't know reads "Unknown" rather than "Unknown (11)". The code
# goes to the log instead, once per sensor and code, so a new one still gets
# noticed.
_UNKNOWN_CODES_LOGGED: set = set()


def _unknown_code(sensor_name, code):
    """Log an unrecognised code once, and return the "unknown" state."""
    if (sensor_name, code) not in _UNKNOWN_CODES_LOGGED:
        _UNKNOWN_CODES_LOGGED.add((sensor_name, code))
        LOGGER.warning(
            "%s: the car reported code %s, which this version doesn't know. "
            "Shown as Unknown; please mention it on GitHub.",
            sensor_name,
            code,
        )
    return state_keys.UNKNOWN


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up MG SAIC sensors."""
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]

    try:
        if not coordinator.data.get("info"):
            LOGGER.error("Failed to retrieve vehicle info.")
            return

        vin_info = coordinator.vin_info
        vehicle_type = coordinator.vehicle_type

        sensors = [
            # Basic Vehicle Sensors
            SAICMGVehicleSensor(
                coordinator,
                entry,
                "Ancillary Battery Voltage",
                "batteryVoltage",
                "basicVehicleStatus",
                SensorDeviceClass.VOLTAGE,
                UnitOfElectricPotential.VOLT,
                "mdi:car-battery",
                "measurement",
                DATA_DECIMAL_CORRECTION,
                "status",
            ),
            SAICMGVehicleDetailSensor(
                coordinator,
                entry,
                "Brand",
                "brandName",
                "info",
            ),
            SAICMGVehicleSensor(
                coordinator,
                entry,
                "Exterior Temperature",
                "exteriorTemperature",
                "basicVehicleStatus",
                SensorDeviceClass.TEMPERATURE,
                UnitOfTemperature.CELSIUS,
                "mdi:thermometer",
                "measurement",
                1.0,
                "status",
            ),
            SAICMGVehicleSensor(
                coordinator,
                entry,
                "Interior Temperature",
                "interiorTemperature",
                "basicVehicleStatus",
                SensorDeviceClass.TEMPERATURE,
                UnitOfTemperature.CELSIUS,
                "mdi:thermometer",
                "measurement",
                1.0,
                "status",
            ),
            SAICMGLastKeySeenSensor(
                coordinator,
                entry,
                "Last Key Seen",
                "mdi:key",
            ),
            SAICMGTimestampSensor(
                coordinator,
                entry,
                "Last Powered On",
                "last_powered_on",
                SensorDeviceClass.TIMESTAMP,
                "mdi:power-on",
                "last_powered_on_time",
            ),
            SAICMGTimestampSensor(
                coordinator,
                entry,
                "Last Powered Off",
                "last_powered_off",
                SensorDeviceClass.TIMESTAMP,
                "mdi:power-off",
                "last_powered_off_time",
            ),
            SAICMGLastUpdateSensor(
                coordinator,
                entry,
                "Last Update Time",
                SensorDeviceClass.TIMESTAMP,
                None,
                "mdi:update",
                None,
                None,
            ),
            SAICMGTimestampSensor(
                coordinator,
                entry,
                "Last Vehicle Activity",
                "last_vehicle_activity",
                SensorDeviceClass.TIMESTAMP,
                "mdi:car-clock",
                "last_vehicle_activity",
            ),
            SAICMGMileageSensor(
                coordinator,
                entry,
                "Mileage",
                "mileage",
                "basicVehicleStatus",
                "rvsChargeStatus",
                SensorDeviceClass.DISTANCE,
                UnitOfLength.KILOMETERS,
                "mdi:counter",
                "total_increasing",
                DATA_DECIMAL_CORRECTION,
                "status",
            ),
            SAICMGNextUpdateSensor(
                coordinator,
                entry,
                "Next Update Time",
                SensorDeviceClass.TIMESTAMP,
                None,
                "mdi:update",
                None,
                None,
            ),
            SAICMGVehicleDetailSensor(
                coordinator,
                entry,
                "Model",
                "modelName",
                "info",
            ),
            SAICMGVehicleDetailSensor(
                coordinator,
                entry,
                "Model Year",
                "modelYear",
                "info",
            ),
            SAICMGVINSensor(
                coordinator,
                entry,
            ),
            SAICMGVehicleSensor(
                coordinator,
                entry,
                "Power Mode",
                "powerMode",
                "basicVehicleStatus",
                None,
                None,
                "mdi:power-settings",
                None,
                1.0,
                "status",
            ),
            SAICMGVehicleSpeedSensor(
                coordinator,
                entry,
                "Speed",
                "speed",
                "gpsPosition",
                SensorDeviceClass.SPEED,
                UnitOfSpeed.KILOMETERS_PER_HOUR,
                "mdi:speedometer",
                "measurement",
                DATA_DECIMAL_CORRECTION,
                "status",
            ),
            SAICMGTyrePressureSensor(
                coordinator,
                entry,
                "Tyre Pressure Front Left",
                "frontLeftTyrePressure",
                "basicVehicleStatus",
                SensorDeviceClass.PRESSURE,
                UnitOfPressure.BAR,
                "mdi:car-tire-alert",
                "measurement",
                PRESSURE_TO_BAR,
                "status",
            ),
            SAICMGTyrePressureSensor(
                coordinator,
                entry,
                "Tyre Pressure Front Right",
                "frontRightTyrePressure",
                "basicVehicleStatus",
                SensorDeviceClass.PRESSURE,
                UnitOfPressure.BAR,
                "mdi:car-tire-alert",
                "measurement",
                PRESSURE_TO_BAR,
                "status",
            ),
            SAICMGTyrePressureSensor(
                coordinator,
                entry,
                "Tyre Pressure Rear Left",
                "rearLeftTyrePressure",
                "basicVehicleStatus",
                SensorDeviceClass.PRESSURE,
                UnitOfPressure.BAR,
                "mdi:car-tire-alert",
                "measurement",
                PRESSURE_TO_BAR,
                "status",
            ),
            SAICMGTyrePressureSensor(
                coordinator,
                entry,
                "Tyre Pressure Rear Right",
                "rearRightTyrePressure",
                "basicVehicleStatus",
                SensorDeviceClass.PRESSURE,
                UnitOfPressure.BAR,
                "mdi:car-tire-alert",
                "measurement",
                PRESSURE_TO_BAR,
                "status",
            ),
        ]

        if getattr(entry, "data", {}).get("region") == REGION_INDIA:
            if getattr(vin_info, "series", None):
                sensors.append(
                    SAICMGVehicleDetailSensor(
                        coordinator,
                        entry,
                        "Series",
                        "series",
                        "info",
                    )
                )
            if getattr(vin_info, "colorName", None):
                sensors.append(
                    SAICMGVehicleDetailSensor(
                        coordinator,
                        entry,
                        "Colour",
                        "colorName",
                        "info",
                    )
                )

        if vehicle_type in ["PHEV", "HEV", "ICE"]:
            # PHEV, HEV, ICE Sensors
            sensors.append(
                SAICMGVehicleSensor(
                    coordinator,
                    entry,
                    "Fuel Level",
                    "fuelLevelPrc",
                    "basicVehicleStatus",
                    SensorDeviceClass.BATTERY,
                    PERCENTAGE,
                    "mdi:gas-station",
                    "measurement",
                    1.0,
                    "status",
                ),
            )

            sensors.append(
                SAICMGVehicleSensor(
                    coordinator,
                    entry,
                    "Fuel Range",
                    "fuelRange",
                    "basicVehicleStatus",
                    SensorDeviceClass.DISTANCE,
                    UnitOfLength.KILOMETERS,
                    "mdi:gas-station",
                    "measurement",
                    DATA_DECIMAL_CORRECTION,
                    "status",
                ),
            )

        if vehicle_type in ["BEV", "PHEV", "HEV"]:
            # BEV, PHEV, HEV Sensors
            sensors.append(
                SAICMGElectricRangeSensor(
                    coordinator,
                    entry,
                    "Electric Range",
                    "fuelRangeElec",
                    "basicVehicleStatus",
                    "rvsChargeStatus",
                    SensorDeviceClass.DISTANCE,
                    UnitOfLength.KILOMETERS,
                    "mdi:car-electric",
                    "measurement",
                    DATA_DECIMAL_CORRECTION,
                    "status",
                ),
            )

            # SOC may come from ordinary status or the charging endpoint.
            #
            # HEV is included here (issue #318): the MG3 Hybrid+ is a
            # self-charging hybrid with no charge port, so it has no
            # meaningful charging-endpoint data, but basicVehicleStatus.
            # extendedData1 was confirmed to independently track its HV
            # battery SoC (values fell from 78 -> 73 across polls while
            # driving). Gating HEV and PHEV on STATE_OF_CHARGE_NON_BEV rather
            # than adding it unconditionally keeps this off the India backend,
            # where extendedData1 is repurposed to carry fuel_level rather than
            # battery SoC. India advertises CHARGING_DATA (its charging frame
            # carries a real bmsPackSOCDsp), but the SOC sensor falls back to
            # extendedData1 whenever that frame is missing, so the gate has to
            # be the narrower feature and not CHARGING_DATA.
            if (
                vehicle_type in ["BEV", "PHEV", "HEV"]
                and coordinator.backend_supports(Feature.STATE_OF_CHARGE)
                and (
                    vehicle_type == "BEV"
                    or coordinator.backend_supports(Feature.STATE_OF_CHARGE_NON_BEV)
                )
            ):
                sensors.append(
                    SAICMGSOCSensor(
                        coordinator,
                        entry,
                        "State of Charge",
                        "extendedData1",
                        "bmsPackSOCDsp",
                        "basicVehicleStatus",
                        SensorDeviceClass.BATTERY,
                        PERCENTAGE,
                        "mdi:battery",
                        "measurement",
                        "charging",
                    )
                )

            # Battery capacity is only available from the separate charging
            # endpoint. HEVs do not expose that endpoint, and India does not
            # advertise it even though India BEVs report SOC in status.
            if vehicle_type in ["BEV", "PHEV"] and coordinator.backend_supports(
                Feature.CHARGING_DATA
            ):
                sensors.append(
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Total Battery Capacity",
                        "totalBatteryCapacity",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        "mdi:battery-high",
                        "total",
                        DATA_DECIMAL_CORRECTION,
                        "rvsChargeStatus",
                        "charging",
                    )
                )

        if vehicle_type in ["BEV", "PHEV"] and coordinator.backend_supports(
            Feature.CHARGING_DATA
        ):
            # BEV, PHEV Sensors
            sensors.extend(
                [
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Added Electric Range",
                        "chrgngAddedElecRng",
                        SensorDeviceClass.DISTANCE,
                        UnitOfLength.KILOMETERS,
                        "mdi:map-marker-distance",
                        "measurement",
                        # Whole km, not tenths. @tabannis confirmed his IM5's
                        # 188 was 188 km from an overnight charge, not 18.8
                        # (#326). Consistent with the rest of chrgMgmtData:
                        # imcuVehElecRng and clstrElecRngToEPT are whole km
                        # there, while the tenths-scaled fuelRangeElec lives
                        # in rvsChargeStatus. The old x0.1 was inherited from
                        # the surrounding fields and never verified, because
                        # every car we could check reported 0.
                        1.0,
                        "chrgMgmtData",
                        "charging",
                    ),
                    SAICMGChargingCurrentSensor(
                        coordinator,
                        entry,
                        "Charging Current",
                        "bmsPackCrnt",
                        SensorDeviceClass.CURRENT,
                        "A",
                        "mdi:current-ac",
                        "measurement",
                        CHARGING_CURRENT_FACTOR,
                        "chrgMgmtData",
                        "charging",
                    ),
                ]
            )

            if coordinator.supports_charging_current_limit:
                sensors.append(
                    SAICMGChargingCurrentLimitSensor(
                        coordinator,
                        entry,
                        "Charging Current Limit",
                        "bmsAltngChrgCrntDspCmd",
                        None,
                        None,
                        "mdi:current-ac",
                        None,
                        1.0,
                        "chrgMgmtData",
                        "charging",
                    )
                )

            sensors.extend(
                [
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Charging Duration",
                        "chargingDuration",
                        SensorDeviceClass.DURATION,
                        UnitOfTime.MINUTES,
                        "mdi:timer-outline",
                        "measurement",
                        SECONDS_TO_MINUTES,
                        "rvsChargeStatus",
                        "charging",
                    ),
                    SAICMGChargingPowerSensor(
                        coordinator,
                        entry,
                        "Charging Power",
                        SensorDeviceClass.POWER,
                        UnitOfPower.KILO_WATT,
                        "mdi:flash",
                        "measurement",
                        "chrgMgmtData",
                        "charging",
                    ),
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Charging Status",
                        "bmsChrgSts",
                        None,
                        None,
                        "mdi:battery-charging",
                        None,
                        1.0,
                        "chrgMgmtData",
                        "charging",
                    ),
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Charging Voltage",
                        "bmsPackVol",
                        SensorDeviceClass.VOLTAGE,
                        UnitOfElectricPotential.VOLT,
                        "mdi:flash",
                        "measurement",
                        CHARGING_VOLTAGE_FACTOR,
                        "chrgMgmtData",
                        "charging",
                    ),
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Estimated Range After Charging",
                        # Was bmsEstdElecRng, which does not track a projected
                        # range: on an MGS6 at 57% SOC with 285 km showing and
                        # an 80% target it reported 761 km — nearly double the
                        # ~400 km projection, and beyond what the car does on a
                        # full charge. imcuChrgngEstdElecRng read 410 against a
                        # 398 km projection on the same car (#262).
                        "imcuChrgngEstdElecRng",
                        SensorDeviceClass.DISTANCE,
                        UnitOfLength.KILOMETERS,
                        "mdi:map-marker-distance",
                        "measurement",
                        1.0,
                        "chrgMgmtData",
                        "charging",
                    ),
                    SAICMGInstantPowerSensor(
                        coordinator,
                        entry,
                        "Instant Power",
                        SensorDeviceClass.POWER,
                        UnitOfPower.KILO_WATT,
                        "mdi:lightning-bolt-circle",
                        "measurement",
                        "chrgMgmtData",
                        "charging",
                    ),
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Mileage Since Last Charge",
                        "mileageSinceLastCharge",
                        SensorDeviceClass.DISTANCE,
                        UnitOfLength.KILOMETERS,
                        "mdi:map-marker-distance",
                        "measurement",
                        DATA_DECIMAL_CORRECTION,
                        "rvsChargeStatus",
                        "charging",
                    ),
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Power Usage Since Last Charge",
                        "powerUsageSinceLastCharge",
                        SensorDeviceClass.ENERGY,
                        UnitOfEnergy.KILO_WATT_HOUR,
                        "mdi:flash",
                        "total_increasing",
                        DATA_DECIMAL_CORRECTION,
                        "rvsChargeStatus",
                        "charging",
                    ),
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Remaining Charging Time",
                        "chrgngRmnngTime",
                        SensorDeviceClass.DURATION,
                        UnitOfTime.MINUTES,
                        "mdi:timer-sand",
                        "measurement",
                        1.0,
                        "chrgMgmtData",
                        "charging",
                    ),
                ]
            )

            if coordinator.supports_target_soc:
                sensors.append(
                    SAICMGChargingSensor(
                        coordinator,
                        entry,
                        "Target SOC",
                        "bmsOnBdChrgTrgtSOCDspCmd",
                        SensorDeviceClass.BATTERY,
                        PERCENTAGE,
                        "mdi:battery-charging-100",
                        "measurement",
                        1.0,
                        "chrgMgmtData",
                        "charging",
                    )
                )

        if coordinator.has_heated_seats:
            sensors.extend(
                [
                    SAICMGHeatedSeatLevelSensor(
                        coordinator,
                        entry,
                        "Front Left Heated Seat Level",
                        "frontLeftSeatHeatLevel",
                        None,
                        None,
                        "mdi:car-seat-heater",
                        None,
                        None,
                        "basicVehicleStatus",
                        "status",
                    ),
                    SAICMGHeatedSeatLevelSensor(
                        coordinator,
                        entry,
                        "Front Right Heated Seat Level",
                        "frontRightSeatHeatLevel",
                        None,
                        None,
                        "mdi:car-seat-heater",
                        None,
                        None,
                        "basicVehicleStatus",
                        "status",
                    ),
                ]
            )

            # Rear seats: same gating as the rear seat switches (switch.py) --
            # the user's "Has Rear Heated Seats" option, and a backend that
            # supports rear seats (India's doesn't). The car reports the rear
            # seats whatever turned them on: HA, the iSmart app, or the button
            # in the car. They are on/off only (no levels in the app or the
            # car), so these sensors read On/Off.
            if coordinator.has_rear_heated_seats and coordinator.backend_supports(
                Feature.HEATED_SEATS_REAR
            ):
                sensors.extend(
                    SAICMGHeatedSeatLevelSensor(
                        coordinator,
                        entry,
                        name,
                        field,
                        None,
                        None,
                        "mdi:car-seat-heater",
                        None,
                        None,
                        "basicVehicleStatus",
                        "status",
                        on_off=True,
                    )
                    for name, field in (
                        ("Rear Left Heated Seat Status", "secondRowLeftSeatHeatLevel"),
                        ("Rear Right Heated Seat Status", "secondRowRightSeatHeatLevel"),
                    )
                )

        if coordinator.has_battery_heating and coordinator.backend_supports(
            Feature.BATTERY_HEATING
        ):
            sensors.append(
                SAICMGChargingSensor(
                    coordinator,
                    entry,
                    "Battery Heating Status",
                    "bmsPTCHeatResp",
                    None,
                    None,
                    "mdi:heat-wave",
                    None,
                    1.0,
                    "chrgMgmtData",
                    "charging",
                ),
            )

        if coordinator.has_steering_wheel_heat and coordinator.backend_supports(
            Feature.STEERING_WHEEL_HEAT
        ):
            sensors.append(
                SAICMGSteeringWheelHeatSensor(
                    coordinator,
                    entry,
                    "Steering Wheel Heat",
                    "steeringHeatLevel",
                    None,
                    None,
                    "mdi:steering",
                    None,
                    "basicVehicleStatus",
                    "status",
                ),
            )

        # Add sensors
        # Trip & efficiency statistics (#301). "Last Trip *" populate when a
        # drive ends (power-off); the electric/fuel split follows the drivetrain.
        sensors.append(
            SAICMGLastTripSensor(
                coordinator,
                entry,
                "Last Trip Distance",
                "distance_km",
                SensorDeviceClass.DISTANCE,
                UnitOfLength.KILOMETERS,
                "mdi:map-marker-distance",
                "measurement",
                with_attributes=True,
            )
        )
        # The car's own distance for the journey in progress, or the last
        # one (#408). Only where the car reports the field at all.
        if SAICMGJourneyDistanceSensor.reported_by(coordinator):
            sensors.append(SAICMGJourneyDistanceSensor(coordinator, entry))
        if vehicle_type in ["BEV", "PHEV"]:
            sensors.append(
                SAICMGLastTripSensor(
                    coordinator,
                    entry,
                    "Last Trip Efficiency",
                    "efficiency_km_per_kWh",
                    ENERGY_DISTANCE_DEVICE_CLASS,
                    "km/kWh",
                    "mdi:gauge",
                    "measurement",
                    with_attributes=True,
                )
            )
            if coordinator.backend_supports(Feature.CHARGING_DATA):
                sensors.append(
                    SAICMGEfficiencySinceChargeSensor(coordinator, entry)
                )
                # The same split into driving and parked (MG IM6 owner, Oct
                # 2026: 18 hours parked counted against 26 km).
                sensors.append(
                    SAICMGDrivingEfficiencySinceChargeSensor(coordinator, entry)
                )
                sensors.append(SAICMGParkedEnergySinceChargeSensor(coordinator, entry))
                # How much energy the last charge put IN (#262) — measured
                # across the session, since the API only reports energy taken
                # back out afterwards.
                sensors.append(SAICMGLastChargeEnergySensor(coordinator, entry))
                # Measured rather than estimated, when ticked in Configure.
                if getattr(coordinator, "measured_charge_energy_sensor", False):
                    sensors.append(SAICMGMeasuredChargeEnergySensor(coordinator, entry))
                # The battery's usable capacity, measured from big charges and
                # averaged, to watch for battery fade.
                sensors.append(SAICMGMeasuredBatteryCapacitySensor(coordinator, entry))
                # That capacity as a % of the car's own early figure (or of an
                # official health reading), to watch for battery fade.
                sensors.append(SAICMGBatteryHealthSensor(coordinator, entry))
                # How much energy is in the battery right now (kWh).
                sensors.append(SAICMGBatteryEnergySensor(coordinator, entry))
                sensors.append(SAICMGLastChargeRangeSensor(coordinator, entry))
                # How long the last charge spent charging, pauses left out
                # (#262). Its own sensor so it has a unit: the same figure
                # as an attribute is a bare number of seconds.
                sensors.append(SAICMGLastChargeDurationSensor(coordinator, entry))
                # The same figure while the charge is still going: counts
                # up across the car's pauses, then holds the total (#262).
                sensors.append(
                    SAICMGChargeSessionDurationSensor(coordinator, entry)
                )
                # When the charge in progress should finish, as a clock time,
                # like the iSmart app's Completion Time.
                sensors.append(SAICMGChargingCompletionTimeSensor(coordinator, entry))
                # Extra charging readings, only on models where the scale of
                # each has been checked against a real charge (#408): the
                # factors live in the vehicle profile, and no factor means no
                # sensor.
                sensors.extend(profile_charging_sensors(coordinator, entry))
                # V2L readings, with the Has V2L option.
                sensors.extend(v2l_sensors(coordinator, entry))
                # Charging endpoint freshness (#262). Gated here, alongside
                # every other charging-data entity, so it matches
                # coordinator.charging_data_applies (the fetch's own gate).
                sensors.append(
                    SAICMGChargingDataFreshnessSensor(
                        coordinator, entry, vin_info, vin_info.vin
                    )
                )
                sensors.append(
                    SAICMGChargingDataLastUpdatedSensor(
                        coordinator, entry, vin_info, vin_info.vin
                    )
                )
            # SOC/odometer-based alternative — independent of the
            # since-charge counter fields, so available on every BEV/PHEV
            # regardless of whether those fields are reliable or populated
            # at all on this car (#301).
            sensors.append(SAICMGEfficiencySinceResetSensor(coordinator, entry))
        if vehicle_type in ["ICE", "HEV", "PHEV"]:
            sensors.append(
                SAICMGLastTripSensor(
                    coordinator,
                    entry,
                    "Last Trip Fuel Economy",
                    "fuel_consumption_L_per_100km",
                    None,
                    "L/100km",
                    "mdi:gas-station",
                    "measurement",
                    with_attributes=True,
                )
            )
        sensors.append(SAICMGVehicleReachabilitySensor(coordinator, entry, vin_info, vin_info.vin))
        sensors.append(SAICMGDataFreshnessSensor(coordinator, entry, vin_info, vin_info.vin))
        sensors.append(SAICMGClimateModeSensor(coordinator, entry, vin_info, vin_info.vin))
        # Real-time push: which way updates are arriving, and when the last
        # push did. Always added where the backend has push, so the first
        # shows "off" (and why) while the option is off.
        if coordinator.backend_supports(Feature.PUSH_NOTIFICATIONS):
            sensors.append(SAICMGPushStatusSensor(coordinator, entry))
            sensors.append(SAICMGLastPushSensor(coordinator, entry))
            sensors.append(SAICMGLastStartPushSensor(coordinator, entry))
            sensors.append(SAICMGLastChargingFinishedPushSensor(coordinator, entry))

        async_add_entities(sensors)

    except Exception as e:
        LOGGER.error("Error setting up MG SAIC sensors: %s", e)


# GENERAL VEHICLE DETAIL SENSORS
class SAICMGMileageSensor(CoordinatorEntity, SensorEntity):
    """Sensor for Mileage, uses data from both VehicleStatusResp and ChrgMgmtDataResp."""

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        status_type,
        charging_status_type,
        device_class,
        unit,
        icon,
        state_class,
        factor,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._status_type = status_type
        self._charging_status_type = charging_status_type
        self._factor = factor
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}"

        self._device_info = create_device_info(coordinator, entry.entry_id)
        self._vehicle_type = coordinator.vehicle_type

        # Retain last valid mileage so the sensor never drops to Unknown or 0
        # when the API is unavailable or returns an invalid response. Mileage is
        # monotonically increasing — it should never go backwards or to zero.
        self._last_valid_mileage: float | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available.

        The sensor remains available as long as we have a last known value,
        even if the current API poll failed — this prevents utility meters and
        other helpers that depend on this sensor from resetting to 0.

        For HEV vehicles, charging data is never fetched (the coordinator only
        fetches it for BEV/PHEV), so availability must not depend on it.
        Mileage for HEV comes from basicVehicleStatus which is always present.

        Likewise, some backends (e.g. India) never fetch charging data at all
        because they have no charging endpoint (INDIA_FEATURES omits
        CHARGING_DATA). For those, a BEV/PHEV must not require charging data
        either — the odometer comes from basicVehicleStatus, so requiring
        charging would leave the sensor permanently unavailable (#283).

        A BEV/PHEV whose status carries a good odometer doesn't need charging
        data either. Charging data was required before any value was held,
        so a restart during a charging-data outage (SAIC, 20 Oct 2026) left
        the sensor unavailable until charging data came back, even with the
        odometer sitting in the status. Charging data is still needed where
        the status odometer is missing or stuck at 6553.5 km (#280).
        """
        if self._last_valid_mileage is not None:
            return True
        # No retained value yet — fall back to standard availability check
        if self._vehicle_type == "ICE":
            return (
                self.coordinator.last_update_success
                and self.coordinator.data.get("status") is not None
            )
        elif self._vehicle_type == "HEV":
            # HEV mileage comes from status only — charging data is not fetched
            # for HEV vehicles so must not be required here.
            return (
                self.coordinator.last_update_success
                and self.coordinator.data.get("status") is not None
            )
        elif self._vehicle_type in ["PHEV", "BEV"]:
            base_available = (
                self.coordinator.last_update_success
                and self.coordinator.data.get("status") is not None
            )
            # Only require charging data when the backend actually provides a
            # charging endpoint. Backends without one (India) deliver the
            # odometer via status alone, so gating on charging would deadlock
            # the sensor into permanent unavailability (#283).
            if not self.coordinator.backend_supports(Feature.CHARGING_DATA):
                return base_available
            return base_available and (
                self.coordinator.data.get("charging") is not None
                or self._status_mileage() is not None
            )
        else:
            return False

    def _status_mileage(self):
        """The odometer from the vehicle status, or None if it isn't usable."""
        data = self.coordinator.data.get("status")
        status_data = getattr(data, self._status_type, None) if data else None
        mileage = getattr(status_data, self._field, None) if status_data else None
        if mileage is None or mileage <= 0 or mileage == MILEAGE_UINT16_SATURATION:
            return None
        return mileage * self._factor

    @property
    def native_value(self):
        # First, try to get mileage from VehicleStatusResp
        status = self.coordinator.data.get("status")
        basic = getattr(status, "basicVehicleStatus", None)
        charging = self.coordinator.data.get("charging")
        if india_measurements(basic, charging):
            value, origin = india_measurement(basic, charging, "odometer", provenance=True)
            if value is not None and (self._last_valid_mileage is None or value >= self._last_valid_mileage) and india_not_older(origin, getattr(self, "_india_origin", None)):
                self._last_valid_mileage = value
                self._india_origin = origin
                self._india_measurement_time = origin.get("measurement_time")
            return self._last_valid_mileage

        data = self.coordinator.data.get("status")
        mileage = None
        if data:
            status_data = getattr(data, self._status_type, None)
            if status_data:
                mileage = getattr(status_data, self._field, None)
                # Reject zero, None, and any negative value (includes -128 sentinel).
                # Mileage is always a positive, monotonically increasing odometer
                # reading — any value <= 0 is invalid API data.
                # Also reject the uint16 saturation value (65535): basicVehicleStatus
                # mileage is a 16-bit field that sticks at 65535 once the odometer
                # passes 6553.5 km (#280). Rejecting it here falls through to the
                # wider ChrgMgmtData.mileage field below, which holds the real value.
                if (
                    mileage is None
                    or mileage <= 0
                    or mileage == MILEAGE_UINT16_SATURATION
                ):
                    if mileage == MILEAGE_UINT16_SATURATION:
                        LOGGER.debug(
                            "Mileage from status is saturated (%s); falling back "
                            "to charging-data odometer",
                            MILEAGE_UINT16_SATURATION,
                        )
                    mileage = None
                else:
                    mileage = mileage * self._factor

        # If mileage is None or invalid, try to get from ChrgMgmtDataResp
        if mileage is None:
            charging_data = self.coordinator.data.get("charging")
            if charging_data:
                charging_status_data = getattr(
                    charging_data, self._charging_status_type, None
                )
                if charging_status_data:
                    mileage = getattr(charging_status_data, self._field, None)
                    if mileage is None or mileage <= 0:
                        mileage = None
                    else:
                        mileage = mileage * self._factor

        if mileage is not None:
            # Only update retained value if the new reading is >= the last known
            # value — prevents a bad API response from moving mileage backwards.
            if (
                self._last_valid_mileage is None
                or mileage >= self._last_valid_mileage
            ):
                self._last_valid_mileage = mileage
            return self._last_valid_mileage

        # API gave nothing valid — return last known value to hold steady
        if self._last_valid_mileage is not None:
            LOGGER.debug(
                "Mileage sensor %s: API returned no valid data, "
                "retaining last known value %.1f",
                self._name,
                self._last_valid_mileage,
            )
            return self._last_valid_mileage

        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def extra_state_attributes(self):
        if not is_india_backend(getattr(self.coordinator, "client", None)):
            return super().extra_state_attributes
        return _india_state_attributes(self)


class SAICMGVehicleSensor(CoordinatorEntity, SensorEntity):
    """Representation of a MG SAIC vehicle sensor."""

    # Fields where 0 is a legitimate value and must NOT be treated as invalid.
    # These are either enums (powerMode=0 means "Off") or percentage-like values
    # where zero is a real reading.
    _ZERO_VALID_FIELDS = {"powerMode", "fuelLevelPrc", "lastKeySeen"}

    # Fields that produce mapped string values — retain the last mapped string
    # rather than a numeric value.
    _MAPPED_FIELDS = {"powerMode"}

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        status_type,
        device_class,
        unit,
        icon,
        state_class,
        factor,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._status_type = status_type
        self._factor = factor
        self._data_type = data_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Per-field retention for temperature fields (keyed by field name so a
        # single class instance cannot cross-contaminate different sensors).
        self._last_valid_temperature: dict[str, float] = {}
        self._last_valid_temperature_ts: dict[str, datetime] = {}
        self._temp_spike_skipped: dict[str, bool] = {}

        # Generic last-known-good value for all other retainable numeric fields.
        # Mapped/string fields use _last_valid_mapped instead.
        self._last_valid_value: float | None = None
        self._last_valid_mapped: str | None = None
        if field == "powerMode":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = state_keys.POWER_MODE_OPTIONS

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        # If we have any retained value, keep the sensor available so dependant
        # automations/helpers do not lose their reference.
        if self._field in ["interiorTemperature", "exteriorTemperature"]:
            if self._last_valid_temperature.get(self._field) is not None:
                return True
        elif self._field in self._MAPPED_FIELDS:
            if self._last_valid_mapped is not None:
                return True
        else:
            if self._last_valid_value is not None:
                return True

        required_data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and required_data is not None

    @property
    def native_value(self):
        data = self.coordinator.data.get(self._data_type)
        if data:
            if self._data_type == "status":
                status_data = getattr(data, self._status_type, None)
                if status_data:
                    raw_value = getattr(status_data, self._field, None)
                    if raw_value is not None:
                        # -128 is the SAIC sentinel for "no valid data".
                        if raw_value == -128:
                            if self._field in [
                                "interiorTemperature",
                                "exteriorTemperature",
                            ]:
                                LOGGER.debug(
                                    "Sensor %s has invalid temperature value -128, "
                                    "retaining last valid value",
                                    self._name,
                                )
                                return self._last_valid_temperature.get(self._field)
                            else:
                                # Return last known numeric value if we have one,
                                # otherwise None — either way avoids -12.8 etc.
                                if self._last_valid_value is not None:
                                    LOGGER.debug(
                                        "Sensor %s: sentinel -128 received, "
                                        "retaining last known value %.2f",
                                        self._name,
                                        self._last_valid_value,
                                    )
                                    return self._last_valid_value
                                return None

                        # --- Temperature fields ---
                        if self._field in [
                            "interiorTemperature", "exteriorTemperature"
                        ]:
                            # Reject physically implausible readings. SAIC emits
                            # -128 as its "no data" sentinel (already handled
                            # above) but also occasionally other out-of-range
                            # garbage; retain the last valid reading rather than
                            # display nonsense.
                            if not (-60 <= raw_value <= 100):
                                LOGGER.debug(
                                    "Sensor %s: implausible temperature %s — "
                                    "retaining last valid value",
                                    self._name,
                                    raw_value,
                                )
                                return self._last_valid_temperature.get(self._field)
                            computed = raw_value * self._factor
                            # Transient-spike guard (#277). Reject a reading
                            # whose change from the last accepted value is
                            # implausible for the time elapsed (rate-based, so it
                            # also catches a small delta over a tiny interval —
                            # e.g. two readings 15 ms apart walking 19°C -> 13°C).
                            # Only ONE reading is skipped; the next is always
                            # accepted, so a genuine change is delayed at most one
                            # poll and never permanently hidden.
                            last = self._last_valid_temperature.get(self._field)
                            if last is not None and computed == last:
                                # Unchanged reading — return it without disturbing
                                # the change timestamp (so "elapsed" measures time
                                # since the value last actually changed, not since
                                # this property was last evaluated).
                                return computed
                            last_ts = self._last_valid_temperature_ts.get(self._field)
                            now = datetime.now(timezone.utc)
                            if (
                                last is not None
                                and last_ts is not None
                                and not self._temp_spike_skipped.get(self._field)
                            ):
                                elapsed = max((now - last_ts).total_seconds(), 0.0)
                                max_change = (
                                    TEMP_SPIKE_BASE_TOLERANCE_C
                                    + TEMP_SPIKE_MAX_RATE_C_PER_S * elapsed
                                )
                                if abs(computed - last) > max_change:
                                    LOGGER.debug(
                                        "Sensor %s: implausible temperature change "
                                        "%.1f°C→%.1f°C in %.2fs (max %.1f°C) — "
                                        "skipping one reading",
                                        self._name,
                                        last,
                                        computed,
                                        elapsed,
                                        max_change,
                                    )
                                    self._temp_spike_skipped[self._field] = True
                                    return last
                            self._temp_spike_skipped[self._field] = False
                            self._last_valid_temperature[self._field] = computed
                            self._last_valid_temperature_ts[self._field] = now
                            return computed

                        # --- Mapped / enum fields ---
                        if self._field == "powerMode":
                            mapped = state_keys.POWER_MODE_BY_CODE.get(raw_value)
                            if mapped is None:
                                mapped = _unknown_code(self._name, raw_value)
                            self._last_valid_mapped = mapped
                            return mapped

                        # --- Numeric fields ---
                        # Treat 0 as invalid for fields where it cannot occur
                        # in practice (e.g. tyre pressures, battery voltage,
                        # fuel range). Fields listed in _ZERO_VALID_FIELDS skip
                        # this guard.
                        if raw_value == 0 and self._field not in self._ZERO_VALID_FIELDS:
                            if self._last_valid_value is not None:
                                LOGGER.debug(
                                    "Sensor %s: zero value received (likely invalid), "
                                    "retaining last known value %.2f",
                                    self._name,
                                    self._last_valid_value,
                                )
                                return self._last_valid_value
                            return None

                        computed = raw_value * self._factor
                        if self._field == "batteryVoltage":
                            computed = corrected_aux_voltage(
                                computed, self._aux_voltage_correction()
                            )
                        self._last_valid_value = computed
                        return computed

            elif self._data_type == "charging":
                charging_data = getattr(data, self._status_type, None)
                if charging_data:
                    raw_value = getattr(charging_data, self._field, None)
                    if raw_value is not None:
                        if raw_value == -128:
                            if self._last_valid_value is not None:
                                return self._last_valid_value
                            return None
                        computed = raw_value * self._factor
                        self._last_valid_value = computed
                        return computed

            elif self._data_type == "info":
                vin_info = data[0]
                raw_value = getattr(vin_info, self._field, None)
                if raw_value is not None:
                    return raw_value

        # Fall through — return whatever we last retained
        if self._field in ["interiorTemperature", "exteriorTemperature"]:
            retained = self._last_valid_temperature.get(self._field)
            if retained is not None:
                LOGGER.debug(
                    "Sensor %s: no data from API, retaining last temperature %.1f",
                    self._name,
                    retained,
                )
            return retained
        if self._field in self._MAPPED_FIELDS:
            return self._last_valid_mapped
        if self._last_valid_value is not None:
            LOGGER.debug(
                "Sensor %s: no data from API, retaining last value %.2f",
                self._name,
                self._last_valid_value,
            )
            return self._last_valid_value
        return None

    def _aux_voltage_correction(self):
        """This model's 12 V correction, (slope, offset), or None."""
        return getattr(self.coordinator, "aux_battery_voltage_correction", None)

    @property
    def extra_state_attributes(self):
        """What the car itself reported, where the 12 V figure is corrected.

        Only on the Ancillary Battery Voltage sensor of a model with a
        correction; nothing on any other sensor.
        """
        if self._field != "batteryVoltage":
            return None
        correction = self._aux_voltage_correction()
        if not correction:
            return None
        attrs = {
            "corrected": True,
            "correction": f"reported x {correction[0]} + {correction[1]}",
        }
        data = self.coordinator.data.get(self._data_type) if self.coordinator.data else None
        basic = getattr(data, self._status_type, None) if data else None
        raw = getattr(basic, self._field, None) if basic else None
        if (
            isinstance(raw, (int, float))
            and not isinstance(raw, bool)
            and raw not in (0, -128)
        ):
            attrs["reported_voltage"] = round(raw * self._factor, 2)
        return attrs

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGVehicleDetailSensor(CoordinatorEntity, SensorEntity):
    """Representation of a sensor for MG SAIC vehicle details.

    NOTE: No value retention applied — Brand, Model, Model Year are static
    metadata fields that are either present or not.  Retaining a stale name
    would never cause problems in practice, but it also adds no real benefit.
    """

    def __init__(self, coordinator, entry, name, field, data_type):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}"

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        required_data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and required_data is not None

    @property
    def native_value(self):
        data = self.coordinator.data.get(self._data_type)
        if data:
            vin_info = data[0]
            raw_value = getattr(vin_info, self._field, None)
            if raw_value is not None:
                # Apply profile override for fields known to be wrong in the API.
                # Currently only modelYear is overridden (e.g. MGS6 reports 2024
                # but launched in 2025 — there is no 2024 model year variant).
                if self._field == "modelYear":
                    override = getattr(self.coordinator, "model_year_override", None)
                    if override is not None:
                        return override
                return raw_value
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


# STATUS SENSORS
class SAICMGVINSensor(CoordinatorEntity, SensorEntity):
    """Sensor exposing the vehicle VIN.

    State: masked VIN — first 2 characters visible, middle 10 replaced with
    asterisks, last 5 visible. e.g. ``LS**********46986``.
    This keeps the manufacturer/region prefix and the unique suffix visible
    (enough to identify a specific car) without exposing the full VIN in
    dashboard screenshots, logs, or voice assistants.

    Extra state attribute ``vin_full``: the complete unmasked VIN for use
    in automations and HA services that require it as a parameter.
    """

    _attr_icon = "mdi:card-account-details"

    def __init__(self, coordinator, entry):
        """Initialise the VIN sensor."""
        super().__init__(coordinator)
        vin_info = coordinator.vin_info
        self._vin = vin_info.vin
        self._attr_unique_id = f"{entry.entry_id}_{vin_info.vin}_vin"
        use_translated_name(self, "VIN")
        self._device_info = create_device_info(coordinator, entry.entry_id)


    @property
    def native_value(self) -> str:
        """Return masked VIN as the sensor state.

        Format: first 2 chars + 10 asterisks + last 5 chars = 17 chars.
        Falls back to full VIN if the VIN is shorter than 17 characters
        (should never happen in practice but handled gracefully).
        """
        vin = self._vin
        if len(vin) == 17:
            return f"{vin[:2]}{'*' * 10}{vin[-5:]}"
        # Non-standard length — mask everything except last 4
        if len(vin) > 4:
            return f"{'*' * (len(vin) - 4)}{vin[-4:]}"
        return vin

    @property
    def extra_state_attributes(self) -> dict:
        """Expose the full unmasked VIN as an attribute.

        Use ``{{ state_attr('sensor.<name>_vin', 'vin_full') }}`` in
        automations and scripts that need to pass the VIN to HA services.
        """
        return {"vin_full": self._vin}

    @property
    def available(self) -> bool:
        """Always available — VIN is static metadata set at startup."""
        return True

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


# STATUS SENSORS
class SAICMGHeatedSeatLevelSensor(CoordinatorEntity, SensorEntity):
    """Sensor to monitor the current heating level of a heated seat.

    Retention note: 0 maps to "Off" which IS a valid/expected state, so we
    retain the last mapped string value (including "Off") rather than treating
    0 as a sentinel.  The sensor only falls back to the retained value when the
    API returns None or raises an exception.
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        device_class,
        unit,
        icon,
        state_class,
        factor=None,
        data_source="basicVehicleStatus",
        data_type="status",
        on_off=False,
    ):
        """Initialize the sensor.

        on_off: the seat only has on and off (the rear seats: the car reports
        1 when on, whatever level was sent), so report "On"/"Off" rather than
        mapping the raw value to Low/Medium/High.

        Either way the state is a key (state_keys.py), translated by the
        translation files: "off", "low", ... or "on"/"off".
        """
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._on_off = on_off
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = (
            state_keys.ON_OFF_OPTIONS if on_off else state_keys.SEAT_LEVEL_SENSOR_OPTIONS
        )
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._factor = factor
        self._data_source = data_source
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}_seat_heat_level"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Retain last mapped string value.  "Off" (raw=0) is a legitimate
        # reading so we always update the retained value when raw is not None.
        self._last_valid_level: str | None = None

    @property
    def unique_id(self):
        """Return the unique ID of the sensor."""
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_level is not None:
            return True
        data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and data is not None

    @property
    def native_value(self):
        """Return the mapped heating level value."""
        try:
            data = self.coordinator.data.get(self._data_type)
            if data:
                vehicle_status = getattr(data, self._data_source, None)
                if vehicle_status:
                    raw_value = getattr(vehicle_status, self._field, None)
                    if raw_value is not None:
                        if self._on_off:
                            mapped = state_keys.ON if raw_value > 0 else state_keys.OFF
                        else:
                            mapped = state_keys.SEAT_LEVEL_BY_CODE.get(raw_value)
                            if mapped is None:
                                mapped = _unknown_code(self._name, raw_value)
                        self._last_valid_level = mapped
                        return mapped
        except Exception as e:
            LOGGER.error("Error retrieving heated seat level for %s: %s", self._name, e)

        # Return last retained value (including "Off") when API gives nothing
        if self._last_valid_level is not None:
            LOGGER.debug(
                "Heated seat sensor %s: no data from API, retaining '%s'",
                self._name,
                self._last_valid_level,
            )
            return self._last_valid_level
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGSteeringWheelHeatSensor(CoordinatorEntity, SensorEntity):
    """Sensor to monitor the current state of the steering wheel heater.

    The iSmart app exposes steering wheel heat as a simple On/Off toggle.
    The API field steeringHeatLevel reflects the current state:
      0 = Off
      anything above 0 = On (the MGS6 and MG4 EV Urban report 3 when on)
    steeringWheelHeatFailureReason carries a fault code (0 = no fault).

    Retention: "Off" (raw=0) is a valid state — retained just like the
    heated seat sensor so the entity does not go Unknown on a bad poll.

    Control is the Heated Steering Wheel switch (switch.py), using the
    client's steering wheel command (rvcReqType 8, param 24), confirmed on
    an MGS6.
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        device_class,
        unit,
        icon,
        state_class,
        data_source="basicVehicleStatus",
        data_type="status",
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = state_keys.ON_OFF_OPTIONS
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._data_source = data_source
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_steering_wheel_heat"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Retain last mapped string value — "Off" (raw=0) is a legitimate
        # reading and is stored just like the heated seat sensor.
        self._last_valid_state: str | None = None

    @property
    def unique_id(self):
        """Return the unique ID of the sensor."""
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_state is not None:
            return True
        data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and data is not None

    @property
    def native_value(self):
        """Return the current steering wheel heat state."""
        try:
            data = self.coordinator.data.get(self._data_type)
            if data:
                vehicle_status = getattr(data, self._data_source, None)
                if vehicle_status:
                    raw_value = getattr(vehicle_status, self._field, None)
                    if raw_value is not None:
                        # Level is 0 = Off, and any positive value = On. Some
                        # cars report a heat level rather than a plain 1 (the
                        # MG4 EV URBAN reports 3 when active — #243), so treat
                        # anything above 0 as On rather than "Unknown".
                        try:
                            mapped = state_keys.ON if int(raw_value) > 0 else state_keys.OFF
                        except (TypeError, ValueError):
                            mapped = _unknown_code(self._name, raw_value)
                        self._last_valid_state = mapped
                        return mapped
        except Exception as e:
            LOGGER.error(
                "Error retrieving steering wheel heat state for %s: %s",
                self._name,
                e,
            )

        # Return last retained value when API gives nothing
        if self._last_valid_state is not None:
            LOGGER.debug(
                "Steering wheel heat sensor %s: no data from API, retaining '%s'",
                self._name,
                self._last_valid_state,
            )
            return self._last_valid_state
        return None

    @property
    def extra_state_attributes(self):
        """Expose the failure reason code as an extra attribute."""
        try:
            data = self.coordinator.data.get(self._data_type)
            if data:
                vehicle_status = getattr(data, self._data_source, None)
                if vehicle_status:
                    failure_reason = getattr(
                        vehicle_status, "steeringWheelHeatFailureReason", None
                    )
                    if failure_reason is not None:
                        return {"failure_reason": failure_reason}
        except Exception:
            pass
        return {}

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGElectricRangeSensor(CoordinatorEntity, SensorEntity):
    """Sensor for Electric Range, uses data from both RvsChargeStatus and VehicleStatusResp."""

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        status_type,
        charging_status_type,
        device_class,
        unit,
        icon,
        state_class,
        factor,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._status_type = status_type
        self._charging_status_type = charging_status_type
        self._factor = factor
        self._data_type = data_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Retain last valid range so the sensor does not drop to Unknown when
        # the API is temporarily unavailable. A range of 0 from the API is
        # treated as invalid (the car is not actually dead) and ignored.
        self._last_valid_range: float | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_range is not None:
            return True
        return self.coordinator.last_update_success and (
            self.coordinator.data.get("charging") is not None
            or self.coordinator.data.get("status") is not None
        )

    @property
    def native_value(self):
        """Return the electric range value, prioritizing charging data."""
        status = self.coordinator.data.get("status")
        basic = getattr(status, "basicVehicleStatus", None)
        charging = self.coordinator.data.get("charging")
        if india_measurements(basic, charging):
            value, origin = india_measurement(basic, charging, "range", provenance=True)
            if value is not None and india_not_older(origin, getattr(self, "_india_origin", None)):
                self._last_valid_range = value
                self._india_origin = origin
                self._india_measurement_time = origin.get("measurement_time")
            return self._last_valid_range

        electric_range = None

        # For models where the API's fuelRangeElec field is known to be unreliable
        # (profile flag reliable_fuel_range_elec=False), skip the normal live-range
        # fields entirely and use imcuVehElecRng from chrgMgmtData instead.
        # This is the case for the MG HS PHEV (AS33P):
        #   fuelRangeElec = -128 (sentinel, always)
        #   bmsEstdElecRng = 120 km (fixed full-charge estimate — NOT live)
        #   imcuVehElecRng = 111 km (live, tracks SOC — this is what we want)
        # bmsEstdElecRng is correctly used by the "Estimated Range After Charging"
        # sensor, so we must not also use it here or both sensors read the same
        # fixed value regardless of current SOC.
        reliable_fuel_range = getattr(
            self.coordinator, "reliable_fuel_range_elec", True
        )

        if reliable_fuel_range:
            # Standard path: try fuelRangeElec from RvsChargeStatus first
            charging_data = self.coordinator.data.get("charging")
            if charging_data:
                charging_status_data = getattr(
                    charging_data, self._charging_status_type, None
                )
                if charging_status_data:
                    raw_value = getattr(charging_status_data, self._field, None)
                    if raw_value not in (None, 0, -128):
                        electric_range = raw_value * self._factor

            # Then try fuelRangeElec from basicVehicleStatus
            if electric_range is None:
                status_data = self.coordinator.data.get("status")
                if status_data:
                    basic_status_data = getattr(status_data, self._status_type, None)
                    if basic_status_data:
                        raw_value = getattr(basic_status_data, self._field, None)
                        if raw_value not in (None, 0, -128):
                            electric_range = raw_value * self._factor

            # Last resort for reliable models: bmsEstdElecRng as a secondary source
            if electric_range is None:
                charging_data = self.coordinator.data.get("charging")
                if charging_data:
                    chrg_mgmt = getattr(charging_data, "chrgMgmtData", None)
                    if chrg_mgmt:
                        raw_estd = getattr(chrg_mgmt, "bmsEstdElecRng", None)
                        if raw_estd not in (None, 0, -128):
                            electric_range = float(raw_estd)
                            LOGGER.debug(
                                "Electric range sensor %s: bmsEstdElecRng fallback "
                                "= %s km",
                                self._name,
                                electric_range,
                            )
        else:
            # Unreliable-fuelRangeElec path (e.g. AS33P / MG HS PHEV):
            # Use imcuVehElecRng — the live vehicle electric range that tracks SOC.
            # Do NOT use bmsEstdElecRng here; that is the fixed full-charge estimate
            # and is already shown by the "Estimated Range After Charging" sensor.
            charging_data = self.coordinator.data.get("charging")
            if charging_data:
                chrg_mgmt = getattr(charging_data, "chrgMgmtData", None)
                if chrg_mgmt:
                    raw_live = getattr(chrg_mgmt, "imcuVehElecRng", None)
                    if raw_live not in (None, 0, -128):
                        electric_range = float(raw_live)
                        LOGGER.debug(
                            "Electric range sensor %s: using imcuVehElecRng "
                            "(live SOC-tracking) = %s km",
                            self._name,
                            electric_range,
                        )

            # No charging data (SAIC's charging endpoint can fail for days on
            # end while the main status keeps working -- #398, a Cyberster):
            # fall back to the status's own fuelRangeElec whenever it holds a
            # real value. "Unreliable" means it's sometimes the -128 sentinel
            # (always, on the HS PHEV), not that a real value is wrong: the
            # Cyberster sent 3180 -> 3070 (318 -> 307 km) across a drive.
            if electric_range is None:
                status_data = self.coordinator.data.get("status")
                basic_status_data = (
                    getattr(status_data, self._status_type, None)
                    if status_data
                    else None
                )
                raw_status = (
                    getattr(basic_status_data, self._field, None)
                    if basic_status_data
                    else None
                )
                if raw_status not in (None, 0, -128):
                    electric_range = raw_status * self._factor
                    LOGGER.debug(
                        "Electric range sensor %s: no charging data, using "
                        "status fuelRangeElec = %s km",
                        self._name,
                        electric_range,
                    )

        if electric_range is not None:
            self._last_valid_range = electric_range
            return electric_range

        # API gave nothing valid — return last known value to hold steady
        if self._last_valid_range is not None:
            LOGGER.debug(
                "Electric range sensor %s: API returned no valid data, "
                "retaining last known value %.1f",
                self._name,
                self._last_valid_range,
            )
            return self._last_valid_range

        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def extra_state_attributes(self):
        if not is_india_backend(getattr(self.coordinator, "client", None)):
            return super().extra_state_attributes
        return _india_state_attributes(self)


class SAICMGInstantPowerSensor(CoordinatorEntity, SensorEntity):
    """Sensor for Instant Power when the vehicle is powered on and driving.

    Retention note: 0 kW IS a valid reading (vehicle on but not accelerating /
    regenerating, or parked). The retained value is whatever this sensor last
    displayed from a live poll -- including an explicit 0 -- and is only
    returned when the charging endpoint gives nothing usable. It used to skip
    the explicit 0, so a parked car's charging-data drop-out replayed the last
    *driving* reading until the endpoint recovered (#262).
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        device_class,
        unit,
        icon,
        state_class,
        data_source="chrgMgmtData",
        data_type="charging",
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._device_class = device_class
        self._unit = unit
        self._state_class = state_class
        self._icon = icon
        self._data_source = data_source
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_instant_power"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Retain last computed power value.  Updated only when a real
        # calculation succeeds; the "not driving → 0" path does not update it.
        self._last_valid_power: float | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_power is not None:
            return True
        # Car unreachable / poll returned no data: report 'unknown'
        # (entity available, value None) rather than 'unavailable'. A stale
        # live reading would be misleading, so we don't retain one here; the
        # Vehicle Reachability sensor signals that the data isn't current.
        # See #238.
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        """Return the state of the sensor."""
        try:
            charging_data = getattr(
                self.coordinator.data.get("charging"), self._data_source, None
            )
            if charging_data:
                # Determine whether there is real power flow to report.
                # Two active cases:
                #   1. Vehicle is driving (powerMode 2=On, 3=Start) — traction power
                #   2. V2X discharging (bmsChrgSts 13) — export power, even though
                #      powerMode will be 0 (Off) during a stationary V2X session.
                status_data = self.coordinator.data.get("status")
                power_mode = getattr(
                    getattr(status_data, "basicVehicleStatus", None),
                    "powerMode",
                    None,
                )
                bms_chrg_sts = getattr(charging_data, "bmsChrgSts", None)
                is_driving = power_mode in [2, 3]
                is_v2x = bms_chrg_sts == 13

                if is_driving or is_v2x:
                    # Get raw current and voltage
                    raw_current = getattr(charging_data, "bmsPackCrnt", None)
                    raw_voltage = getattr(charging_data, "bmsPackVol", None)

                    if raw_current is not None and raw_voltage is not None:
                        # SAIC encoding: raw < 20000 => charging (positive current),
                        # raw > 20000 => discharging/traction (negative current).
                        # Formula 1000 - (raw * factor) naturally gives:
                        #   charging:   positive kW  ✓
                        #   traction/V2X export: negative kW  ✓
                        # Note: values very close to 20000 (e.g. 20033 while coasting)
                        # are real small discharge readings — do not filter them out.
                        decoded_current = 1000 - (raw_current * CHARGING_CURRENT_FACTOR)
                        decoded_voltage = raw_voltage * CHARGING_VOLTAGE_FACTOR

                        # Power in kW — negative value indicates traction/V2X export.
                        power = round(decoded_current * decoded_voltage / 1000.0, 2)

                        # Update retention (0 kW is a valid reading)
                        self._last_valid_power = power
                        return power
                    else:
                        LOGGER.warning(
                            "Instant Power: Current or Voltage not available in charging data."
                        )
                        # Fall through to retention below
                else:
                    # No active power flow — report 0, and hold it so a later
                    # drop-out keeps showing 0 rather than replaying the last
                    # driving figure (#262).
                    self._last_valid_power = 0
                    return 0
            else:
                LOGGER.debug("No charging data available for %s", self._name)

        except Exception as e:
            LOGGER.error(
                "Error retrieving instant power for sensor %s: %s", self._name, e
            )

        # API gave nothing usable — hold the last real power reading
        if self._last_valid_power is not None:
            LOGGER.debug(
                "Instant power sensor %s: no data from API, "
                "retaining last known value %.2f kW",
                self._name,
                self._last_valid_power,
            )
            return self._last_valid_power
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGSOCSensor(CoordinatorEntity, SensorEntity):
    """Sensor for State of Charge."""

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field_basic,
        field_charging,
        status_type,
        device_class,
        unit,
        icon,
        state_class,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field_basic = field_basic
        self._field_charging = field_charging
        self._status_type = status_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field_basic}_soc"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Retain last valid SOC so the sensor does not drop to Unknown when the
        # API is temporarily unavailable.
        self._last_valid_soc: float | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_soc is not None:
            return True
        return self.coordinator.last_update_success and self.native_value is not None

    @property
    def native_value(self):
        # First, try to get SOC from charging data (bmsPackSOCDsp)
        status = self.coordinator.data.get("status")
        basic = getattr(status, "basicVehicleStatus", None)
        charging = self.coordinator.data.get("charging")
        if india_measurements(basic, charging):
            value, origin = india_measurement(basic, charging, "soc", provenance=True)
            if value is not None and india_not_older(origin, getattr(self, "_india_origin", None)):
                self._last_valid_soc = value
                self._india_origin = origin
                self._india_measurement_time = origin.get("measurement_time")
            return self._last_valid_soc

        charging = self.coordinator.data.get("charging")
        soc = None
        if charging:
            charging_data = getattr(charging, "chrgMgmtData", None)
            if charging_data:
                soc = getattr(charging_data, self._field_charging, None)
                if soc is not None:
                    # -128 is the SAIC sentinel for "no valid data" — reject it
                    # before applying the decimal factor (which would produce -12.8).
                    # 0 is also treated as suspect here: on this raw, unscaled
                    # bmsPackSOCDsp field a genuine near-empty pack still reports
                    # a small positive value in practice, so an exact 0 has only
                    # been observed as a stale/unpopulated reading rather than a
                    # real 0% SoC. Falling back to basicVehicleStatus.extendedData1
                    # below is safe even for a truly near-empty battery, since that
                    # field independently tracks SoC as a truncated whole percent.
                    if soc in (-128, 0):
                        soc = None
                    else:
                        soc = soc * DATA_DECIMAL_CORRECTION_SOC

        # If SOC is None or invalid, try to get from basic vehicle status
        if soc is None:
            status = self.coordinator.data.get("status")
            if status:
                status_data = getattr(status, self._status_type, None)
                if status_data:
                    soc = getattr(status_data, self._field_basic, None)
                    if soc in (-128, -1):
                        soc = None

        if soc is not None:
            self._last_valid_soc = soc
            return soc

        # API gave nothing valid — return last known value to hold steady
        if self._last_valid_soc is not None:
            LOGGER.debug(
                "SOC sensor %s: API returned no valid data, "
                "retaining last known value %.1f",
                self._name,
                self._last_valid_soc,
            )
            return self._last_valid_soc

        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def extra_state_attributes(self):
        if not is_india_backend(getattr(self.coordinator, "client", None)):
            return super().extra_state_attributes
        return _india_state_attributes(self)


# CHARGING SENSORS
class SAICMGChargingCurrentSensor(CoordinatorEntity, SensorEntity):
    """Representation of a MG SAIC charging current sensor.

    Retention note: 0 A IS a legitimate value (not charging / plugged but idle).
    The retained value is whatever this sensor last displayed from a live poll
    -- including the explicit 0 returned when bmsChrgSts is 0 or 5 -- and is
    only returned as a fallback when the charging endpoint gives nothing
    usable. The explicit 0 used to be excluded, so an unplugged car's
    drop-out replayed the previous charge session's current (#262).
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        device_class,
        unit,
        icon,
        state_class,
        factor=None,
        data_source="chrgMgmtData",
        data_type="charging",
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._device_class = device_class
        self._unit = unit
        self._state_class = state_class
        self._icon = icon
        self._factor = factor
        self._data_source = data_source
        self._data_type = data_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}_charge"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Last value this sensor displayed from a live poll (including the
        # explicit "not charging -> 0"), held across charging-data drop-outs.
        self._last_valid_current: float | None = None
        # Whether the value shown is this poll's reading, and when it was
        # read (#442): see _note_charging_reading.
        self._kind = None
        self._held = None
        self._reading_time = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_current is not None:
            return True
        # Car unreachable / poll returned no data: report 'unknown'
        # (entity available, value None) rather than 'unavailable'. A stale
        # live reading would be misleading, so we don't retain one here; the
        # Vehicle Reachability sensor signals that the data isn't current.
        # See #238.
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        """Return the state of the sensor."""
        value = self._current_value()
        _note_charging_reading(self)
        return value

    def _current_value(self):
        self._kind = "none"
        if is_india_backend(getattr(self.coordinator, "client", None)):
            origin = _india_charging_origin(self)
            retained = getattr(self, "_india_origin", None)
            if (not india_not_older(origin, retained)
                    or (retained is not None and retained.get("measurement_time") is not None
                        and origin.get("measurement_time") == retained["measurement_time"])):
                self._kind = "held" if self._last_valid_current is not None else "none"
                return self._last_valid_current
        try:
            charging_data = getattr(
                self.coordinator.data.get("charging"), self._data_source, None
            )
            if charging_data:
                charging_status = getattr(charging_data, "bmsChrgSts", None)

                if charging_status in [0, 5]:
                    # Explicitly inactive (unplugged or connecting) — return 0
                    # and hold it, so a drop-out keeps showing 0 instead of
                    # replaying the last session's current (#262).
                    # Note: status 13 (V2X_DISCHARGING) is NOT suppressed here — real current flows.
                    self._last_valid_current = 0
                    if is_india_backend(getattr(self.coordinator, "client", None)):
                        self._india_origin = _india_charging_origin(self)
                        self._india_measurement_time = self._india_origin.get("measurement_time")
                    self._kind = "fresh"
                    return 0

                raw_value = getattr(charging_data, self._field, None)

                # -128 sentinel — fall through to retention
                if raw_value == -128:
                    if self._last_valid_current is not None:
                        LOGGER.debug(
                            "Charging current sensor %s: sentinel -128, "
                            "retaining %.2f A",
                            self._name,
                            self._last_valid_current,
                        )
                        self._kind = "held"
                        return self._last_valid_current
                    return None

                if raw_value is not None and self._factor is not None:
                    # SAIC encoding: raw < 20000 => charging (positive A),
                    # raw > 20000 => discharging/V2X (negative A).
                    # Formula 1000 - (raw * factor) gives the correct sign
                    # for both cases without needing separate branch logic.
                    calculated_value = round(1000 - (raw_value * self._factor), 2)

                    # During active AC/DC charging or charge-finished state,
                    # bmsPackCrnt oscillates around 20000 and can produce small
                    # negative values (e.g. -1.90A at raw=20038). These are
                    # measurement noise — clamp to 0 rather than show negative.
                    # V2X discharge (status 13) is intentionally excluded so
                    # genuine negative discharge current is preserved.
                    # Unless the owner has asked for negatives (#442): an MG4
                    # discharging 15-18 A through a two-way DC charger reports
                    # "Charging (DC)" (10) the whole time, not 13.
                    if (
                        calculated_value < 0
                        and charging_status in {1, 2, 3, 9, 10, 12}
                        and not _negative_charging_allowed(self.coordinator)
                    ):
                        calculated_value = 0.0

                    self._last_valid_current = calculated_value
                    if is_india_backend(getattr(self.coordinator, "client", None)):
                        self._india_origin = _india_charging_origin(self)
                        self._india_measurement_time = self._india_origin.get("measurement_time")
                    self._kind = "fresh"
                    return calculated_value
                else:
                    return None
            elif _charging_per_status(self.coordinator):
                # Charging, but no live reading: unknown rather than one
                # from hours ago (#520).
                self._kind = None
                return None
            elif _stopped_per_status(self.coordinator):
                self._last_valid_current = 0
                if is_india_backend(getattr(self.coordinator, "client", None)):
                    self._india_origin = _india_charging_origin(self)
                    self._india_measurement_time = self._india_origin.get("measurement_time")
                self._kind = "status"
                return 0
            else:
                LOGGER.debug("No charging data available for %s", self._name)

        except Exception as e:
            LOGGER.error(
                "Error retrieving charging current sensor %s: %s",
                self._name,
                e,
                exc_info=True,
            )

        # API gave nothing usable — hold the last real reading
        if self._last_valid_current is not None:
            LOGGER.debug(
                "Charging current sensor %s: no data from API, "
                "retaining last known value %.2f A",
                self._name,
                self._last_valid_current,
            )
            self._kind = "held"
            return self._last_valid_current
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def extra_state_attributes(self):
        attrs = _charging_reading_attributes(self)
        if is_india_backend(getattr(self.coordinator, "client", None)):
            return {**(attrs or {}), **_india_state_attributes(self)}
        return attrs


class SAICMGChargingPowerSensor(CoordinatorEntity, SensorEntity):
    """Sensor for Charging Power, calculated from voltage and current.

    Retention note: 0 kW IS legitimate (plugged but not actively charging).
    Same retention strategy as SAICMGChargingCurrentSensor — the explicit
    "not charging -> 0" is held like any other live reading, so a drop-out
    never replays the previous charge session's power (#262).
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        device_class,
        unit,
        icon,
        state_class,
        data_source="chrgMgmtData",
        data_type="charging",
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._device_class = device_class
        self._unit = unit
        self._state_class = state_class
        self._icon = icon
        self._data_source = data_source
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_charging_power"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Last value this sensor displayed from a live poll (including the
        # explicit "not charging -> 0"), held across charging-data drop-outs.
        self._last_valid_power: float | None = None
        # Whether the value shown is this poll's reading, and when it was
        # read (#442): see _note_charging_reading.
        self._kind = None
        self._held = None
        self._reading_time = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_power is not None:
            return True
        # Car unreachable / poll returned no data: report 'unknown'
        # (entity available, value None) rather than 'unavailable'. A stale
        # live reading would be misleading, so we don't retain one here; the
        # Vehicle Reachability sensor signals that the data isn't current.
        # See #238.
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        """Return the state of the sensor."""
        value = self._power_value()
        _note_charging_reading(self)
        return value

    def _power_value(self):
        self._kind = "none"
        if is_india_backend(getattr(self.coordinator, "client", None)):
            origin = _india_charging_origin(self)
            retained = getattr(self, "_india_origin", None)
            if (not india_not_older(origin, retained)
                    or (retained is not None and retained.get("measurement_time") is not None
                        and origin.get("measurement_time") == retained["measurement_time"])):
                self._kind = "held" if self._last_valid_power is not None else "none"
                return self._last_valid_power
        try:
            charging_data = getattr(
                self.coordinator.data.get("charging"), self._data_source, None
            )
            if charging_data:
                charging_status = getattr(charging_data, "bmsChrgSts", None)

                if charging_status in [0, 5]:
                    # Explicitly inactive (unplugged or connecting) — return 0
                    # and hold it (see SAICMGChargingCurrentSensor, #262).
                    # Note: status 13 (V2X_DISCHARGING) is NOT suppressed — real power flows.
                    self._last_valid_power = 0
                    if is_india_backend(getattr(self.coordinator, "client", None)):
                        self._india_origin = _india_charging_origin(self)
                        self._india_measurement_time = self._india_origin.get("measurement_time")
                    self._kind = "fresh"
                    return 0

                raw_current = getattr(charging_data, "bmsPackCrnt", None)
                raw_voltage = getattr(charging_data, "bmsPackVol", None)

                # Reject -128 sentinel on either input
                if raw_current == -128 or raw_voltage == -128:
                    if self._last_valid_power is not None:
                        LOGGER.debug(
                            "Charging power sensor %s: sentinel -128 in input, "
                            "retaining %.2f kW",
                            self._name,
                            self._last_valid_power,
                        )
                        self._kind = "held"
                        return self._last_valid_power
                    return None

                if raw_current is not None and raw_voltage is not None:
                    # SAIC encoding: raw < 20000 => charging (positive current/power),
                    # raw > 20000 => discharging/V2X (negative current/power).
                    # Formula 1000 - (raw * factor) gives the correct sign for both.
                    decoded_current = 1000 - (raw_current * CHARGING_CURRENT_FACTOR)
                    decoded_voltage = raw_voltage * CHARGING_VOLTAGE_FACTOR
                    power = round(decoded_current * decoded_voltage / 1000.0, 2)

                    # During active AC/DC charging or charge-finished state,
                    # bmsPackCrnt oscillates around 20000 and can produce small
                    # negative power values. Clamp to 0.
                    # V2X discharge (status 13) excluded — negative power is correct.
                    # Unless the owner has asked for negatives (#442).
                    if (
                        power < 0
                        and charging_status in {1, 2, 3, 9, 10, 12}
                        and not _negative_charging_allowed(self.coordinator)
                    ):
                        power = 0.0

                    self._last_valid_power = power
                    if is_india_backend(getattr(self.coordinator, "client", None)):
                        self._india_origin = _india_charging_origin(self)
                        self._india_measurement_time = self._india_origin.get("measurement_time")
                    self._kind = "fresh"
                    return power
                else:
                    return None
            elif _charging_per_status(self.coordinator):
                # Charging, but no live reading: unknown rather than one
                # from hours ago (#520).
                self._kind = None
                return None
            elif _stopped_per_status(self.coordinator):
                self._last_valid_power = 0
                if is_india_backend(getattr(self.coordinator, "client", None)):
                    self._india_origin = _india_charging_origin(self)
                    self._india_measurement_time = self._india_origin.get("measurement_time")
                self._kind = "status"
                return 0
            else:
                LOGGER.debug("No charging data available for %s", self._name)

        except Exception as e:
            LOGGER.error("Error retrieving charging power sensor %s: %s", self._name, e)

        # API gave nothing usable — hold the last real reading
        if self._last_valid_power is not None:
            LOGGER.debug(
                "Charging power sensor %s: no data from API, "
                "retaining last known value %.2f kW",
                self._name,
                self._last_valid_power,
            )
            self._kind = "held"
            return self._last_valid_power
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def extra_state_attributes(self):
        attrs = _charging_reading_attributes(self)
        if is_india_backend(getattr(self.coordinator, "client", None)):
            return {**(attrs or {}), **_india_state_attributes(self)}
        return attrs


class SAICMGChargingSensor(CoordinatorEntity, SensorEntity):
    """Representation of a MG SAIC charging sensor.

    Retention strategy per field:

    Fields where 0 IS a legitimate value (returned explicitly when not charging):
      bmsPackVol, bmsPackCrnt, lastChargeEndingPower, bmsChrgOtptCrntReq,
      chargingDuration, chrgngRmnngTime
      → The explicit "not charging -> 0" is held like any other live reading,
        and retention only activates when the API gives nothing at all. It
        used to be excluded, so an unplugged car's drop-out replayed the
        previous charge session's figures (e.g. 400 V) until the endpoint
        recovered (#262).

    Mapped/enum fields (bmsOnBdChrgTrgtSOCDspCmd, bmsChrgSts, bmsPTCHeatResp):
      → Retain last mapped string/int value; None from mapping is not retained.

    Numeric fields (bmsEstdElecRng, mileageSinceLastCharge, powerUsageSinceLastCharge,
      totalBatteryCapacity, etc.):
      → Retain last numeric result; -128 sentinel rejected before factor applied.

    totalBatteryCapacity uses coordinator.known_battery_capacity_kwh when set
      (no retention needed — the coordinator value is always authoritative).

    lastChargeEndingPower: if the coordinator has charging_capacity_correction set
      (from VEHICLE_PROFILES), the corrected result is returned so models that
      report inflated energy values (e.g. MG HS PHEV × 1/3) show correctly.
    """

    # Fields where charging_status in _INACTIVE_CHARGING_STATUSES → explicit 0
    # return. That 0 is held across drop-outs like any other live reading.
    # Status 13 (V2X_DISCHARGING) is intentionally excluded from _INACTIVE_CHARGING_STATUSES
    # — during V2X discharge, voltage and current carry real non-zero readings.
    _NOT_CHARGING_ZERO_FIELDS = {
        "bmsPackVol",
        "bmsPackCrnt",
        "lastChargeEndingPower",
        "bmsChrgOtptCrntReq",
        "chargingDuration",
        "chrgngRmnngTime",
        # chrgngAddedElecRng deliberately NOT here. Forcing 0 while idle threw
        # away a real reading on the MG IM5, which retains the range its last
        # charge added (188 with V=0, gun disconnected — #326). Cars that don't
        # populate it report 0, which is handled as "unreported" below rather
        # than published as a value.
    }
    # Status codes where there is genuinely no charge/discharge activity and the
    # _NOT_CHARGING_ZERO_FIELDS above should return 0 explicitly.
    # V2X_DISCHARGING (13) is deliberately absent — it has live current/voltage data.
    _INACTIVE_CHARGING_STATUSES = frozenset({0, 5})
    # Charging now, for Remaining Charging Time: when the car gives no time of
    # its own, these get our estimate and anything else 0. Not 13 (V2X
    # discharging): the time to fill doesn't apply.
    _CHARGING_NOW_STATUSES = frozenset({1, 3, 10, 12})
    # Live figures that read 0 when the charging data is missing but the
    # car's status says it isn't charging (#269). The last charge's duration
    # and energy are left showing: they describe that charge, not now.
    _STOPPED_PER_STATUS_ZERO_FIELDS = frozenset(
        {"bmsPackVol", "bmsPackCrnt", "bmsChrgOtptCrntReq", "chrgngRmnngTime"}
    )
    # Live figures for the charge in progress: unknown while the car's status
    # says it's charging but there's no charging data (#520).
    _CHARGING_PER_STATUS_UNKNOWN_FIELDS = frozenset(
        {"bmsPackVol", "bmsPackCrnt", "chrgngRmnngTime"}
    )

    # Fields whose companion "V" field says whether the value is live. A
    # capture taken mid-charge with current flowing showed V=0 on
    # chrgngRmnngTime while it reported a healthy 300 minutes, so 0 is the
    # valid state and anything else means don't trust the number (#262).
    _VALIDITY_GATED_FIELDS = {
        "imcuChrgngEstdElecRng": "imcuChrgngEstdElecRngV",
        "chrgngAddedElecRng": "chrgngAddedElecRngV",
    }

    def _is_invalidated(self, data_source):
        """True when the car flags this field's value as not live."""
        flag_field = self._VALIDITY_GATED_FIELDS.get(self._field)
        if flag_field is None or data_source is None:
            return False
        flag = getattr(data_source, flag_field, None)
        return flag is not None and flag != 0
    def _apply_energy_correction(self, value):
        """Scale an inflated energy field by the profile's correction factor.

        Applied from BOTH numeric branches below. It previously lived only
        inside the _NOT_CHARGING_ZERO_FIELDS branch, which
        powerUsageSinceLastCharge never enters — so that sensor kept showing
        the raw ~3× figure on affected models (#262, @HarryFlatter: 20.20 kWh
        reported against a 24.7 kWh pack after ~39 km).

        The field list and the maths live in logic.apply_energy_correction, so
        the coordinator's charge-session figures and this sensor can't drift
        apart, and the rule is unit-testable without Home Assistant.
        """
        return apply_energy_correction(
            self._field,
            value,
            getattr(self.coordinator, "charging_capacity_correction", None),
        )

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        device_class,
        unit,
        icon,
        state_class,
        factor=None,
        data_source="chrgMgmtData",
        data_type="charging",
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._device_class = device_class
        self._unit = unit
        self._state_class = state_class
        self._icon = icon
        self._factor = factor
        self._data_source = data_source
        self._data_type = data_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        enum_options = {
            "bmsChrgSts": state_keys.CHARGING_STATUS_OPTIONS,
            "bmsPTCHeatResp": state_keys.ON_OFF_OPTIONS,
        }.get(field)
        if enum_options is not None:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = enum_options
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}_charge"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Generic last-known-good value.  Holds a float for numeric fields or a
        # string for mapped fields.  None until a valid value has been seen.
        self._last_valid_value: float | str | None = None
        # For imcuChrgngEstdElecRng only: which source produced the value
        # currently in _last_valid_value — "reported", "estimated", or
        # "stale" for a held-over figure this poll couldn't refresh. Set
        # alongside _last_valid_value so the two can never disagree.
        self._last_source: str | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_value is not None:
            return True
        # Car unreachable / poll returned no data: report 'unknown'
        # (entity available, value None) rather than 'unavailable'. A stale
        # live reading would be misleading, so we don't retain one here; the
        # Vehicle Reachability sensor signals that the data isn't current.
        # See #238.
        return self.coordinator.last_update_success

    def _range_after_charge_snapshot(self):
        trip_stats = getattr(self.coordinator, "trip_stats", None)
        return getattr(trip_stats, "range_after_charge", None) if trip_stats else None

    def _range_after_charge_held(self):
        """Estimated Range After Charging while unplugged, or None to follow the car.

        Holds the figure from the last time the car was plugged in. With no
        such figure yet (first install while unplugged), the car's current
        one is taken once and held from then on.
        """
        self._range_held = (
            is_india_backend(getattr(self.coordinator, "client", None))
            and self.coordinator.data.get("charging") is None
        )
        snapshot = self._range_after_charge_snapshot()
        if (is_india_backend(getattr(self.coordinator, "client", None))
                and snapshot and not getattr(self, "_india_origin", None)):
            self._india_origin = snapshot.get("india_provenance")
            self._india_measurement_time = snapshot.get("measurement_time")
            self._last_valid_value = snapshot.get("value_km")
            self._last_source = snapshot.get("source")
        plugged = getattr(self.coordinator, "range_after_charge_plugged_in", None)
        if plugged is None or plugged() is not False:
            return None
        snapshot = self._range_after_charge_snapshot()
        if not snapshot or snapshot.get("value_km") is None:
            return None
        self._range_held = True
        self._last_source = snapshot.get("source")
        self._last_valid_value = snapshot["value_km"]
        return snapshot["value_km"]

    @property
    def extra_state_attributes(self):
        """Expose which source produced the value, for totalBatteryCapacity only.

        Requested in #301: users couldn't tell whether their override, our
        per-model correction, or the raw (sometimes wrong) API value was in
        effect — this makes it visible on the sensor, and templatable.
        """
        india = is_india_backend(getattr(self.coordinator, "client", None))
        if india and self._field != "imcuChrgngEstdElecRng":
            _ = self.native_value
            attrs = _india_state_attributes(self)
            if self._field == "totalBatteryCapacity":
                attrs["capacity_source"] = (attrs["india_provenance"] or {}).get("resolution")
            return attrs
        if self._field == "imcuChrgngEstdElecRng":
            # Reads the value alongside its decision (native_value sets both
            # together, see there) rather than re-deriving "source" from the
            # current poll's raw field independently — that let this label
            # say "reported" for a value that was actually hours-stale,
            # because the two were computed by unrelated code paths.
            if self.native_value is None:
                return None
            attrs = {"source": self._last_source} if self._last_source else {}
            if india:
                attrs.update(_india_state_attributes(self))
            snapshot = self._range_after_charge_snapshot()
            if snapshot:
                attrs["basis"] = (
                    "last_charge" if getattr(self, "_range_held", False) else "plugged_in"
                )
                for key in ("electric_range_km", "soc_pct", "target_soc_pct", "as_of"):
                    if snapshot.get(key) is not None:
                        attrs[key] = snapshot[key]
            return attrs or None
        if self._field == "chrgngRmnngTime":
            self.native_value  # decides the source along with the value
            source = getattr(self, "_remaining_source", None)
            return {"source": source} if source else None
        if self._field != "totalBatteryCapacity":
            return None
        # Reported, not inferred. This used to guess "profile" from
        # known_battery_capacity_kwh being set, which would mislabel an
        # API-derived value the moment that attribute gained an API tier —
        # the exact confusion this attribute was added to prevent (#301).
        source = self.coordinator.battery_capacity_resolution[1]
        return {"capacity_source": source} if source else None

    def _remaining_time(self, charging_data, charging_status):
        """Remaining Charging Time: the car's figure, or ours when it has none.

        The car says "no time yet" with 1023 and its validity flag set. That
        used to be shown as 1023 minutes (17 h): @HarryFlatter's HS PHEV,
        3 Nov 2026, polled 8 seconds into a charge with Quiet Charging on, so
        it stayed at 1023 all night; and after every finished charge. Now,
        while charging, the integration's own estimate (battery left to fill
        at the power going in now) stands in, and 0 when not charging.
        """
        minutes = car_remaining_minutes(
            getattr(charging_data, "chrgngRmnngTime", None),
            getattr(charging_data, "chrgngRmnngTimeV", None),
        )
        if minutes is not None:
            self._remaining_source = "car"
        elif charging_status in self._CHARGING_NOW_STATUSES and _charging_but_full(
            self.coordinator
        ):
            # "Charging" but already at the target (#488): nothing left.
            minutes = 0
            self._remaining_source = "full"
        elif charging_status in self._CHARGING_NOW_STATUSES:
            estimate_fn = getattr(self.coordinator, "estimated_remaining_charge", None)
            estimate = estimate_fn() if estimate_fn is not None else None
            if estimate is None:
                # Charging, but neither the car nor we can say: unknown,
                # rather than the last charge's figure.
                self._remaining_source = "unknown"
                self._last_valid_value = None
                return None
            minutes = round(estimate.total_seconds() / 60.0)
            self._remaining_source = "estimated"
        else:
            minutes = 0
            self._remaining_source = "not_charging"
        self._last_valid_value = minutes
        return minutes

    @property
    def native_value(self):
        """Return the state of the sensor."""
        india = is_india_backend(getattr(self.coordinator, "client", None))
        origin = _india_charging_origin(self) if india else None
        if india and self._field not in ("totalBatteryCapacity", "imcuChrgngEstdElecRng"):
            if not india_not_older(origin, getattr(self, "_india_origin", None)):
                return self._last_valid_value
        # Total Battery Capacity: prefer coordinator's known-good value when set.
        if self._field == "totalBatteryCapacity":
            # Single resolution point (override > profile > API, placeholder
            # rejected), shared with the energy maths so the two can't
            # disagree about the pack size.
            capacity = self.coordinator.effective_battery_capacity_kwh
            if capacity is not None:
                if india:
                    origin = self.coordinator._india_capacity_provenance(self.coordinator.data.get("charging"))
                    if origin.get("source") != "configuration" and not india_not_older(origin, getattr(self, "_india_origin", None)):
                        return self._last_valid_value
                self._last_valid_value = capacity
                if is_india_backend(getattr(self.coordinator, "client", None)):
                    self._india_origin = origin
                    self._india_measurement_time = self._india_origin.get("measurement_time")
                return capacity
            # A poll that carried no charging data can't resolve the API tier;
            # hold the last good figure rather than blinking to Unknown. A
            # capacity rejected on its merits never became a last valid value,
            # so this can't resurrect the placeholder.
            return self._last_valid_value

        try:
            charging_data = getattr(
                self.coordinator.data.get("charging"), self._data_source, None
            )

            if self._field == "imcuChrgngEstdElecRng" and (charging_data or india):
                # Restore retained range even when no new charging frame arrives.
                held = self._range_after_charge_held()
                if held is not None:
                    return held

            if charging_data:
                charging_status = getattr(charging_data, "bmsChrgSts", None)

                # --- Estimated Range After Charging: prefer the car's own
                # figure, fall back to our own projection, in that order,
                # every poll — never on the strength of "the car USED to say
                # something". A stale-but-plausible number is worse than a
                # fresh one from a different source, and it must not be
                # possible for this to sit unrefreshed for hours: on an
                # MGS6, imcuChrgngEstdElecRngV going non-zero once meant the
                # sensor replayed one reading from 18:52 through three
                # separate charge sessions and a 76.8% -> 90.7% SOC change,
                # because the old code returned before ever trying the
                # fallback (#262). native_value and extra_state_attributes
                # must not compute the source independently — a value that
                # is actually the projection must never be labelled
                # "reported" — so both are decided together and cached.
                if self._field == "imcuChrgngEstdElecRng":
                    value, source = None, None
                    if not self._is_invalidated(charging_data):
                        reported = getattr(charging_data, self._field, None)
                        if reported:
                            value, source = reported * (self._factor or 1), "reported"
                    if value is None:
                        projected = self.coordinator.projected_range_after_charging_km()
                        if projected is not None:
                            value, source = projected, "estimated"
                    if india and value is not None:
                        if source == "estimated":
                            basic = getattr(self.coordinator.data.get("status"), "basicVehicleStatus", None)
                            frame = self.coordinator.data.get("charging")
                            origin = {"source": "derived", "operation": "range / soc * target_soc",
                                      "inputs": {field: india_measurement(basic, frame, field, provenance=True)[1]
                                                 for field in ("soc", "range")},
                                      "target_soc": {"source": "default", "value": self.coordinator._target_soc_pct(frame)}}
                            retained = getattr(self, "_india_origin", None) or {}
                            old_inputs = retained.get("inputs", {})
                            if any(not india_not_older(item, old_inputs.get(field, retained)) for field, item in origin["inputs"].items()):
                                return self._last_valid_value
                            if retained and all(item.get("measurement_time") == old_inputs.get(field, retained).get("measurement_time") for field, item in origin["inputs"].items()):
                                return self._last_valid_value
                        else:
                            retained = getattr(self, "_india_origin", None) or {}
                            prior_inputs = tuple(retained.get("inputs", {}).values()) or (retained,)
                            if any(not india_not_older(origin, previous) for previous in prior_inputs):
                                return self._last_valid_value
                            if retained and all(origin.get("measurement_time") == previous.get("measurement_time") for previous in prior_inputs):
                                return self._last_valid_value
                    self._last_source = source
                    if value is not None:
                        self._last_valid_value = value
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = origin
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        note = getattr(self.coordinator, "note_range_after_charge", None)
                        if note is not None:
                            if india:
                                note(value, source, india_origin=origin)
                            else:
                                note(value, source)
                        return value
                    # Neither source has anything fresh this poll. Hold the
                    # last good figure and say so, rather than blink to
                    # Unknown on a single missed poll.
                    self._last_source = (
                        "stale" if self._last_valid_value is not None else None
                    )
                    return self._last_valid_value

                # --- Car says this value isn't live: hold, don't publish ---
                if self._is_invalidated(charging_data):
                    return self._last_valid_value

                # --- Added Electric Range: report what the car holds ---
                # The IM5 keeps the last charge's added range between
                # sessions, so this is read whether or not a charge is in
                # progress. A 0 means the car doesn't populate the field
                # rather than that a charge added nothing (#326).
                if self._field == "chrgngAddedElecRng":
                    raw_value = getattr(charging_data, self._field, None)
                    if is_unreported_zero(self._field, raw_value):
                        return None
                    value = raw_value * (self._factor or 1)
                    self._last_valid_value = value
                    if is_india_backend(getattr(self.coordinator, "client", None)):
                        self._india_origin = _india_charging_origin(self)
                        self._india_measurement_time = self._india_origin.get("measurement_time")
                    return value

                # --- Fields that return explicit 0 when not charging ---
                if self._field in self._NOT_CHARGING_ZERO_FIELDS:
                    if charging_status in self._INACTIVE_CHARGING_STATUSES:
                        # Explicit "not charging" zero — hold it, so a
                        # drop-out keeps showing 0 rather than the last
                        # session's figure (#262).
                        self._last_valid_value = 0
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = _india_charging_origin(self)
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        return 0
                    if self._field == "chrgngRmnngTime":
                        return self._remaining_time(charging_data, charging_status)
                    raw_value = getattr(charging_data, self._field, None)
                    if raw_value == -128:
                        if self._last_valid_value is not None:
                            return self._last_valid_value
                        return None
                    if raw_value is not None:
                        result = self._apply_energy_correction(raw_value * self._factor)
                        self._last_valid_value = result
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = _india_charging_origin(self)
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        return result
                    return None

                # --- Target SOC mapping ---
                elif self._field == "bmsOnBdChrgTrgtSOCDspCmd":
                    raw_value = getattr(charging_data, self._field, None)
                    mapped = {
                        1: 40,
                        2: 50,
                        3: 60,
                        4: 70,
                        5: 80,
                        6: 90,
                        7: 100,
                    }.get(raw_value)
                    if mapped is not None:
                        self._last_valid_value = mapped
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = _india_charging_origin(self)
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        return mapped
                    # Unknown code — fall through to retention
                    if self._last_valid_value is not None:
                        return self._last_valid_value
                    return None

                # --- Charging status string mapping ---
                elif self._field == "bmsChrgSts":
                    raw_value = getattr(charging_data, self._field, None)
                    mapped = state_keys.CHARGING_STATUS_BY_CODE.get(raw_value)
                    if mapped is None and raw_value is not None:
                        mapped = _unknown_code(self._name, raw_value)
                    if mapped is not None:
                        self._last_valid_value = mapped
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = _india_charging_origin(self)
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        return mapped
                    if self._last_valid_value is not None:
                        return self._last_valid_value
                    return None

                # --- Battery heating status mapping ---
                elif self._field == "bmsPTCHeatResp":
                    # On/off is bmsPTCHeatReqDspCmd (1 heating, 2 off).
                    # bmsPTCHeatResp is the stop reason, so its "2" was shown
                    # as "Error" when it means "battery too low" (#487). The
                    # field name stays as it is: it's in the unique id.
                    raw_value = getattr(charging_data, "bmsPTCHeatReqDspCmd", None)
                    mapped = {
                        1: state_keys.ON,
                        2: state_keys.OFF,
                        0: state_keys.OFF,
                    }.get(raw_value)
                    if mapped is None and raw_value is not None:
                        mapped = _unknown_code(self._name, raw_value)
                    if mapped is not None:
                        self._last_valid_value = mapped
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = _india_charging_origin(self)
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        return mapped
                    if self._last_valid_value is not None:
                        return self._last_valid_value
                    return None

                # --- Generic numeric fields ---
                else:
                    raw_value = getattr(charging_data, self._field, None)
                    if raw_value == -128:
                        if self._last_valid_value is not None:
                            LOGGER.debug(
                                "Charging sensor %s: sentinel -128, "
                                "retaining last known value",
                                self._name,
                            )
                            return self._last_valid_value
                        return None
                    if raw_value is not None:
                        result = (
                            raw_value * self._factor
                            if self._factor is not None
                            else raw_value
                        )
                        result = self._apply_energy_correction(result)
                        self._last_valid_value = result
                        if is_india_backend(getattr(self.coordinator, "client", None)):
                            self._india_origin = _india_charging_origin(self)
                            self._india_measurement_time = self._india_origin.get("measurement_time")
                        return result
                    # raw_value is None — fall through to retention below

            elif _charging_per_status(self.coordinator) and (
                self._field in self._CHARGING_PER_STATUS_UNKNOWN_FIELDS
                or self._field == "bmsChrgSts"
            ):
                # Charging per the car's status, with no charging data (#520):
                # Charging Status says so, and the live figures are unknown
                # rather than held from hours ago. The held value stays for
                # when the charging data answers again.
                return CHARGING_PER_STATUS if self._field == "bmsChrgSts" else None
            elif _stopped_per_status(self.coordinator) and (
                self._field in self._STOPPED_PER_STATUS_ZERO_FIELDS
                or self._field == "bmsChrgSts"
            ):
                value = NOT_CHARGING_STATUS if self._field == "bmsChrgSts" else 0
                self._last_valid_value = value
                if is_india_backend(getattr(self.coordinator, "client", None)):
                    self._india_origin = _india_charging_origin(self)
                    self._india_measurement_time = self._india_origin.get("measurement_time")
                return value
            else:
                LOGGER.debug("No charging data available for %s", self._name)

        except Exception as e:
            LOGGER.error("Error retrieving charging sensor %s: %s", self._name, e)

        # API gave nothing usable — return last retained value
        if self._last_valid_value is not None:
            LOGGER.debug(
                "Charging sensor %s: no data from API, retaining last known value",
                self._name,
            )
            return self._last_valid_value
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGChargingCurrentLimitSensor(CoordinatorEntity, SensorEntity):
    """Sensor to show the charging current limit.

    Retention note: code 0 maps to "0a" (0A (Ignore)), which is a valid state —
    retention stores the mapped key and returns it on API failure.
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        device_class,
        unit,
        icon,
        state_class,
        factor=None,
        data_source="chrgMgmtData",
        data_type="charging",
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._device_class = device_class
        self._unit = unit
        self._icon = icon
        self._state_class = state_class
        self._factor = factor
        self._data_source = data_source
        self._data_type = data_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = state_keys.CURRENT_LIMIT_SENSOR_OPTIONS
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}_current_limit"

        self._device_info = create_device_info(coordinator, entry.entry_id)

        # Retain last mapped key.  Code 0 → "0a" (0A (Ignore)) is valid, so we
        # always store the result when the API gives a known code.
        self._last_valid_limit: str | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_limit is not None:
            return True
        required_data = self.coordinator.data.get(self._data_type)
        return self.coordinator.last_update_success and required_data is not None

    @property
    def native_value(self):
        """Return the current charging limit."""
        try:
            charging_data = getattr(
                self.coordinator.data.get("charging"), self._data_source, None
            )
            if charging_data:
                current_limit_code = getattr(charging_data, self._field, None)
                if current_limit_code is not None:
                    mapped = state_keys.CURRENT_LIMIT_BY_CODE.get(current_limit_code)
                    if mapped is None:
                        mapped = _unknown_code(self._name, current_limit_code)
                    self._last_valid_limit = mapped
                    return mapped

        except Exception as e:
            LOGGER.error(
                "Error retrieving charging current limit for %s: %s", self._name, e
            )

        # Return last retained value when API gives nothing
        if self._last_valid_limit is not None:
            LOGGER.debug(
                "Charging current limit sensor %s: no data from API, "
                "retaining '%s'",
                self._name,
                self._last_valid_limit,
            )
            return self._last_valid_limit
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


# LAST UPDATE TIME DATA SENSOR
class SAICMGLastUpdateSensor(CoordinatorEntity, SensorEntity):
    """Sensor to display the timestamp of the last successful data update.

    NOTE: No value retention — retaining a stale "last update" timestamp would
    be actively misleading (it would imply the data is more recent than it is).
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        device_class,
        unit,
        icon,
        state_class,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._device_class = device_class
        self._unit = unit
        self._icon = icon
        self._state_class = state_class
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._vin_info = vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_last_update_time"

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        return (
            self.coordinator.last_update_success
            and hasattr(self.coordinator, "last_update_time")
            and self.coordinator.last_update_time is not None
        )

    @property
    def native_value(self):
        """Return the timestamp of the last successful data update."""
        return self.coordinator.last_update_time

    @property
    def device_class(self):
        return self._device_class

    @property
    def icon(self):
        return self._icon

    @property
    def native_unit_of_measurement(self):
        return self._unit

    @property
    def state_class(self):
        return self._state_class

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


# NEXT UPDATE TIME DATA SENSOR
class SAICMGNextUpdateSensor(CoordinatorEntity, SensorEntity):
    """Sensor to display the timestamp of the next scheduled data update.

    NOTE: No value retention — same rationale as SAICMGLastUpdateSensor.
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        device_class,
        unit,
        icon,
        state_class,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._device_class = device_class
        self._unit = unit
        self._icon = icon
        self._state_class = state_class
        self._data_type = data_type
        vin_info = self.coordinator.vin_info
        self._vin_info = vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_next_update_time"

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        return (
            self.coordinator.last_update_success
            and hasattr(self.coordinator, "next_update_time")
            and self.coordinator.next_update_time is not None
        )

    @property
    def native_value(self):
        """Return the timestamp of the next scheduled data update."""
        return self.coordinator.next_update_time

    @property
    def device_class(self):
        return self._device_class

    @property
    def icon(self):
        return self._icon

    @property
    def native_unit_of_measurement(self):
        return self._unit

    @property
    def state_class(self):
        return self._state_class

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGLastKeySeenSensor(CoordinatorEntity, SensorEntity):
    """Sensor for Last Key Seen.

    The SAIC API field lastKeySeen contains a raw integer that appears to be a
    key fob identifier or pairing code (e.g. 7859) rather than a timestamp or
    elapsed time.  Evidence from real vehicle logs:
      - The same value (7859) appears consistently whether the car is parked or
        actively being driven (powerMode=2), ruling out elapsed-seconds semantics.
      - The vehicleModelConfiguration entry KEYPOS indicates key-position tracking
        is a per-model capability; when KEYPOS=0 (e.g. HS PHEV) the field is 0.

    This sensor therefore displays the raw integer value as-is.  When the value
    is 0 (key not present / model does not support key tracking) it returns None
    so the sensor shows as Unknown rather than a misleading zero.

    Value retention is applied so the sensor stays available between polls.
    """

    def __init__(self, coordinator, entry, name, icon):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._attr_icon = icon
        self._attr_device_class = None
        self._attr_native_unit_of_measurement = None
        self._attr_state_class = None
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_lastKeySeen"
        self._device_info = create_device_info(coordinator, entry.entry_id)
        self._last_valid_value: int | None = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        if self._last_valid_value is not None:
            return True
        return (
            self.coordinator.last_update_success
            and self.coordinator.data.get("status") is not None
        )

    @property
    def native_value(self):
        """Return the raw key ID integer, or None when 0 / unavailable."""
        try:
            status_data = self.coordinator.data.get("status")
            if not status_data:
                return self._last_valid_value

            basic = getattr(status_data, "basicVehicleStatus", None)
            if not basic:
                return self._last_valid_value

            raw = getattr(basic, "lastKeySeen", None)
            if raw is None:
                return self._last_valid_value
            if raw == 0:
                # 0 = key not present or model does not support key tracking
                return None
            self._last_valid_value = raw
            return raw

        except Exception as e:
            LOGGER.error("Error reading Last Key Seen sensor: %s", e)
            return self._last_valid_value

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGTimestampSensor(CoordinatorEntity, SensorEntity):
    """Representation of a timestamp sensor for MG SAIC vehicles.

    NOTE: No value retention — retaining a stale timestamp (last powered on/off,
    last vehicle activity) would be misleading rather than helpful.
    """

    def __init__(self, coordinator, entry, name, field, device_class, icon, attribute):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._attr_device_class = device_class
        self._attr_icon = icon
        self._attribute = attribute  # Attribute name to fetch from the coordinator
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}"

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        """Return the unique ID of the sensor."""
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        return self.coordinator.last_update_success and self.native_value is not None

    @property
    def native_value(self):
        """Return the timestamp value from the coordinator."""
        try:
            return getattr(self.coordinator, self._attribute, None)
        except AttributeError as e:
            LOGGER.error(
                "Error retrieving attribute '%s' for sensor '%s': %s",
                self._attribute,
                self._name,
                e,
            )
            return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGVehicleSpeedSensor(CoordinatorEntity, SensorEntity):
    """Sensor for Vehicle Speed.

    NOTE: No value retention intentionally — a stale speed value displayed as
    "current speed" would be actively misleading (e.g. showing 80 km/h when
    the car is parked).  HA showing Unknown when data is unavailable is the
    correct behaviour here.
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        field,
        status_type,
        device_class,
        unit,
        icon,
        state_class,
        factor,
        data_type,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._field = field
        self._status_type = status_type
        self._factor = factor
        self._data_type = data_type
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        vin_info = self.coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{field}"

        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def available(self):
        """Return True if the entity is available."""
        # Car unreachable / poll returned no data: report 'unknown'
        # (entity available, value None) rather than 'unavailable'. A stale
        # live reading would be misleading, so we don't retain one here; the
        # Vehicle Reachability sensor signals that the data isn't current.
        # See #238.
        return self.coordinator.last_update_success

    @property
    def native_value(self):
        """Return the speed value."""
        try:
            data = self.coordinator.data.get(self._data_type)
            if data:
                gps = getattr(data, self._status_type, None)
                if gps and gps.wayPoint:
                    speed = gps.wayPoint.speed
                    if speed is not None:
                        return speed * self._factor
        except AttributeError as e:
            LOGGER.error("Error retrieving speed for sensor '%s': %s", self._name, e)
        return None

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info


class SAICMGVehicleReachabilitySensor(CoordinatorEntity, SensorEntity):
    """Multi-state sensor indicating whether the vehicle is reachable / awake.

    States: awake / likely_asleep / unreachable. See coordinator
    .vehicle_reachability for how the state is inferred. Battery voltage is
    exposed only as an attribute (evidence), never as the state driver, because
    the vehicle mis-reports its own aux voltage (issue #235).
    """

    _attr_icon = "mdi:sleep"
    _attr_device_class = SensorDeviceClass.ENUM
    # In the Diagnostic section since 1.4.0-beta13, with Data Freshness and
    # Data Refresh: it describes the connection to the car. Same entity ID,
    # name and states.
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Lets Home Assistant translate the raw state values (which must stay
    # lowercase snake_case, since automations/templates match on them) into
    # friendly display labels via translations/<lang>.json -> entity.sensor.
    _attr_translation_key = "vehicle_reachability"
    _attr_options = [
        VEHICLE_REACHABILITY_AWAKE,
        VEHICLE_REACHABILITY_LIKELY_ASLEEP,
        VEHICLE_REACHABILITY_UNREACHABLE,
    ]

    def __init__(self, coordinator, entry, vin_info, vin):
        """Initialize the reachability sensor."""
        super().__init__(coordinator)
        self._vin = vin
        use_translated_name(self, "Reachability", key="vehicle_reachability")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_vehicle_reachability"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Always available.

        This sensor exists to report that the vehicle can't be reached, so it
        must stay available precisely when polls are failing — otherwise it
        goes unavailable alongside every other sensor at the exact moment the
        user needs it (reported by @SteveMSJ on #238).
        """
        return True

    @property
    def native_value(self):
        """Return the current reachability state."""
        return self.coordinator.vehicle_reachability

    @property
    def extra_state_attributes(self):
        """Supporting evidence — none of this drives the state."""
        attrs = {}

        # Reported aux battery voltage (stored x10). Labelled clearly as
        # vehicle-reported and possibly inaccurate — it is evidence only.
        status = self.coordinator.data.get("status") if self.coordinator.data else None
        basic = getattr(status, "basicVehicleStatus", None)
        raw_voltage = getattr(basic, "batteryVoltage", None) if basic else None
        if isinstance(raw_voltage, (int, float)):
            attrs["reported_battery_voltage"] = round(raw_voltage / 10, 2)
            correction = getattr(
                self.coordinator, "aux_battery_voltage_correction", None
            )
            if correction and raw_voltage not in (0, -128):
                # Models whose own figure is known to read low (see const.py).
                attrs["corrected_battery_voltage"] = corrected_aux_voltage(
                    raw_voltage / 10, correction
                )
        attrs["reported_battery_voltage_note"] = (
            "vehicle-reported; may be inaccurate (see issue #235)"
        )

        # Hours since the car last reported activity.
        last_activity = getattr(self.coordinator, "last_vehicle_activity", None)
        if last_activity is not None:
            from datetime import datetime, timezone

            delta = datetime.now(timezone.utc) - last_activity
            attrs["hours_since_activity"] = round(delta.total_seconds() / 3600, 1)
            attrs["last_activity"] = last_activity.isoformat()

        # Whether the last live command reported the car unreachable (code 4).
        attrs["last_command_unreachable"] = bool(
            getattr(self.coordinator, "_last_command_unreachable", False)
        )

        # Data age (how old the current status is) and whether holiday mode is on.
        last_update = getattr(self.coordinator, "last_update_time", None)
        if last_update is not None:
            from datetime import datetime, timezone

            age = datetime.now(timezone.utc) - last_update
            attrs["data_age_hours"] = round(age.total_seconds() / 3600, 1)
        attrs["holiday_mode"] = bool(getattr(self.coordinator, "holiday_mode", False))

        return attrs


class SAICMGDataFreshnessSensor(CoordinatorEntity, SensorEntity):
    """Diagnostic sensor showing how current the last poll's data was (#238).

    A separate axis from the Reachability sensor: Reachability describes the
    car's state (awake / likely_asleep / unreachable), while this describes the
    data's state. The car can be reachable yet still return cached data.

    States: live / cached / failed. See coordinator.data_freshness.
    """

    _attr_icon = "mdi:database-clock-outline"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Raw state values stay lowercase snake_case (automations/templates match on
    # them); translations/<lang>.json -> entity.sensor.data_freshness provides
    # the friendly display labels.
    _attr_translation_key = "data_freshness"
    _attr_options = [
        DATA_FRESHNESS_LIVE,
        DATA_FRESHNESS_CACHED,
        DATA_FRESHNESS_FAILED,
    ]

    def __init__(self, coordinator, entry, vin_info, vin):
        """Initialize the data freshness sensor."""
        super().__init__(coordinator)
        self._vin = vin
        use_translated_name(self, "Data Freshness")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_data_freshness"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Always available.

        Like the Reachability sensor, this must keep reporting precisely when
        polls are failing — that's when its 'failed' state is most useful — so
        it never goes unavailable alongside the telemetry sensors.
        """
        return True

    @property
    def native_value(self):
        """Return the freshness of the most recent poll (or None before the
        first cycle completes)."""
        return self.coordinator.data_freshness

    @property
    def extra_state_attributes(self):
        """When the current data was last refreshed — supporting evidence."""
        attrs = {}
        last_update = getattr(self.coordinator, "last_update_time", None)
        if last_update is not None:
            attrs["last_update"] = last_update.isoformat()
        return attrs



class SAICMGChargingDataFreshnessSensor(CoordinatorEntity, SensorEntity):
    """Diagnostic sensor: how current the charging figures are (#262).

    The charging endpoint fails independently of vehicle status -- sometimes
    for hours -- and while it does, every charging sensor holds its last
    value. The Data Freshness sensor can't show that: it only reflects the
    vehicle-status poll, so it can read "live" while the charging figures
    are hours old. This covers the charging endpoint on its own axis.

    States: live / stale / no_data. See logic.ChargingFreshnessTracker.
    Icons per state come from icons.json via the translation key.
    """

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "charging_data_freshness"
    _attr_options = list(CHARGING_DATA_FRESHNESS_STATES)

    def __init__(self, coordinator, entry, vin_info, vin):
        """Initialize the charging data freshness sensor."""
        super().__init__(coordinator)
        self._vin = vin
        use_translated_name(self, "Charging Data Freshness")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_charging_data_freshness"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Always available -- its 'stale' state matters most precisely when
        the charging endpoint (or the whole poll) is failing."""
        return True

    @property
    def native_value(self):
        """live / stale / no_data, or None before the first attempt."""
        return self.coordinator.charging_data_freshness

    @property
    def extra_state_attributes(self):
        """last_success, data_age_minutes, stale_since, consecutive_failures
        and last_error -- see logic.ChargingFreshnessTracker.attributes."""
        from datetime import datetime, timezone

        attrs = self.coordinator.charging_freshness.attributes(
            datetime.now(timezone.utc)
        )
        # Phantom since-charge counter resets (#262): whether figures are
        # currently being held over one, and when the last was ignored.
        guard = getattr(self.coordinator, "counter_reset_guard", None)
        if guard is not None:
            attrs.update(guard.attributes())
        return attrs


class SAICMGChargingDataLastUpdatedSensor(CoordinatorEntity, SensorEntity):
    """When the charging figures were last genuinely refreshed (#262).

    A timestamp, so dashboards render it natively as "12 minutes ago" and
    automations can compare it against now() -- the companion to Charging
    Data Freshness for anyone who wants the age rather than the state.
    Unknown until the charging endpoint first answers after a restart.
    """

    _attr_icon = "mdi:ev-station"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, vin_info, vin):
        """Initialize the charging data last-updated sensor."""
        super().__init__(coordinator)
        self._vin = vin
        use_translated_name(self, "Charging Data Last Updated")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_charging_data_last_updated"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Always available -- a failing poll is exactly when the age of the
        last good charging data is worth seeing."""
        return True

    @property
    def native_value(self):
        """UTC datetime of the last successful charging fetch, or None."""
        return self.coordinator.charging_freshness.last_success

class SAICMGClimateModeSensor(CoordinatorEntity, SensorEntity):
    """The car's actual climate mode, decoded from remoteClimateStatus.

    Unlike the simple HVAC Status binary sensor (on / not-on), this reports
    which mode the car is actually running — off / cool / fan_only / heat /
    heat_cool / defrost — giving automations and voice assistants a detailed
    read-back that matches what was requested via the climate entity, A/C
    switch or mode select. Uses the same per-model status maps as the
    climate entity, so all of them agree.
    """

    _attr_icon = "mdi:air-conditioner"
    _attr_device_class = SensorDeviceClass.ENUM
    # Lets Home Assistant translate the raw (lowercase snake_case) state values
    # into friendly labels via translations/<lang>.json -> entity.sensor.
    _attr_translation_key = "climate_mode"
    _attr_options = ["off", "cool", "fan_only", "heat", "heat_cool", "defrost", "on_local", "unknown"]

    def __init__(self, coordinator, entry, vin_info, vin):
        """Initialize the Climate Mode sensor."""
        super().__init__(coordinator)
        self._vin = vin
        use_translated_name(self, "Climate Mode")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_climate_mode_sensor"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def native_value(self):
        """Return the decoded climate mode (None when no status is available)."""
        return self.coordinator.climate_mode_from_status()


# ── Trip & efficiency statistics (#301) ──────────────────────────────────────

# HA's energy_distance device class makes km/kWh sensors user-switchable to
# mi/kWh or kWh/100km, exactly like the mileage sensor's km<->mi conversion.
# It has been in Home Assistant since 2025.2, and 2025.12 or later is required
# (hacs.json), so it is always available.
ENERGY_DISTANCE_DEVICE_CLASS = SensorDeviceClass.ENERGY_DISTANCE

# Keys copied into the efficiency sensors' attributes so a single entity
# carries the full breakdown of the last trip.
_TRIP_ATTR_KEYS = (
    "distance_km",
    "distance_mi",
    "distance_km_counter",
    "distance_mi_counter",
    "distance_km_odometer",
    "distance_mi_odometer",
    "duration_s",
    "soc_used_pct",
    "energy_kWh",
    "efficiency_km_per_kWh",
    "efficiency_mi_per_kWh",
    "consumption_kWh_per_100km",
    "consumption_kWh_per_100mi",
    "energy_kWh_counter",
    "efficiency_km_per_kWh_counter",
    "efficiency_mi_per_kWh_counter",
    "consumption_kWh_per_100km_counter",
    "consumption_kWh_per_100mi_counter",
    "energy_kWh_soc",
    "efficiency_km_per_kWh_soc",
    "efficiency_mi_per_kWh_soc",
    "consumption_kWh_per_100km_soc",
    "consumption_kWh_per_100mi_soc",
    "fuel_used_pct",
    "fuel_tank_litres",
    "fuel_used_litres",
    "fuel_consumption_L_per_100km",
    "fuel_economy_mpg_uk",
    "fuel_economy_mpg_us",
    "charged_during_park",
    "refuel_detected",
    "start_ts",
    "end_ts",
    "retrospective",
    "timing",
    "counter_reset_detected",
    # #407: why a trip has no headline efficiency, or where its end-of-trip
    # battery level came from.
    "short_trip",
    "closed_at_plug_in",
    "end_soc_before_charging",
)


class SAICMGLastTripSensor(CoordinatorEntity, SensorEntity):
    """A single value from the last completed trip (#301).

    Reads ``coordinator.trip_stats.last_trip`` — populated when a drive ends
    (power-off transition). Optionally exposes the full trip breakdown as
    attributes so one entity carries distance, energy, SOC used, etc.
    """

    def __init__(
        self,
        coordinator,
        entry,
        name,
        key,
        device_class,
        unit,
        icon,
        state_class=None,
        with_attributes=False,
    ):
        super().__init__(coordinator)
        self._name = name
        use_translated_name(self, self._name)
        self._key = key
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_state_class = state_class
        self._with_attributes = with_attributes
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_last_trip_{key}"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    def _trip(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        return stats.last_trip if stats is not None else None

    @property
    def available(self):
        # Stay available and show "unknown" (rather than "unavailable") when
        # this trip has no value for the key — e.g. no efficiency because a
        # charge spanned the trip, or SOC was missing. Cleaner than dropping the
        # entity out of dashboards/history; the sensor is working, it just has
        # no value for this trip.
        return True

    @property
    def native_value(self):
        trip = self._trip()
        if trip is None:
            return None
        return trip.get(self._key)

    @property
    def extra_state_attributes(self):
        if not self._with_attributes:
            return None
        trip = self._trip()
        if not trip:
            return None
        return {k: trip.get(k) for k in _TRIP_ATTR_KEYS if trip.get(k) is not None}


class SAICMGEfficiencySinceChargeSensor(CoordinatorEntity, SensorEntity):
    """Electric efficiency since the last charge (#301).

    Derived from the API's own ``mileageSinceLastCharge`` /
    ``powerUsageSinceLastCharge`` (rvsChargeStatus), so it needs no persistence
    or trip tracking — the car provides both distance and energy since the last
    charge directly.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        # "(Driving and Parked)" since 1.4.0-beta13, beside the Driving Only
        # one: the car's counters include energy used while parked. Only the
        # name shown changed; the unique ID, so the entity ID of an existing
        # install, is the same.
        self._name = "Efficiency Since Last Charge (Driving and Parked)"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:gauge"
        self._attr_device_class = ENERGY_DISTANCE_DEVICE_CLASS
        self._attr_native_unit_of_measurement = "km/kWh"
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_efficiency_since_charge"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    def _compute(self):
        charging = self.coordinator.data.get("charging")
        rcs = getattr(charging, "rvsChargeStatus", None) if charging else None
        if rcs is None:
            return None
        dist_raw = getattr(rcs, "mileageSinceLastCharge", None)
        energy_raw = getattr(rcs, "powerUsageSinceLastCharge", None)
        if dist_raw is None or energy_raw is None:
            return None
        energy = energy_raw * DATA_DECIMAL_CORRECTION
        # Correct PHEV energy inflation (e.g. HS PHEV) so the efficiency is real
        # — mirrors the Power Usage Since Last Charge sensor. Distance untouched.
        correction = getattr(self.coordinator, "charging_capacity_correction", None)
        if correction is not None:
            energy = energy * correction
        return compute_since_charge_efficiency(
            dist_raw * DATA_DECIMAL_CORRECTION, energy
        )

    @property
    def available(self):
        # Show "unknown" (not "unavailable") when there's nothing to compute
        # yet — e.g. while charging or right after a charge, when 0 km have been
        # driven since the last charge. The sensor is working; it just has no
        # value at this moment, so keep it present rather than dropping it out.
        return True

    @property
    def native_value(self):
        result = self._compute()
        return None if result is None else result["efficiency_km_per_kWh"]

    @property
    def extra_state_attributes(self):
        result = self._compute()
        if result is not None and is_india_backend(getattr(self.coordinator, "client", None)):
            rcs = getattr(self.coordinator.data.get("charging"), "rvsChargeStatus", None)
            result["india_provenance"] = compact_india_provenance({
                "distance": {**india_field_provenance(rcs, "mileageSinceLastCharge"), "factor": DATA_DECIMAL_CORRECTION},
                "energy": {**india_field_provenance(rcs, "powerUsageSinceLastCharge"),
                           "factor": DATA_DECIMAL_CORRECTION,
                           "energy_correction": getattr(self.coordinator, "charging_capacity_correction", None)},
                "calculation": "distance / corrected energy",
            }, kind="sensor")
        return result


class _DrivingSinceChargeBase(CoordinatorEntity, SensorEntity):
    """Shared by the two sensors that split the energy since the last charge
    into driving and parked (see trip_stats.compute_driving_since_charge)."""

    def __init__(self, coordinator, entry, name, key):
        super().__init__(coordinator)
        vin_info = coordinator.vin_info
        use_translated_name(self, name)
        self._attr_unique_id = f"{entry.entry_id}_{vin_info.vin}_{key}"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        # Unknown rather than unavailable when there's nothing to show yet
        # (no charging data, or no drive since the charge).
        return True

    def _compute(self):
        data = self.coordinator.data or {}
        total_km, total_kwh = self.coordinator._extract_since_charge(data.get("charging"))
        trip_stats = getattr(self.coordinator, "trip_stats", None)
        return compute_driving_since_charge(
            getattr(trip_stats, "driving_since_charge", None),
            total_km,
            total_kwh,
            open_trip_start=getattr(trip_stats, "open_snapshot", None),
        )

    @property
    def extra_state_attributes(self):
        result = self._compute()
        if result is not None and is_india_backend(getattr(self.coordinator, "client", None)):
            rcs = getattr((self.coordinator.data or {}).get("charging"), "rvsChargeStatus", None)
            result["india_provenance"] = compact_india_provenance({
                **(result.get("india_provenance") or {}),
                "distance_since_charge": {**india_field_provenance(rcs, "mileageSinceLastCharge"), "factor": DATA_DECIMAL_CORRECTION},
                "energy_since_charge": {**india_field_provenance(rcs, "powerUsageSinceLastCharge"),
                                        "factor": DATA_DECIMAL_CORRECTION,
                                        "energy_correction": getattr(self.coordinator, "charging_capacity_correction", None)},
            }, kind="driving")
        elif result is not None:
            result.pop("india_provenance", None)
        return result


class SAICMGDrivingEfficiencySinceChargeSensor(_DrivingSinceChargeBase):
    """Efficiency since the last charge, counting only the drives.

    The trips since the charge added up -- each trip's energy is the car's
    own since-charge counter across that drive -- so the energy used while
    parked is left out. Efficiency Since Last Charge (Driving and Parked)
    divides everything the car has used since the charge by the same
    distance.
    """

    def __init__(self, coordinator, entry):
        super().__init__(
            coordinator,
            entry,
            "Efficiency Since Last Charge (Driving Only)",
            "efficiency_since_charge_driving",
        )
        self._attr_icon = "mdi:gauge"
        self._attr_device_class = ENERGY_DISTANCE_DEVICE_CLASS
        self._attr_native_unit_of_measurement = "km/kWh"
        self._attr_state_class = "measurement"

    @property
    def native_value(self):
        result = self._compute()
        return None if result is None else result["efficiency_km_per_kWh"]


class SAICMGParkedEnergySinceChargeSensor(_DrivingSinceChargeBase):
    """Energy the car has used while not being driven, since the last charge.

    Everything since the charge (the car's counter) less what the drives
    used: keeping the 12 V battery topped up, battery management, and
    climate run while parked. Frozen during a drive, which isn't parked.
    No state class: it starts again at each charge, and a drive whose
    energy comes from the battery level rather than the counter can move it
    a little either way, which long-term statistics would misread.
    """

    def __init__(self, coordinator, entry):
        super().__init__(
            coordinator,
            entry,
            "Parked Energy Since Last Charge",
            "parked_energy_since_charge",
        )
        self._attr_icon = "mdi:car-clock"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
        self._attr_suggested_display_precision = 2

    @property
    def native_value(self):
        result = self._compute()
        return None if result is None else result["parked_energy_kWh"]


class SAICMGBatteryEnergySensor(CoordinatorEntity, SensorEntity):
    """Energy currently held in the battery, in kWh.

    Two sources, in this order:

    1. SOC% x the resolved usable capacity, whenever we have a capacity we
       trust (a user override or our per-model profile).
    2. The car's own pack-energy figure, when we have no capacity at all.

    That order is deliberate, and it is the REVERSE of how this sensor
    originally shipped. Preferring the car's figure looked obviously right --
    the car ought to know its own pack better than we do -- but @SteveMSJ
    showed (#371) that on the cars where it matters, it doesn't:

        MG4 Trophy LR: SOC 72.7%, reported 52.70 kWh. 52.70 / 0.727 = 72.5,
        exactly the API's placeholder capacity, NOT the owner's 61.7 kWh
        override.

        MGS6: SOC 74.8%, reported 54.3 kWh, implying 72.6 kWh against a
        profile capacity of 74.3.

    So the reported figure behaves as SOC x a nominal pack size the car holds
    internally, rather than an independent BMS measurement. It therefore adds
    no information the SOC does not already carry, while inheriting a capacity
    we have specifically decided not to trust -- and it did so silently, since
    ``source: reported`` reads as authoritative. Preferring it defeated the
    battery capacity override, which exists precisely to correct that number.

    The reported route is kept for the case where it IS the only real source:
    a car with no capacity resolvable at all, so there is nothing to calculate
    from.

    India-region cars were that case until the ``derived`` capacity tier
    landed. They report genuine pack energy in kWh from the BMS and carry no
    capacity field, so a capacity is now derived from those same two figures
    (energy / SOC) -- which puts them on the calculated route above 25% SOC,
    reading ``estimated``. That is not a regression: the derivation inverts
    the multiplication, so SOC x derived capacity returns the pack energy the
    car reported, to within the 0.1 kWh the derived figure is rounded to.
    Below 25% SOC the derivation is withheld (the division stops being
    trustworthy there), no capacity resolves, and this sensor falls back to
    ``reported`` -- the same number by a shorter route. So on an India car the
    ``source`` attribute flips across that threshold while the value does not.

    The ``source`` attribute says which was used: ``estimated`` or
    ``reported``.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        vin_info = coordinator.vin_info
        use_translated_name(self, "Battery Energy")
        self._attr_unique_id = f"{entry.entry_id}_{vin_info.vin}_battery_energy"
        self._attr_device_class = SensorDeviceClass.ENERGY_STORAGE
        self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
        self._attr_state_class = "measurement"
        self._attr_icon = "mdi:battery-charging-medium"
        self._attr_suggested_display_precision = 2
        self._device_info = create_device_info(coordinator, entry.entry_id)
        self._source = None

    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        return self.coordinator.last_update_success and self.native_value is not None

    @property
    def native_value(self):
        charging_data = (self.coordinator.data or {}).get("charging")

        # Preferred: SOC x the capacity we resolved, so a capacity override or
        # profile figure actually governs this sensor (#371).
        # NB: _extract_soc_pct takes basicVehicleStatus, NOT the top-level
        # status object. Passing the latter silently loses the extendedData1
        # fallback inside it, so a charging-endpoint dropout would blank this
        # sensor instead of falling through -- the same mistake that left
        # Efficiency Since Charge permanently Unknown on every car (#262).
        status = (self.coordinator.data or {}).get("status")
        basic_status = getattr(status, "basicVehicleStatus", None)
        soc = self.coordinator._extract_soc_pct(basic_status, charging_data)
        capacity = self.coordinator.effective_battery_capacity_kwh
        if soc is not None and capacity:
            self._source = "estimated"
            return round(soc / 100.0 * capacity, 3)

        # No capacity to calculate from (an unprofiled car with no override,
        # or India, whose frames carry no capacity field). The car's own
        # pack-energy figure is then the only source there is.
        reported = self.coordinator._extract_pack_energy_kwh(charging_data)
        if reported is not None and reported >= 0:
            self._source = "reported"
            return round(reported, 3)

        self._source = None
        return None

    @property
    def extra_state_attributes(self):
        if self.native_value is None or self._source is None:
            return None
        attrs = {"source": self._source}
        capacity = self.coordinator.effective_battery_capacity_kwh
        if capacity:
            attrs["usable_capacity_kWh"] = capacity
        status = (self.coordinator.data or {}).get("status")
        basic = getattr(status, "basicVehicleStatus", None)
        charging = (self.coordinator.data or {}).get("charging")
        if (is_india_backend(getattr(self.coordinator, "client", None))
                and india_measurements(basic, charging)):
            rcs = getattr(charging, "rvsChargeStatus", None)
            attrs["india_provenance"] = compact_india_origin(
                {"source": "derived", "operation": "soc / 100 * capacity",
                 "inputs": {"soc_pct": india_measurement(basic, charging, "soc", provenance=True)[1],
                            "capacity_kwh": self.coordinator._india_capacity_provenance(charging)}}
                if self._source == "estimated" else india_field_provenance(rcs, "packEnergyKwh")
            )
        return attrs


class SAICMGMeasuredBatteryCapacitySensor(CoordinatorEntity, SensorEntity):
    """Battery Capacity (Measured Over Time).

    The battery's usable capacity worked out from the integration's own
    measurements: on each big charge (30%+ added), the energy measured going
    into the pack divided by the % added -- 25 kWh for 33% is 75.8 kWh. The
    state is the average of the last five such charges. Unlike Estimated
    Range After Charging it doesn't depend on driving, weather or the target
    SOC, so its trend over months is a fair view of battery fade (asked for by
    an IM6 owner wanting evidence for MG). Measured at the battery, so a bit
    below the nominal pack size.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Battery Capacity (Measured Over Time)"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:battery-heart-variant"
        self._attr_device_class = SensorDeviceClass.ENERGY_STORAGE
        self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_battery_capacity_measured"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        # Unknown, not unavailable, until the first qualifying charge.
        return True

    def _samples(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        return list(getattr(stats, "capacity_samples", None) or []) if stats else []

    @property
    def native_value(self):
        return measured_capacity(self._samples())

    def _adding_up(self):
        """Charges since the car was last driven, adding up towards one that
        counts (from 2.0.0-beta08)."""
        stats = getattr(self.coordinator, "trip_stats", None)
        parts = list(getattr(stats, "capacity_parts", None) or []) if stats else []
        if not parts:
            return {}
        return {
            "adding_up_charges": len(parts),
            "adding_up_soc_added_pct": round(
                sum(p.get("soc_added_pct") or 0 for p in parts), 1
            ),
        }

    def _last_charge(self):
        """What happened to the last finished charge (from 2.0.1-beta01):
        counted, adding up, or why it was left out (see
        trip_stats.CAPACITY_RESULTS)."""
        stats = getattr(self.coordinator, "trip_stats", None)
        last = getattr(stats, "capacity_last_charge", None) if stats else None
        if not isinstance(last, dict) or not last.get("result"):
            return {}
        return {
            "last_charge_result": last.get("result"),
            "last_charge_at": last.get("charged_at"),
            "last_charge_soc_added_pct": last.get("soc_added_pct"),
        }

    @property
    def extra_state_attributes(self):
        samples = self._samples()
        if not samples:
            return {**self._adding_up(), **self._last_charge()} or None
        latest = samples[-1]
        attrs = {
            "charges_in_average": len(samples),
            "latest_charge_capacity_kWh": latest.get("capacity_kWh"),
            "latest_charge_energy_kWh": latest.get("energy_kWh"),
            "latest_charge_soc_added_pct": latest.get("soc_added_pct"),
            "latest_charge_at": latest.get("at"),
            "recent_charges_kWh": [s.get("capacity_kWh") for s in samples],
            # Each of those charges in full, oldest first: when it finished,
            # the % it added, the energy measured going in and the capacity
            # that gives. recent_charges_kWh alone couldn't say which charge
            # moved the figure (an IM6 owner charging from a socket while
            # following his solar, 20 Nov 2026).
            "recent_charges": [
                {
                    "charged_at": s.get("at"),
                    "soc_added_pct": s.get("soc_added_pct"),
                    "energy_kWh": s.get("energy_kWh"),
                    "capacity_kWh": s.get("capacity_kWh"),
                    # Several smaller charges added up (from 2.0.0-beta08).
                    **({"charges": s["charges"]} if s.get("charges") else {}),
                }
                for s in samples
            ],
        }
        attrs.update(self._adding_up())
        attrs.update(self._last_charge())
        average = measured_capacity(samples)
        usable = getattr(self.coordinator, "effective_battery_capacity_kwh", None)
        if usable:
            attrs["usable_capacity_kWh"] = usable
            if average:
                attrs["percent_of_usable"] = round(average / usable * 100.0, 1)
        return attrs


class SAICMGBatteryHealthSensor(CoordinatorEntity, SensorEntity):
    """Battery Health (Estimated).

    Battery Capacity (Measured Over Time) as a % of the car's own figure from
    its first five big charges, or of an official health % the owner enters in
    Configure (see trip_stats.battery_health). Named "Estimated" so nobody
    takes it for a reading from the car or a battery test: SAIC's API and the
    iSmart app have no health figure at all.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Battery Health (Estimated)"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:battery-heart-outline"
        self._attr_native_unit_of_measurement = PERCENTAGE
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_battery_health"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        # Unknown, not unavailable, until there are enough charges.
        return True

    def _stats(self):
        return getattr(self.coordinator, "trip_stats", None)

    def _health(self):
        stats = self._stats()
        if stats is None:
            return None
        return battery_health(
            getattr(stats, "capacity_samples", None),
            getattr(stats, "health_baseline", None),
            getattr(stats, "health_official", None),
        )

    @property
    def native_value(self):
        health = self._health()
        return health["value"] if health else None

    @property
    def extra_state_attributes(self):
        stats = self._stats()
        if stats is None:
            return None
        health = self._health()
        samples = list(getattr(stats, "capacity_samples", None) or [])
        attrs = {"estimate": True}
        if health is None:
            attrs["source"] = None
            attrs["charges_until_baseline"] = max(
                0, HEALTH_BASELINE_CHARGES - len(samples)
            )
            return attrs
        attrs["source"] = health["source"]
        attrs["current_capacity_kWh"] = health["current_kWh"]
        attrs["reference_capacity_kWh"] = health["reference_kWh"]
        if health["source"] == "official":
            official = getattr(stats, "health_official", None) or {}
            attrs["official_health_pct"] = health["reference_pct"]
            attrs["official_entered_at"] = official.get("entered_at")
            if not health["reference_kWh"]:
                attrs["charges_until_baseline"] = max(
                    0, HEALTH_BASELINE_CHARGES - len(samples)
                )
        else:
            baseline = getattr(stats, "health_baseline", None) or {}
            attrs["baseline_set_at"] = baseline.get("set_at")
        return attrs


class SAICMGLastChargeEnergySensor(CoordinatorEntity, SensorEntity):
    """Energy delivered into the battery by the last completed charge (#262).

    An ESTIMATE: the battery % added times the battery size held for the
    model (``method: soc``), or the car's own pack-energy figure, which is
    the same arithmetic done by the car (``method: counter``). Named "Last
    Charge Energy (Estimated)" from 2.0.1-beta03, beside Last Charge Energy
    (Measured); its translation key and entity ID are unchanged.

    The API reports charging power live, and ``powerUsageSinceLastCharge``
    (energy taken *out* since the charge), but has no field for how much a
    charge put *in* — there is no ``lastChargeStartingPower`` to subtract
    from ``lastChargeEndingPower``. So the session is measured across its
    start/end boundaries by the coordinator; see
    trip_stats.compute_charge_session for the two methods and their tradeoffs.

    This is energy measured at the *battery*, so it will read lower than a
    wall meter or a smart charger, which also pay for charger and cable
    losses. Handy when charging away from home and settling up with whoever's
    electricity you borrowed.
    """

    _CHARGE_ATTR_KEYS = (
        "energy_added_kWh",
        "energy_added_kWh_soc",
        "energy_added_kWh_counter",
        "method",
        "soc_start_pct",
        "soc_end_pct",
        "soc_added_pct",
        "range_added_km",
        "range_start_km",
        "range_end_km",
        "duration_s",
        "duration_source",
        # True for a charge that started and finished between two readings
        # (quiet hours): the energy is known, the duration is not.
        "reconstructed",
        "interruptions",
        "paused_s",
        "unmeasured_pauses",
        "average_power_kW",
        # A third energy figure: pack power added up over the readings taken
        # during the charge (#407). How good it is depends on how often the
        # car was polled, which the last two say.
        "energy_measured_kWh",
        "energy_measured_estimated_kWh",
        "energy_measured_samples",
        "energy_measured_max_gap_s",
        "energy_measured_ignored_zero_samples",
        "energy_measured_unseen_s",
        # The same from the on-board charger's AC input, on the cars that
        # report it (2.0.1-beta03, for Last Charge Energy (Measured)).
        "energy_input_measured_kWh",
        "energy_input_measured_estimated_kWh",
        "energy_input_measured_samples",
        "energy_input_measured_max_gap_s",
        "energy_input_measured_unseen_s",
        "odometer_km",
        # When the charge itself started and ended, from the car's record.
        "charge_start_ts",
        "charge_end_ts",
        # When the integration's own readings were taken: the last one before
        # charging and the first one after it. NOT the charge's start and end
        # (a car waiting for its schedule can sit plugged in long before).
        "start_ts",
        "end_ts",
    )

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Last Charge Energy (Estimated)"
        use_translated_name(self, self._name, key="last_charge_energy")
        self._attr_icon = "mdi:battery-charging-medium"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
        # No state_class. Home Assistant only accepts total/total_increasing
        # alongside device_class energy, and neither describes this: it is a
        # per-charge figure that jumps to an unrelated value each session
        # rather than accumulating. "measurement" was invalid and logged a
        # warning; declaring a total here would instead feed nonsense into
        # long-term statistics, which is worse than having none.
        self._attr_state_class = None
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_last_charge_energy"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    def _charge(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        return stats.last_charge if stats is not None else None

    @property
    def available(self):
        # Show "unknown" rather than dropping out before the first charge has
        # been observed end-to-end — the sensor works, it just has nothing yet.
        return True

    @property
    def native_value(self):
        charge = self._charge()
        return charge.get("energy_added_kWh") if charge else None

    @property
    def extra_state_attributes(self):
        charge = self._charge()
        if not charge:
            return None
        return {
            k: charge.get(k) for k in self._CHARGE_ATTR_KEYS if charge.get(k) is not None
        }


class SAICMGMeasuredChargeEnergySensor(CoordinatorEntity, SensorEntity):
    """Last Charge Energy (Measured): the energy the charges since the car was
    last driven took, measured, never estimated from the battery %.

    For the Spritmonitor integration's charging log (matbott/
    home_assistant_Spritmonitor), which reads a car's "energy of the last
    charge" when the wallbox didn't measure it (public charging), and won't
    use one worked out from the battery %. Only there when ticked in
    Configure.

    Each charge's figure is the power readings taken through it added up:
    the on-board charger's AC input (wall side) on the cars whose scales are
    known (MG4, MGS6), otherwise the battery's (see
    trip_stats.measured_charge_figure). On James's MGS6, Dec 2026, the
    battery's came out 9-13 % under his Ohme's meter on every home charge,
    the charger input's about 3 %. The charges since the car was last driven
    are added up, as Spritmonitor counts everything while parked as one
    charge; the total updates as each one ends and is kept until the first
    charge after the next drive. Unknown when a charge in it couldn't be
    measured (more than an hour without a reading, or more than a quarter
    filled in): better nothing sent than a figure far too low.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        use_translated_name(self, "Last Charge Energy (Measured)")
        self._attr_icon = "mdi:meter-electric"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
        # No state_class, as for Last Charge Energy: a per-charge figure,
        # neither a total nor a measurement.
        self._attr_state_class = None
        self._attr_unique_id = (
            f"{entry.entry_id}_{coordinator.vin_info.vin}_last_charge_energy_measured"
        )
        self._attr_device_info = create_device_info(coordinator, entry.entry_id)

    def _since(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        since = getattr(stats, "measured_since_drive", None) if stats else None
        return since if isinstance(since, dict) else None

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        since = self._since()
        if not since or since.get("not_measured") or not since.get("sources"):
            return None
        return since.get("kWh")

    @property
    def extra_state_attributes(self):
        since = self._since()
        if not since:
            return None
        sources = since.get("sources") or []
        attrs = {
            "charges": since.get("charges"),
            "measured_at": sources[0] if len(sources) == 1 else ("mixed" if sources else None),
            "first_charge_start": since.get("first_charge_start"),
            "last_charge_end": since.get("last_charge_end"),
            "not_measured": since.get("not_measured"),
        }
        return {k: v for k, v in attrs.items() if v is not None}


class SAICMGLastChargeRangeSensor(CoordinatorEntity, SensorEntity):
    """Electric range added by the last completed charge (#262).

    A first-class sensor rather than only an attribute on Last Charge Energy,
    because attributes are never unit-converted by Home Assistant. Declaring
    DISTANCE in kilometres lets HA present miles to users whose system is
    imperial — which most of the people asking for this figure are — instead
    of a raw km number sitting next to an Electric Range sensor showing miles.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Last Charge Range Added"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:map-marker-distance"
        self._attr_device_class = SensorDeviceClass.DISTANCE
        self._attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_last_charge_range_added"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        return True

    def _charge(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        return stats.last_charge if stats is not None else None

    @property
    def native_value(self):
        charge = self._charge()
        return charge.get("range_added_km") if charge else None

    @property
    def extra_state_attributes(self):
        charge = self._charge()
        if not charge:
            return None
        return {
            k: charge.get(k)
            for k in ("range_start_km", "range_end_km", "start_ts", "end_ts")
            if charge.get(k) is not None
        }


class SAICMGLastChargeDurationSensor(CoordinatorEntity, SensorEntity):
    """Time the last completed charge spent charging (#262).

    The car's own Charging Duration counter starts again from zero whenever
    charging pauses and restarts, so by the end of a charge it only covers the
    final stretch. This is the whole charge: first start to end, less the
    pauses the car reported (see trip_stats.compute_charge_session).

    A first-class sensor rather than only the ``duration_s`` attribute on Last
    Charge Energy, because an attribute is a bare number of seconds with no
    unit. Declared as a DURATION in minutes -- the same unit as Charging
    Duration, so the two read side by side -- and Home Assistant lets the
    display unit be changed to hours or seconds per entity.

    Updates once, when a charge ends, and keeps that value until the next
    charge ends.
    """

    _CHARGE_ATTR_KEYS = (
        # The exact figure, in seconds, that the state is rounded from.
        "duration_s",
        # car / car_partial / polls / not_seen: where the duration came from.
        # car_partial means the real start was never seen, so the figure is
        # too short; not_seen, a charge no reading saw running, so there is
        # no duration at all.
        "duration_source",
        "interruptions",
        "paused_s",
        # Restarts whose pause wasn't seen: not in paused_s, so in the duration.
        "unmeasured_pauses",
        "charge_start_ts",
        "charge_end_ts",
    )

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Last Charge Duration"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:timer-check-outline"
        self._attr_device_class = SensorDeviceClass.DURATION
        self._attr_native_unit_of_measurement = UnitOfTime.MINUTES
        self._attr_suggested_display_precision = 0
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_last_charge_duration"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        # "unknown" until the first charge has been seen end to end, rather
        # than dropping out: the sensor works, it just has nothing yet.
        return True

    def _charge(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        return stats.last_charge if stats is not None else None

    @property
    def native_value(self):
        charge = self._charge()
        seconds = charge.get("duration_s") if charge else None
        # A charge stored without a usable duration (or a nonsense negative
        # one) has nothing to show; 0 would read as "a charge that took no
        # time".
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            return None
        if seconds <= 0:
            return None
        return round(seconds * SECONDS_TO_MINUTES, 1)

    @property
    def extra_state_attributes(self):
        charge = self._charge()
        if not charge:
            return None
        return {
            k: charge.get(k) for k in self._CHARGE_ATTR_KEYS if charge.get(k) is not None
        }


class SAICMGChargeSessionDurationSensor(CoordinatorEntity, SensorEntity):
    """Time spent charging in the current charge, or the last one (#262).

    Three sensors, three questions:

    * Charging Duration -- the car's own counter for the stretch of charging
      now running. It restarts whenever charging pauses and resumes.
    * Last Charge Duration -- the whole of the last *completed* charge. It
      changes once, when a charge ends.
    * this one -- the whole charge while it is still going: the stretches
      already finished plus the one running, pauses left out. When the charge
      ends it holds the total (the same figure as Last Charge Duration) until
      the next charge starts.

    It moves when the car is polled, so it steps at the charging polling
    interval rather than ticking. See trip_stats.charge_session_progress.

    Minutes, like the other two, so all three can share a graph.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Charge Session Duration"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:timer-sand"
        self._attr_device_class = SensorDeviceClass.DURATION
        self._attr_native_unit_of_measurement = UnitOfTime.MINUTES
        self._attr_suggested_display_precision = 0
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_charge_session_duration"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        # "unknown" until a charge has been seen, rather than dropping out.
        return True

    def _session(self):
        stats = getattr(self.coordinator, "trip_stats", None)
        return stats.charge_session() if stats is not None else None

    @property
    def native_value(self):
        session = self._session()
        seconds = session.get("duration_s") if session else None
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            return None
        if seconds < 0:
            return None
        # A charge that has only just started is 0, not unknown; a finished
        # one with no duration has nothing to show.
        if seconds == 0 and not session.get("in_progress"):
            return None
        return round(seconds * SECONDS_TO_MINUTES, 1)

    @property
    def extra_state_attributes(self):
        session = self._session()
        if not session:
            return None
        # in_progress first; paused_s and interruptions always present (0 when
        # the charge has not paused) so a dashboard can rely on them.
        attrs = {
            "in_progress": bool(session.get("in_progress")),
            "duration_s": session.get("duration_s"),
            "paused_s": int(session.get("paused_s") or 0),
            "interruptions": int(session.get("interruptions") or 0),
        }
        for key in (
            "duration_source", "charge_start_ts", "charge_end_ts", "as_of",
            "unmeasured_pauses",
        ):
            if session.get(key) is not None:
                attrs[key] = session[key]
        if (is_india_backend(getattr(self.coordinator, "client", None))
                and session.get("india_provenance") is not None):
            attrs["india_provenance"] = compact_india_provenance(
                session["india_provenance"], kind="charge"
            )
        return attrs


def _basic_status(coordinator):
    data = getattr(coordinator, "data", None) or {}
    return getattr(data.get("status"), "basicVehicleStatus", None)


def _chrg_mgmt(coordinator):
    data = getattr(coordinator, "data", None) or {}
    return getattr(data.get("charging"), "chrgMgmtData", None)


def _raw_number(source, field):
    """A numeric field, or None when it is missing or the car's "no value"."""
    raw = getattr(source, field, None) if source is not None else None
    if not isinstance(raw, (int, float)) or isinstance(raw, bool) or raw == -128:
        return None
    return raw


class _SAICMGSimpleSensor(CoordinatorEntity, SensorEntity):
    """Shared plumbing for the small sensors below: naming, and holding the
    last good reading through a poll that returned nothing (#238) rather
    than dropping to unavailable."""

    _key = ""
    _label = ""

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = self._label
        use_translated_name(self, self._name)
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{self._key}"
        self._device_info = create_device_info(coordinator, entry.entry_id)
        self._last_valid_value = None

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        return True

    def _read(self):
        raise NotImplementedError

    @property
    def native_value(self):
        value = self._read()
        if value is None:
            return self._last_valid_value
        self._last_valid_value = value
        return value


class SAICMGJourneyDistanceSensor(_SAICMGSimpleSensor):
    """The car's own distance for the journey in progress, or the last one
    (#408, requested by @hoffeck).

    ``currentJourneyDistance`` is in tenths of a kilometre and tracks the
    odometer exactly. Seen on an MGS6 and an MG HS PHEV:

    * it starts from 0 when the car is switched on for a new journey
      (``currentJourneyId`` goes up in the same reading);
    * it holds its final value after the car is switched off;
    * it also goes back to 0 when charging starts, without a new journey.

    So it is "this journey so far" while driving and "the last journey"
    afterwards, until the next journey or the next charge. The journey number
    is in the attributes.
    """

    _key = "journey_distance"
    _label = "Journey Distance"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:map-marker-path"
        self._attr_device_class = SensorDeviceClass.DISTANCE
        self._attr_native_unit_of_measurement = UnitOfLength.KILOMETERS

    @staticmethod
    def reported_by(coordinator) -> bool:
        """Whether to create the sensor for this car.

        No, only when the car answered and the field was not there. If the
        car could not be reached while Home Assistant was starting there is
        no way to tell, and leaving the sensor out would make it vanish until
        the next reload -- so it is created and reads unknown until the car
        answers.
        """
        basic = _basic_status(coordinator)
        if basic is None:
            return True
        return _raw_number(basic, "currentJourneyDistance") is not None

    def _read(self):
        raw = _raw_number(_basic_status(self.coordinator), "currentJourneyDistance")
        if raw is None or raw < 0:
            return None
        return round(raw * DATA_DECIMAL_CORRECTION, 1)

    @property
    def extra_state_attributes(self):
        journey = _raw_number(_basic_status(self.coordinator), "currentJourneyId")
        return {"journey_id": journey} if journey is not None and journey >= 0 else None


class SAICMGRequestedChargingCurrentSensor(_SAICMGSimpleSensor):
    """The current the battery is asking the charger for (#408).

    ``bmsChrgOtptCrntReq``, at the pack's voltage -- so it sits beside
    Charging Current, not beside the amps a wall charger shows. The scale is
    per model (see the vehicle profiles). When the car flags the value as not
    live (its "V" field, or 1023) and it is not charging, this reads 0.
    """

    _key = "requested_charging_current"
    _label = "Requested Charging Current"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:current-dc"
        self._attr_device_class = SensorDeviceClass.CURRENT
        self._attr_native_unit_of_measurement = "A"

    def _read(self):
        chrg = _chrg_mgmt(self.coordinator)
        factor = getattr(self.coordinator, "charge_current_request_factor", None)
        if chrg is None or not factor:
            return None
        raw = _raw_number(chrg, "bmsChrgOtptCrntReq")
        flag = getattr(chrg, "bmsChrgOtptCrntReqV", None)
        if raw is None or raw == 1023 or raw < 0 or (flag is not None and flag != 0):
            status = getattr(chrg, "bmsChrgSts", None)
            return None if status in _ACTIVE_CHARGING_STATUSES else 0
        return round(raw * factor, 2)


class SAICMGChargerInputSensor(_SAICMGSimpleSensor):
    """What the on-board charger is drawing from the wall, AC side (#408).

    ``onBdChrgrAltrCrntInptVol`` / ``onBdChrgrAltrCrntInptCrnt``: the mains
    voltage and current going in, as opposed to the pack-side Charging
    Voltage / Current / Power coming out. The difference between the two
    powers is what the charger loses. AC charging only; the scales are per
    model (see the vehicle profiles).

    ``kind`` is "voltage", "current" or "power".
    """

    def __init__(self, coordinator, entry, kind):
        self._kind = kind
        self._key = f"charger_input_{kind}"
        self._label = f"Charger Input {kind.capitalize()}"
        super().__init__(coordinator, entry)
        if kind == "voltage":
            self._attr_icon = "mdi:sine-wave"
            self._attr_device_class = SensorDeviceClass.VOLTAGE
            self._attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
        elif kind == "current":
            self._attr_icon = "mdi:current-ac"
            self._attr_device_class = SensorDeviceClass.CURRENT
            self._attr_native_unit_of_measurement = "A"
        else:
            self._attr_icon = "mdi:transmission-tower-import"
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_native_unit_of_measurement = UnitOfPower.KILO_WATT

    def _volts(self):
        factor = getattr(self.coordinator, "obc_input_voltage_factor", None)
        raw = _raw_number(_chrg_mgmt(self.coordinator), "onBdChrgrAltrCrntInptVol")
        if raw is None or raw < 0 or not factor:
            return None
        return raw * factor

    def _amps(self):
        factor = getattr(self.coordinator, "obc_input_current_factor", None)
        raw = _raw_number(_chrg_mgmt(self.coordinator), "onBdChrgrAltrCrntInptCrnt")
        if raw is None or raw < 0 or not factor:
            return None
        return raw * factor

    def _read(self):
        if self._kind == "voltage":
            volts = self._volts()
            return None if volts is None else round(volts, 1)
        if self._kind == "current":
            amps = self._amps()
            return None if amps is None else round(amps, 1)
        volts, amps = self._volts(), self._amps()
        if volts is None or amps is None:
            return None
        status = getattr(_chrg_mgmt(self.coordinator), "bmsChrgSts", None)
        return round(charger_input_power_kw(volts, amps, status), 2)


# Statuses in which the battery is actually taking (or giving) current.
_ACTIVE_CHARGING_STATUSES = {1, 3, 10, 12, 13}


def profile_charging_sensors(coordinator, entry):
    """The charging sensors this model's profile has factors for (#408)."""
    sensors = []
    if getattr(coordinator, "charge_current_request_factor", None):
        sensors.append(SAICMGRequestedChargingCurrentSensor(coordinator, entry))
    has_volts = bool(getattr(coordinator, "obc_input_voltage_factor", None))
    has_amps = bool(getattr(coordinator, "obc_input_current_factor", None))
    if has_volts:
        sensors.append(SAICMGChargerInputSensor(coordinator, entry, "voltage"))
    if has_amps:
        sensors.append(SAICMGChargerInputSensor(coordinator, entry, "current"))
    if has_volts and has_amps:
        sensors.append(SAICMGChargerInputSensor(coordinator, entry, "power"))
    return sensors


# V2L (vehicle-to-load), behind the Has V2L option. From iSmart app traffic on
# an MG S6 EV (MIS3E), 8 Nov 2026: V2L adapter in the charge port, discharge
# started on the car's screen, a 2.5-3 kW kettle plugged in.
#   bmsChrgSts                 11 adapter in, not discharging; 13 discharging;
#                              14 once the discharge was stopped
#   disChrgngRmnngTime         minutes of discharge left (V flag 0 = good,
#                              1023 = no value)
#   imcuDschrgngEstdElecRng    km of range left when the discharge stops at
#                              the car's discharge limit: 206 / 134 / 60 km
#                              with the limit at 60 / 40 / 20 % (SOC 78 %)
#   onBdChrgrAltrCrntInpt*     the on-board charger's AC side, which is the
#                              output during V2L: 220 V, 11.6 A, 2.55 kW for
#                              the kettle (same scales as Charger Input)
V2L_DISCHARGING_STATUS = 13
_V2L_NO_VALUE = 1023


def _v2l_discharging(coordinator):
    """True / False from the latest charging data, None when there was none."""
    chrg = _chrg_mgmt(coordinator)
    if chrg is None:
        return None
    return getattr(chrg, "bmsChrgSts", None) == V2L_DISCHARGING_STATUS


def _v2l_field(chrg, field):
    """A V2L reading the car flags as good, or None."""
    raw = _raw_number(chrg, field)
    flag = getattr(chrg, f"{field}V", None) if chrg is not None else None
    if raw is None or raw < 0 or raw == _V2L_NO_VALUE:
        return None
    if flag is not None and flag != 0:
        return None
    return raw


class SAICMGV2LRemainingTimeSensor(_SAICMGSimpleSensor):
    """How long the car says V2L can keep going at the present load.

    0 when it isn't discharging. A small load can give a very long time: the
    MGS6 showed 1020 minutes (17 hours), which looks like the car's ceiling.
    """

    _key = "v2l_discharge_remaining_time"
    _label = "V2L Discharge Remaining Time"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:timer-sand"
        self._attr_device_class = SensorDeviceClass.DURATION
        self._attr_native_unit_of_measurement = "min"

    def _read(self):
        discharging = _v2l_discharging(self.coordinator)
        if discharging is None:
            return None
        if not discharging:
            return 0
        return _v2l_field(_chrg_mgmt(self.coordinator), "disChrgngRmnngTime")


class SAICMGTyrePressureSensor(SAICMGVehicleSensor, RestoreEntity):
    """A tyre pressure: the last real reading, kept and restored (#504).

    Read through tyres.TyreReadings, so a model's filler value (the Marvel R
    sends 55 = 2.20 bar on all four tyres while it's off), -128 and polls
    without a status keep the last real value, which is restored after a
    Home Assistant restart. Same entity and unique_id as before.

    Attributes:
    - ``reading``: ``car_on`` if read while the car was on, ``last_drive``
      if read while it was off (the car then reports the pressure from its
      last drive, as the tyre sensors only transmit while the wheels turn);
    - ``held``: true when this poll brought no reading for the tyre and the
      value is the last one kept (including after a restart);
    - ``reading_time``: when the value was read;
    - ``pressure_bar``: the value in bar, whatever unit it's shown in, so it
      restores correctly.
    """

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return
        try:
            bar = float(last.attributes.get("pressure_bar"))
        except (TypeError, ValueError):
            return
        reading_time = last.attributes.get("reading_time")
        try:
            reading_time = datetime.fromisoformat(reading_time) if reading_time else None
        except (TypeError, ValueError):
            reading_time = None
        tyre_readings(self.coordinator).restore(
            FIELD_TO_TYRE[self._field],
            bar,
            last.attributes.get("reading"),
            reading_time,
        )

    def _tyre(self):
        return tyre_readings(self.coordinator).get(FIELD_TO_TYRE[self._field])

    @property
    def available(self):
        return self._tyre() is not None

    @property
    def native_value(self):
        tyre = self._tyre()
        return None if tyre is None else tyre["bar"]

    @property
    def extra_state_attributes(self):
        tyre = self._tyre()
        if tyre is None:
            return None
        when = tyre.get("reading_time")
        return {
            "reading": tyre.get("reading"),
            "held": tyre.get("held"),
            "reading_time": when.isoformat() if hasattr(when, "isoformat") else when,
            "pressure_bar": tyre["bar"],
        }


class SAICMGV2LRangeAtLimitSensor(_SAICMGSimpleSensor, RestoreEntity):
    """Range left once V2L has run the battery down to the discharge limit.

    Only trusted while discharging. On an MGS6 (8 Nov 2026) it followed the
    limit set on the car while discharging (206 / 134 / 60 km at 60 / 40 /
    20 %), but once the discharge stopped the car sent 63 and 178 km in turn,
    and 178 matches no limit that was set. So outside a discharge this keeps
    the last reading from one, across restarts too. Before any discharge has
    been seen there's nothing to keep, so it shows the car's reading, marked
    as not confirmed.
    """

    _key = "v2l_range_at_discharge_limit"
    _label = "V2L Range At Discharge Limit"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:map-marker-distance"
        self._attr_device_class = SensorDeviceClass.DISTANCE
        self._attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
        self._confirmed_km = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return
        try:
            restored = float(last.attributes.get("discharge_range_km"))
        except (TypeError, ValueError):
            return
        self._confirmed_km = restored

    def _read(self):
        chrg = _chrg_mgmt(self.coordinator)
        if chrg is None:
            return None
        reading = _v2l_field(chrg, "imcuDschrgngEstdElecRng")
        if getattr(chrg, "bmsChrgSts", None) == V2L_DISCHARGING_STATUS and reading is not None:
            self._confirmed_km = reading
            return reading
        if self._confirmed_km is not None:
            return self._confirmed_km
        return reading

    @property
    def extra_state_attributes(self):
        # discharge_range_km is in km whatever unit the sensor is shown in,
        # so it restores correctly after a restart.
        return {
            "confirmed_by_discharge": self._confirmed_km is not None,
            "discharge_range_km": self._confirmed_km,
        }


def _charging_but_full(coordinator) -> bool:
    """The car says charging, but the battery is already at its target."""
    check = getattr(coordinator, "charging_but_full", None)
    try:
        return bool(check()) if callable(check) else False
    except Exception:  # noqa: BLE001 - a sensor must never fail on this
        return False


def _to_minute(moment):
    """To the nearest minute, like the iSmart app's Completion Time."""
    rounded = moment.replace(second=0, microsecond=0)
    if moment.second >= 30:
        rounded += timedelta(minutes=1)
    return rounded


class SAICMGChargingCompletionTimeSensor(_SAICMGSimpleSensor, RestoreEntity):
    """When the charge in progress should finish, as a clock time.

    The iSmart app's Completion Time is the time now plus the car's time
    remaining: an MGS6 at 21:55 with chrgngRmnngTime 441 showed 05:16
    (14 Nov 2026). The API has no field for it. Here it's counted from when
    the charging data was received, not from now, so it doesn't creep forward
    between polls. Same time remaining as Remaining Charging Time: the car's,
    or the integration's estimate while the car sends 1023 ("no time yet").
    When not charging it shows when the charge actually ended, from the car's
    rvsChargeStatus.endTime (``source: car_end_time``), or keeps the last
    value if there's no end time for this charge. Restored after a restart.

    1.6.0-beta02, from the first night on an MGS6 (14-15 Nov 2026):
    - It changed twice a poll, 5 minutes apart. The coordinator updates its
      entities once before its new data is in place, and the reading time had
      already moved on, so the old time remaining was added to the new time.
      Now it's only worked out again when new charging data arrives.
    - It moved by a few seconds every poll. It's now to the minute, like the
      app.
    - The charge was stopped at 01:00 with Completion Time still saying
      05:28. It now shows when the charge ended.
    """

    _key = "charging_completion_time"
    _label = "Charging Completion Time"
    _CHARGING_NOW_STATUSES = frozenset({1, 3, 10, 12})

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:clock-end"
        self._attr_device_class = SensorDeviceClass.TIMESTAMP
        self._attr_state_class = None
        self._source = None
        self._charging = False
        # The charging data the value was last worked out from (see above).
        self._computed_from = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        try:
            restored = datetime.fromisoformat(last.state)
        except (TypeError, ValueError):
            return
        if restored.tzinfo is None:
            return
        self._last_valid_value = restored
        self._source = last.attributes.get("source")

    def _reading_time(self):
        freshness = getattr(self.coordinator, "charging_freshness", None)
        taken = getattr(freshness, "last_success", None)
        if isinstance(taken, datetime) and taken.tzinfo is not None:
            return taken
        return datetime.now(timezone.utc)

    def _read(self):
        chrg = _chrg_mgmt(self.coordinator)
        if chrg is None:
            return None
        if chrg is self._computed_from:
            # The same charging data as last time: nothing new to work out.
            return None
        self._computed_from = chrg
        if getattr(chrg, "bmsChrgSts", None) not in self._CHARGING_NOW_STATUSES:
            self._charging = False
            return self._charge_end_time()
        self._charging = True
        minutes = car_remaining_minutes(
            getattr(chrg, "chrgngRmnngTime", None),
            getattr(chrg, "chrgngRmnngTimeV", None),
        )
        if minutes is not None:
            self._source = "car"
            remaining = timedelta(minutes=minutes)
        elif _charging_but_full(self.coordinator):
            # "Charging" but already at the target (#488): it finished when
            # the car says the charge ended, or now if it hasn't said.
            ended = self._charge_end_time()
            self._source = "full"
            return ended if ended is not None else _to_minute(self._reading_time())
        else:
            estimate_fn = getattr(self.coordinator, "estimated_remaining_charge", None)
            remaining = estimate_fn() if estimate_fn is not None else None
            if remaining is None:
                self._source = "unknown"
                return None
            self._source = "estimated"
        return _to_minute(self._reading_time() + remaining)

    @property
    def native_value(self):
        if _charging_per_status(self.coordinator):
            # Charging per the car's status, but no time remaining without
            # the charging data (#520).
            self._charging = True
            self._source = "unknown"
            return None
        return super().native_value

    def _charge_end_time(self):
        """When the charge ended, from the car, or None to keep the last value."""
        charging_data = (self.coordinator.data or {}).get("charging")
        rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
        start = getattr(rcs, "startTime", None)
        end = getattr(rcs, "endTime", None)
        if not isinstance(end, int) or isinstance(end, bool) or end <= 0:
            return None
        if isinstance(start, int) and end < start:
            # The last end time is from before the latest charge started.
            return None
        self._source = "car_end_time"
        return _to_minute(datetime.fromtimestamp(end, timezone.utc))

    @property
    def extra_state_attributes(self):
        return {"charging": self._charging, "source": self._source}


class SAICMGV2LOutputSensor(SAICMGChargerInputSensor):
    """What V2L is supplying: the charger's AC side, while discharging only.

    Outside a discharge the same fields are the charger's input, so this
    reads 0 (the Charger Input sensors keep showing those).
    """

    def __init__(self, coordinator, entry, kind):
        super().__init__(coordinator, entry, kind)
        self._key = f"v2l_output_{kind}"
        self._name = self._label = f"V2L Output {kind.capitalize()}"
        use_translated_name(self, self._name)
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_{self._key}"
        if kind == "power":
            self._attr_icon = "mdi:transmission-tower-export"

    def _read(self):
        discharging = _v2l_discharging(self.coordinator)
        if discharging is None:
            return None
        if not discharging:
            return 0
        return super()._read()


def v2l_sensors(coordinator, entry):
    """The V2L sensors, when the Has V2L option is on.

    The output sensors use the Charger Input scales, so only models whose
    profile has them get those.
    """
    if not v2l_enabled(coordinator):
        return []
    sensors = [
        SAICMGV2LRemainingTimeSensor(coordinator, entry),
        SAICMGV2LRangeAtLimitSensor(coordinator, entry),
    ]
    has_volts = bool(getattr(coordinator, "obc_input_voltage_factor", None))
    has_amps = bool(getattr(coordinator, "obc_input_current_factor", None))
    if has_volts:
        sensors.append(SAICMGV2LOutputSensor(coordinator, entry, "voltage"))
    if has_amps:
        sensors.append(SAICMGV2LOutputSensor(coordinator, entry, "current"))
    if has_volts and has_amps:
        sensors.append(SAICMGV2LOutputSensor(coordinator, entry, "power"))
    return sensors


class SAICMGEfficiencySinceResetSensor(CoordinatorEntity, SensorEntity):
    """Electric efficiency since the SOC-detected reset point (#301).

    An SOC/odometer-only alternative to Efficiency Since Last Charge —
    entirely independent of the API's ``mileageSinceLastCharge`` /
    ``powerUsageSinceLastCharge`` fields. Added because, per field reports:
    those fields reset spuriously without an actual charge on some cars (e.g.
    MG4), and are permanently unpopulated (``Unknown``) on others (e.g. some
    MGS5s) — this sensor works either way, and lets the two be compared
    directly where both are present.

    The "reset point" is whenever SOC was last seen to rise while parked (a
    charge); see TripStatsManager.note_soc_reset_baseline. As with the
    counter-based sensor's baseline, this isn't necessarily "since a full
    charge to 100%" (a partial charge also resets it), so it's a genuinely
    "since reset" figure rather than a charge-accurate one — but it uses SOC
    (reported to 0.1%) and the odometer (never resets), both of which are
    more precise/reliable inputs than the fields it's complementing.
    """

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._name = "Efficiency Since Charge (SOC)"
        use_translated_name(self, self._name)
        self._attr_icon = "mdi:gauge"
        self._attr_device_class = ENERGY_DISTANCE_DEVICE_CLASS
        self._attr_native_unit_of_measurement = "km/kWh"
        self._attr_state_class = "measurement"
        vin_info = coordinator.vin_info
        self._unique_id = f"{entry.entry_id}_{vin_info.vin}_efficiency_since_reset_soc"
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    def _compute(self):
        trip_stats = self.coordinator.trip_stats
        baseline = trip_stats.soc_reset_baseline if trip_stats else None
        if not baseline:
            return None
        # NB: the extractors take basicVehicleStatus, not the top-level status
        # object — passing the latter made the odometer lookup miss (mileage
        # lives on basicVehicleStatus), which returned None and left this
        # sensor permanently Unknown on every car.
        status = self.coordinator.data.get("status")
        basic_status = getattr(status, "basicVehicleStatus", None)
        charging = self.coordinator.data.get("charging")
        current_soc = self.coordinator._extract_soc_pct(basic_status, charging)
        current_odometer = self.coordinator._extract_odometer_km(basic_status, charging)
        return compute_soc_since_reset_efficiency(
            baseline.get("soc_pct"),
            current_soc,
            baseline.get("odometer_km"),
            current_odometer,
            self.coordinator.effective_battery_capacity_kwh,
        )

    @property
    def available(self):
        # Show "unknown" (not "unavailable") when there's no baseline yet (no
        # charge observed since the sensor started tracking) or 0 km have been
        # driven since. The sensor is working; it just has nothing to show yet.
        return True

    @property
    def native_value(self):
        result = self._compute()
        return None if result is None else result["efficiency_km_per_kWh"]

    @property
    def extra_state_attributes(self):
        result = self._compute()
        if result is not None and is_india_backend(getattr(self.coordinator, "client", None)):
            basic = getattr(self.coordinator.data.get("status"), "basicVehicleStatus", None)
            charging = self.coordinator.data.get("charging")
            baseline = self.coordinator.trip_stats.soc_reset_baseline
            result["india_provenance"] = compact_india_provenance({
                "baseline": baseline.get("india_provenance") if baseline else None,
                "soc_pct": india_measurement(basic, charging, "soc", provenance=True)[1],
                "odometer_km": india_measurement(basic, charging, "odometer", provenance=True)[1],
                "capacity_kwh": self.coordinator._india_capacity_provenance(charging),
                "calculation": "(current odometer - baseline odometer) / ((baseline SOC - current SOC) / 100 * capacity)",
            }, kind="sensor")
        return result


class _SAICMGPushSensor(CoordinatorEntity, SensorEntity):
    """Plumbing for the two push sensors: naming and the device."""

    _key = ""
    _label = ""

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._unique_id = f"{entry.entry_id}_{coordinator.vin_info.vin}_{self._key}"
        use_translated_name(self, self._label)
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def unique_id(self):
        return self._unique_id


    @property
    def device_info(self):
        return self._device_info

    @property
    def available(self):
        return True


class SAICMGPushStatusSensor(_SAICMGPushSensor):
    """How this car's updates are arriving: push or polling.

    ``push``        SAIC's real-time push is connected; the message queue is
                    only checked now and then as a safety net.
    ``polling``     push isn't working right now (or at all), so the queue is
                    checked every minute. The ``reason`` attribute says why.
    ``connecting``  push is starting up or reconnecting.
    ``off``         switched off in this car's options.
    """

    _key = "push_status"
    _label = "Push Status"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:cellphone-message"
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = [status.value for status in PushStatus]
        # States and the "reason" attribute are translated (translations/*.json)
        self._attr_translation_key = "push_status"

    def _listener(self):
        return getattr(self.coordinator, "push_listener", None)

    @property
    def native_value(self):
        if not self.coordinator.push_enabled:
            return PushStatus.OFF.value
        listener = self._listener()
        if listener is None:
            return PushStatus.POLLING.value
        return listener.status.value

    @property
    def extra_state_attributes(self):
        if not self.coordinator.push_enabled:
            return {"reason": PushReason.DISABLED.value}
        listener = self._listener()
        if listener is None:
            return {"reason": PushReason.REGISTRATION_FAILED.value}
        return listener.diagnostics()


class SAICMGLastPushSensor(_SAICMGPushSensor, RestoreEntity):
    """When the last push arrived for this car.

    Kept across restarts. Before the first push it is unknown, and the
    attributes say what to expect: pushes only come when something happens
    (the car is started, a charge finishes), not on a timer.
    """

    _key = "last_push_received"
    _label = "Last Push Received"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:message-badge"
        self._attr_device_class = SensorDeviceClass.TIMESTAMP
        self._restored_at = None
        self._restored_type = None
        self._restored_title = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        try:
            self._restored_at = datetime.fromisoformat(last.state)
        except (TypeError, ValueError):
            return
        self._restored_type = last.attributes.get("message_type")
        self._restored_title = last.attributes.get("title")

    @property
    def native_value(self):
        last = self.coordinator.last_push
        if last is not None:
            return last["at"]
        return self._restored_at

    @property
    def extra_state_attributes(self):
        last = self.coordinator.last_push
        if last is not None:
            return {"message_type": last["message_type"], "title": last["title"]}
        if self._restored_at is not None:
            return {"message_type": self._restored_type, "title": self._restored_title}
        if not self.coordinator.push_enabled:
            return {"note": "Push notifications are off for this car."}
        return {
            "note": (
                "No push received yet. Pushes arrive when something happens: "
                "the car is started or a charge stops."
            ),
        }


class _SAICMGLastPushOfKindSensor(_SAICMGPushSensor, RestoreEntity):
    """When the last push of one kind arrived (a start, or a charge ending).

    Last Push Received shows whichever push came last, so a start hours later
    hides when a charge ended; one of these per kind keeps each. Old pushes
    that SAIC replays after downtime do not count, since nothing just happened.
    Kept across restarts.
    """

    _message_type = ""

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_device_class = SensorDeviceClass.TIMESTAMP
        self._restored_at = None
        self._restored_percent = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        try:
            self._restored_at = datetime.fromisoformat(last.state)
        except (TypeError, ValueError):
            return
        self._restored_percent = last.attributes.get("battery_percent")

    def _latest(self):
        return self.coordinator.last_push_by_type.get(self._message_type)

    @property
    def native_value(self):
        latest = self._latest()
        return latest["at"] if latest else self._restored_at


class SAICMGLastStartPushSensor(_SAICMGLastPushOfKindSensor):
    """When SAIC last pushed "the car has started"."""

    _key = "last_start_push"
    _label = "Last Start Push"
    _message_type = "323"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:car-key"


class SAICMGLastChargingFinishedPushSensor(_SAICMGLastPushOfKindSensor):
    """When SAIC last pushed "charging has finished".

    SAIC sends it whenever charging stops, including at the end of a scheduled
    slot, not only when the battery is full. The message says how full the
    battery was; that is the ``battery_percent`` attribute when it is there.
    """

    # Key kept as "finished" so existing entities keep their unique_id and
    # entity_id. Shown as "Stopped" from 2.0.0-beta02: SAIC sends this
    # whenever charging stops (a tariff slot ending, say), not only when the
    # battery is full.
    _key = "last_charging_finished_push"
    _label = "Last Charging Stopped Push"
    _message_type = "328"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry)
        self._attr_icon = "mdi:battery-check"

    @property
    def extra_state_attributes(self):
        latest = self._latest()
        percent = latest["battery_percent"] if latest else self._restored_percent
        return {"battery_percent": percent} if percent is not None else None
