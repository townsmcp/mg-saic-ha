"""State values and select options as translation keys (2.0.0).

Home Assistant only translates a state or a select option when it is a key
(lower case, like ``charging_ac``); the words people see come from
``entity.<platform>.<translation_key>.state.<key>`` in translations/<lang>.json.
Until 2.0.0 these entities reported English words ("Charging (AC)", "Low"),
so they couldn't be translated. The English labels in en.json are those same
words, so the dashboard still reads the same in English; automations and
templates compare against the keys below now.

``LEGACY_VALUES`` maps each old word to its key, for the things that still meet
an old value: a heated seat level saved before the upgrade, and the
set_charging_current_limit action called with the old wording.
"""

UNKNOWN = "unknown"

# Power Mode sensor (basicVehicleStatus.powerMode)
POWER_MODE_BY_CODE = {0: "off", 1: "accessory", 2: "on", 3: "start"}
POWER_MODE_OPTIONS = [*POWER_MODE_BY_CODE.values(), UNKNOWN]

# Charging Status sensor (chrgMgmtData.bmsChrgSts). Codes 3 and 12 both read
# "Charging".
CHARGING = "charging"
NOT_CHARGING = "not_charging"
CHARGING_STATUS_BY_CODE = {
    0: "unplugged",
    1: "charging_ac",
    2: "charging_finished",
    3: CHARGING,
    4: "fault_charging",
    5: "connecting",
    6: "unrecognized_connection",
    7: "plugged_in",
    8: "charging_stopped",
    9: "scheduled_charging",
    10: "charging_dc",
    # 11 was "Super Offboard Charging". An MGS6 reports it with a V2L adapter
    # in the port, not discharging (8 Nov 2026), and 14 once a discharge is
    # stopped.
    11: "v2l_adapter_connected",
    12: CHARGING,
    13: "v2x_discharging",
    14: "v2x_discharge_stopped",
}
CHARGING_STATUS_OPTIONS = list(
    dict.fromkeys([*CHARGING_STATUS_BY_CODE.values(), NOT_CHARGING, UNKNOWN])
)

# On/off sensors: Battery Heating Status, Steering Wheel Heat, rear seats.
ON = "on"
OFF = "off"
ON_OFF_OPTIONS = [ON, OFF, UNKNOWN]

# Heated seat levels: the front seat sensors and selects.
SEAT_LEVEL_BY_CODE = {0: "off", 1: "low", 2: "medium", 3: "high"}
SEAT_LEVEL_OPTIONS = list(SEAT_LEVEL_BY_CODE.values())
SEAT_LEVEL_CODE_BY_KEY = {key: code for code, key in SEAT_LEVEL_BY_CODE.items()}
SEAT_LEVEL_SENSOR_OPTIONS = [*SEAT_LEVEL_OPTIONS, UNKNOWN]

# Charging current limit: the sensor, the select and the action. Codes are
# ChargeCurrentLimitOption's values.
CURRENT_LIMIT_BY_CODE = {0: "0a", 1: "6a", 2: "8a", 3: "16a", 4: "max"}
CURRENT_LIMIT_OPTIONS = list(CURRENT_LIMIT_BY_CODE.values())
CURRENT_LIMIT_SENSOR_OPTIONS = [*CURRENT_LIMIT_OPTIONS, UNKNOWN]

# Climate Mode select: Home Assistant's own hvac_mode values, so the select
# reads exactly like the climate entity's mode dropdown.
CLIMATE_MODE_OFF = "off"
CLIMATE_MODE_COOL = "cool"
CLIMATE_MODE_FAN_ONLY = "fan_only"
CLIMATE_MODE_HEAT = "heat"
CLIMATE_MODE_HEAT_COOL = "heat_cool"

# Scheduled Charging Mode select: the same words as the set_scheduled_charging
# action's mode, to the client's ScheduledChargingMode member name. Raw codes:
# 1 = until scheduled end time, 2 = disabled, 3 = until target SOC
# (bmsReserCtrlDspCmd readback uses the same codes; 0/None means no schedule
# reported).
SCHEDULED_CHARGING_MODES = {
    "disabled": "DISABLED",
    "until_target_soc": "UNTIL_CONFIGURED_SOC",
    "until_scheduled_time": "UNTIL_CONFIGURED_TIME",
}

# What each entity reported before 2.0.0, to its key now.
LEGACY_VALUES = {
    # Power Mode
    "Off": "off",
    "Accessory": "accessory",
    "On": "on",
    "Start": "start",
    # Charging Status
    "Unplugged": "unplugged",
    "Charging (AC)": "charging_ac",
    "Charging Finished": "charging_finished",
    "Charging": CHARGING,
    "Fault Charging": "fault_charging",
    "Connecting": "connecting",
    "Unrecognized Connection": "unrecognized_connection",
    "Plugged In": "plugged_in",
    "Charging Stopped": "charging_stopped",
    "Scheduled Charging": "scheduled_charging",
    "Charging (DC)": "charging_dc",
    "V2L Adapter Connected": "v2l_adapter_connected",
    "V2X Discharging": "v2x_discharging",
    "V2X Discharge Stopped": "v2x_discharge_stopped",
    "Not Charging": NOT_CHARGING,
    # Heated seat levels
    "Low": "low",
    "Medium": "medium",
    "High": "high",
    # Charging current limit
    "0A (Ignore)": "0a",
    "6A": "6a",
    "8A": "8a",
    "16A": "16a",
    "Max": "max",
    # Climate Mode select
    "Cool": "cool",
    "Fan only": "fan_only",
    "Heat": "heat",
    "Heat/cool": "heat_cool",
    # Scheduled Charging Mode select
    "Disabled": "disabled",
    "Until Target SOC": "until_target_soc",
    "Until Scheduled Time": "until_scheduled_time",
}


def to_key(value):
    """The key for ``value``: itself if it's a key already, else its old word's."""
    if isinstance(value, str):
        return LEGACY_VALUES.get(value, value)
    return value
