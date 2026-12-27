"""Pure logic helpers used by the integration.

These helpers deliberately avoid Home Assistant imports so they can be tested
with the standard library only.
"""

from datetime import time as dtime, timedelta
from math import isfinite, sqrt


def charging_data_for_controls(coordinator):
    """The charging data the charging controls show and act on.

    The latest reply when there is one, otherwise the last one the car gave.
    A car can stop answering the charging request for hours while everything
    else works (#419, @SteveMSJ's MG4: return code 4 for 21 hours). The
    settings these controls show (target, current limit, schedule) don't
    change by themselves, and the car still accepts the commands, so the
    controls stay usable on the last known values instead of going
    unavailable.

    After a restart whose saved charging reply was older than the saved status
    (#546), that reply is only used here, for its settings, until the car
    answers.
    """
    data = getattr(coordinator, "data", None) or {}
    current = data.get("charging")
    if current is not None:
        return current
    held = getattr(coordinator, "last_charging_data", None)
    if held is not None:
        return held
    return getattr(coordinator, "saved_charging_settings", None)


# ── Scheduled Charging Start / End (#452) ──────────────────────────────────
#
# A time changed in Home Assistant isn't sent on its own: it is held and sent
# with the Scheduled Charging Mode, so changing both times costs one command.
# It used to be held for good, even after it had been sent, so the entities
# never showed the car's own times again: a schedule changed in the iSmart app
# didn't show in Home Assistant until it restarted (@RBDK95's MG4, 24 Oct
# 2026). Nor could you tell a held time from the car's.
#
# Now a held time is let go when either
# - it has been sent and the car has given fresh charging data since, or
# - before it is sent, the car's own time changes (e.g. in the iSmart app):
#   the newest change wins, so a later mode change can't quietly overwrite it.
# The time entities say which they are showing (``source``) and what the car
# has (``car_time``).

SCHEDULED_CHARGING_FIELDS = {
    "start": ("bmsReserStHourDspCmd", "bmsReserStMintueDspCmd"),
    "end": ("bmsReserSpHourDspCmd", "bmsReserSpMintueDspCmd"),
}
SCHEDULED_CHARGING_SOURCE_CAR = "car"
SCHEDULED_CHARGING_SOURCE_NOT_SENT = "not_sent"
SCHEDULED_CHARGING_SOURCE_SENT = "sent"
SCHEDULED_CHARGING_SOURCE_DEFAULT = "default"


def decode_scheduled_charging_field(chrg_mgmt_data, hour_attr, minute_attr):
    """Decode an hour/minute pair from chrgMgmtData into a time, or None.

    Guards against missing values and out-of-range sentinels (e.g. -128).
    """
    if chrg_mgmt_data is None:
        return None
    hour = getattr(chrg_mgmt_data, hour_attr, None)
    minute = getattr(chrg_mgmt_data, minute_attr, None)
    if hour is None or minute is None:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return dtime(hour=hour, minute=minute)


def scheduled_charging_car_time(coordinator, key):
    """The car's own Scheduled Charging start or end time, or None."""
    charging = charging_data_for_controls(coordinator)
    return decode_scheduled_charging_field(
        getattr(charging, "chrgMgmtData", None), *SCHEDULED_CHARGING_FIELDS[key]
    )


def hold_scheduled_charging_time(coordinator, key, value):
    """Hold a time set in Home Assistant until it is sent to the car."""
    setattr(coordinator, f"scheduled_charging_pending_{key}", value)
    seen = getattr(coordinator, "scheduled_charging_car_at_hold", None)
    if not isinstance(seen, dict):
        seen = coordinator.scheduled_charging_car_at_hold = {}
    seen[key] = scheduled_charging_car_time(coordinator, key)
    coordinator.scheduled_charging_sent_at = None


def note_scheduled_charging_sent(coordinator, now, start, end):
    """Record that this Scheduled Charging window was just sent to the car.

    The times are remembered so that the car reporting them later isn't
    taken for a change made elsewhere (e.g. while a newer time is held).
    """
    coordinator.scheduled_charging_sent_at = now
    coordinator.scheduled_charging_last_sent = {"start": start, "end": end}


def _let_go(coordinator, key):
    setattr(coordinator, f"scheduled_charging_pending_{key}", None)
    seen = getattr(coordinator, "scheduled_charging_car_at_hold", None)
    if isinstance(seen, dict):
        seen.pop(key, None)


def scheduled_charging_pending(coordinator, key):
    """The time held in Home Assistant for ``key``, or None to use the car's.

    :param key: ``"start"`` or ``"end"``.
    """
    sent = getattr(coordinator, "scheduled_charging_sent_at", None)
    if sent is not None:
        tracker = getattr(coordinator, "charging_freshness", None)
        refreshed = getattr(tracker, "last_success", None)
        if refreshed is not None and refreshed > sent:
            for name in SCHEDULED_CHARGING_FIELDS:
                _let_go(coordinator, name)
            coordinator.scheduled_charging_sent_at = None
    elif getattr(coordinator, f"scheduled_charging_pending_{key}", None) is not None:
        seen = getattr(coordinator, "scheduled_charging_car_at_hold", None)
        if isinstance(seen, dict) and key in seen:
            now = scheduled_charging_car_time(coordinator, key)
            sent_times = getattr(coordinator, "scheduled_charging_last_sent", None) or {}
            if now is not None and now != seen[key]:
                if now == sent_times.get(key):
                    seen[key] = now  # our own earlier send arriving
                else:
                    _let_go(coordinator, key)  # changed on the car: newest wins
    return getattr(coordinator, f"scheduled_charging_pending_{key}", None)


def scheduled_charging_source(coordinator, key):
    """Where the time shown for ``key`` comes from (see the constants above)."""
    if scheduled_charging_pending(coordinator, key) is not None:
        if getattr(coordinator, "scheduled_charging_sent_at", None) is not None:
            return SCHEDULED_CHARGING_SOURCE_SENT
        return SCHEDULED_CHARGING_SOURCE_NOT_SENT
    if scheduled_charging_car_time(coordinator, key) is not None:
        return SCHEDULED_CHARGING_SOURCE_CAR
    return SCHEDULED_CHARGING_SOURCE_DEFAULT


def status_for_controls(coordinator):
    """The vehicle status the car's controls show and act on.

    The latest reply when there is one, otherwise the last one the car gave,
    so the controls stay usable when a poll gets no status. James's MGS6,
    15 Oct 2026: one failed poll at 08:10-08:14, eight minutes after parking,
    took the lock, climate, air conditioning, heated seats and steering wheel
    unavailable while Reachability still said "awake"; a refresh 80 seconds
    later worked first time.

    That includes a car flagged unreachable (two failed polls in a row,
    #238), which used to make the controls unavailable. @iphikles3000's MG4,
    4 Nov 2026 (#463): status requests failed at 08:34 and 10:08, Air
    Conditioning went unavailable, and the iSmart app started the climate
    straight away at 10:10. A status request failing doesn't mean a command
    won't get through, so the command is left to succeed or fail on its own.
    Reachability and Data Freshness say the figures may not be current.
    None only when the car has never given a status.
    """
    data = getattr(coordinator, "data", None) or {}
    current = data.get("status")
    if current is not None:
        return current
    return getattr(coordinator, "last_status_data", None)


def status_charging_flag(status):
    """The live status's "charging now" flag (extendedData2: 1/0), or None."""
    basic = getattr(status, "basicVehicleStatus", None) if status is not None else None
    flag = getattr(basic, "extendedData2", None) if basic is not None else None
    if isinstance(flag, bool) or not isinstance(flag, int) or flag not in (0, 1):
        return None
    return flag


def status_says_not_charging(status, *, flag_trusted):
    """True when the car's status says it isn't charging.

    For when the charging request fails but the status still answers
    (#269, @HarryFlatter's HS PHEV, 14 Oct 2026: return code 4 on every
    charging request from the end of a charge at 04:07 on, while the status
    worked). Without this, Charging Power and Current kept showing the
    charge's last 6.24 kW and 15.75 A all morning.

    The status's extendedData2 is 1 while charging and 0 otherwise on the HS
    PHEV, MG4 and MGS6. It lags a little at the start of a charge (an MG4
    showed 0 on the first poll of a charge), so 0 is only believed once the
    flag has been seen at 1 during a charge on this car (``flag_trusted``),
    and only when the charging data is missing.
    """
    return bool(flag_trusted) and status_charging_flag(status) == 0


def status_says_charging(status, *, flag_trusted):
    """True when the car's status says it's charging (#520).

    The other half of status_says_not_charging, for when the charging request
    fails mid-charge. @paulfcarney-ship-it's HS PHEV, 27 Nov 2026: from 08:02
    every charging request got return code 4 until the charge finished at
    10:46, while the status answered every poll with the flag at 1 and the
    SOC climbing from 75% to 100%. Charging Status kept its 07:46 reading and
    the interval dropped to the idle one.

    Only believed once the flag has been seen at 1 while the charging data
    said charging on this car (``flag_trusted``), as for the 0.
    """
    return bool(flag_trusted) and status_charging_flag(status) == 1


def basic_status_says_not_charging(basic_status, *, flag_trusted):
    """status_says_not_charging, from the basicVehicleStatus part alone."""
    return bool(flag_trusted) and status_charging_flag(
        _StatusView(basic_status)
    ) == 0


class _StatusView:
    __slots__ = ("basicVehicleStatus",)

    def __init__(self, basic_status):
        self.basicVehicleStatus = basic_status


def normalize_sunroof_action(action):
    """Normalize a sunroof action to `(should_open, action_name)`."""
    if isinstance(action, bool):
        return action, "open" if action else "close"

    action_name = str(action).lower()
    if action_name not in {"open", "close"}:
        raise ValueError(
            f"Invalid sunroof action '{action}'. Expected 'open' or 'close'."
        )

    return action_name == "open", action_name


def build_vehicle_options(vehicles):
    """Return VIN option values mapped to privacy-safe display labels."""
    options = {}
    for vehicle in vehicles:
        vin = str(getattr(vehicle, "vin", vehicle))
        model_name = getattr(vehicle, "modelName", None) or getattr(
            vehicle, "series", None
        )
        label = f"{model_name} (…{vin[-5:]})" if model_name else vin
        options[vin] = label
    return options


def select_update_interval(
    *,
    is_powered_on,
    is_charging,
    is_dc_charging=False,
    idle_duration,
    activity_duration,
    default_update_interval,
    powered_update_interval,
    charging_update_interval,
    dc_charging_update_interval=None,
    is_v2x_discharging=False,
    v2x_discharging_update_interval=None,
    is_v2l_adapter=False,
    v2l_adapter_update_interval=None,
    grace_period_update_interval,
    after_shutdown_update_interval,
    holiday_mode=False,
    holiday_update_interval=None,
):
    """Return the interval that should be used for the current state.

    Priority order (highest to lowest):
    1. Powered on — always use powered interval
    2. DC charging — use dc_charging_update_interval (typically shorter than AC)
    3. V2X discharging (status 13) — v2x_discharging_update_interval. The car
       also counts as charging then, so this comes first.
    4. AC charging — use charging_update_interval
    5. Holiday mode
    6. V2L adapter in, not discharging (status 11) — v2l_adapter_update_interval
    7. Grace period — recent activity but not powered/charging
    8. After shutdown window
    9. Default idle interval
    """
    # Holiday mode: a runtime override to minimise wake-ups while the car is
    # left for long periods. It overrides the idle/grace/after-shutdown cadence,
    # but NOT active charging or a powered-on car — if someone has plugged the
    # car in or is driving it, that was deliberate and they still want updates.
    holiday_active = holiday_mode and holiday_update_interval is not None

    if is_powered_on:
        return powered_update_interval

    if is_dc_charging and dc_charging_update_interval is not None:
        return dc_charging_update_interval

    if is_v2x_discharging and v2x_discharging_update_interval is not None:
        return v2x_discharging_update_interval

    if is_charging:
        return charging_update_interval

    # Car is idle (not powered, not charging) — holiday mode takes over here.
    if holiday_active:
        return holiday_update_interval

    if is_v2l_adapter and v2l_adapter_update_interval is not None:
        return v2l_adapter_update_interval

    if (
        activity_duration <= grace_period_update_interval
        or idle_duration <= grace_period_update_interval
    ):
        return grace_period_update_interval

    if idle_duration <= after_shutdown_update_interval:
        return after_shutdown_update_interval

    if not isinstance(default_update_interval, timedelta):
        raise TypeError("default_update_interval must be a timedelta")

    return default_update_interval


# Energy fields that some models (e.g. MG HS PHEV / AS33P) report inflated by
# ~3× — the same quirk that makes totalBatteryCapacity read 72.5 kWh on a
# 24.7 kWh pack. The profile's charging_capacity_correction is applied to each
# of these wherever they are read (#262, #310).
ENERGY_CORRECTION_FIELDS = frozenset(
    {"lastChargeEndingPower", "powerUsageSinceLastCharge"}
)


def apply_energy_correction(field, value, correction):
    """Scale an inflated energy field by the per-model correction factor.

    Returns ``value`` unchanged for fields that aren't inflated, for models
    with no correction configured, or for a missing value. Distance fields are
    never corrected — only the energy fields above.

    Lives here rather than on the sensor because it has to be applied from
    several call sites (both numeric branches of the charging sensor, and the
    coordinator's charge-session maths). Keeping one implementation is what
    stops a repeat of #310, where the correction was added in a branch the
    field never reached and so silently did nothing.
    """
    if value is None or correction is None:
        return value
    if field not in ENERGY_CORRECTION_FIELDS:
        return value
    return value * correction


def corrected_aux_voltage(volts, correction):
    """The 12 V battery voltage, corrected where a model reports it wrong.

    ``correction`` is a vehicle profile's ``aux_battery_voltage_correction``:
    (slope, offset), applied to the figure the car reports in volts. None,
    or anything that is not two numbers, leaves the figure as it is -- which
    is every model but the ones measured against a monitor on the battery
    (see const.py).
    """
    if not isinstance(volts, (int, float)) or isinstance(volts, bool):
        return volts
    try:
        slope, offset = correction
        return round(volts * float(slope) + float(offset), 2)
    except (TypeError, ValueError):
        return volts


def india_measurements(basic_status, charging_data):
    """Whether these observations use India's source and subtype contract."""
    return (getattr(basic_status, "india", False) is True
            or getattr(charging_data, "india", False) is True)


def india_field_provenance(source, field, source_name="charge"):
    """Origin of an India field, including any counter-guard substitution."""
    return getattr(source, "india_provenance", {}).get(field, {
        "source": source_name,
        "field": field,
        "measurement_time": getattr(source, "measurement_time", None),
    })


def india_not_older(origin, retained):
    """Untimed or older observations cannot replace a timed retained value."""
    previous = (retained or {}).get("measurement_time")
    stamp = origin.get("measurement_time")
    return previous is None or (stamp is not None and stamp >= previous)


def india_measurement(basic_status, charging_data, field, *, provenance=False):
    """Newest usable India field and its own measurement time, or (None, None).

    Validate the field before comparing source times. A source with no usable
    time can supply an otherwise missing value, but cannot establish freshness.
    Range and odometer keep the existing positive-only policy.
    """
    chrg = getattr(charging_data, "chrgMgmtData", None)
    rcs = getattr(charging_data, "rvsChargeStatus", None)
    if field == "soc":
        candidates = [(chrg, "bmsPackSOCDsp", 0.1, 0, 1000)]
        if getattr(basic_status, "battery_soc_available", False) is True:
            candidates.append((basic_status, "extendedData1", 1.0, 0, 100))
    elif field == "range":
        candidates = [(rcs, "fuelRangeElec", 0.1, 0, None),
                      (basic_status, "fuelRangeElec", 0.1, 0, None)]
    elif field == "odometer":
        candidates = [(basic_status, "mileage", 0.1, 0, None),
                      (rcs, "mileage", 0.1, 0, None)]
    else:
        raise ValueError("Unknown India measurement field")
    usable = []
    for source, attr, factor, minimum, maximum in candidates:
        raw = getattr(source, attr, None)
        if (isinstance(raw, bool) or not isinstance(raw, (int, float))
                or not isfinite(raw) or raw < minimum
                or (maximum is not None and raw > maximum)):
            continue
        if field != "soc" and raw <= 0:
            continue
        if field == "odometer" and raw == 65535:
            continue
        stamp = getattr(source, "measurement_time", None)
        origin = {**india_field_provenance(
            source, attr, "ordinary" if source is basic_status else "charge"
        ), "factor": factor}
        usable.append((round(raw * factor, 1), stamp, origin))
    if not usable:
        return None, {} if provenance else None
    value, stamp, origin = max(usable, key=lambda item: item[1] if item[1] is not None else float("-inf"))
    return value, origin if provenance else stamp


def odometer_km(basic_status, charging_data, *, factor, saturation):
    """Odometer in km from a poll's data, or None.

    Prefers ``basicVehicleStatus.mileage``, then falls back to the odometer
    carried in the charging data. The fallback reads ``rvsChargeStatus``,
    which is where ``mileage`` actually lives — ``chrgMgmtData`` has no such
    field, so looking there (as this once did) meant the fallback could never
    fire, and any caller relying on it got None (#262).

    Rejects 0, negatives and the uint16 saturation sentinel.
    """
    if india_measurements(basic_status, charging_data):
        return india_measurement(basic_status, charging_data, "odometer")[0]
    raw = getattr(basic_status, "mileage", None) if basic_status is not None else None
    if raw is not None and raw > 0 and raw != saturation:
        return raw * factor
    if charging_data is not None:
        source = getattr(charging_data, "rvsChargeStatus", None)
        raw = getattr(source, "mileage", None) if source is not None else None
        if raw is not None and raw > 0 and raw != saturation:
            return raw * factor
    return None


# The API reports -128 for fuelRangeElec on several models when the value
# isn't live (typically while parked) rather than omitting the field.
ELECTRIC_RANGE_SENTINEL = -128


def electric_range_km(basic_status, charging_data, *, factor):
    """Remaining electric range in km, or None.

    Prefers the charging block's figure and falls back to basicVehicleStatus,
    matching the Electric Range sensor. Rejects negatives and the -128
    sentinel; 0 is allowed through, since a flat pack really does have no
    range left.
    """
    if india_measurements(basic_status, charging_data):
        return india_measurement(basic_status, charging_data, "range")[0]
    rcs = getattr(charging_data, "rvsChargeStatus", None) if charging_data else None
    for source in (rcs, basic_status):
        if source is None:
            continue
        raw = getattr(source, "fuelRangeElec", None)
        # 0 means "not reported", not "no range left". On an MG HS PHEV
        # mid-charge, rvsChargeStatus.fuelRangeElec sits at 0 for the whole
        # session while imcuVehElecRng climbs 75 -> 120 km, so accepting the 0
        # short-circuits the imcu fallback below and hands every caller a
        # range of zero (#354). That silently produced BOTH of that car's
        # symptoms at once: the range-after-charging projection divides by a
        # zero range and gives up, and the charge-session range delta comes
        # out 0 - 0 = 0, hence "Last Charge Range Added: 0.0 mi" against a
        # charge that really added ~28 miles. A car genuinely at zero range
        # loses nothing here: the imcu fallback answers instead, and if that
        # is also absent, None is more honest than a zero that breaks
        # everything downstream.
        if raw is not None and raw > 0 and raw != ELECTRIC_RANGE_SENTINEL:
            return round(raw * factor, 1)

    # Last resort: the IMCU's own vehicle range. Some models never populate a
    # usable fuelRangeElec — the profiles flag them reliable_fuel_range_elec:
    # False — and the Electric Range sensor already reads this field for them.
    # Anything derived from range (the charge-session range delta, the
    # range-after-charging projection) needs the same fallback or it silently
    # produces nothing on exactly those cars (#262).
    #
    # NB no decimal correction: imcu fields are whole km, unlike
    # fuelRangeElec. Confirmed on a car reporting both — imcuVehElecRng 257
    # against fuelRangeElec 2570.
    chrg = getattr(charging_data, "chrgMgmtData", None) if charging_data else None
    raw = getattr(chrg, "imcuVehElecRng", None) if chrg is not None else None
    if raw is not None and raw > 0 and raw != ELECTRIC_RANGE_SENTINEL:
        return float(raw)
    return None
# The API's totalBatteryCapacity is unreliable on several MG series, which is
# why VEHICLE_PROFILES carries known-good figures. 725 (-> 72.5 kWh with the
# x0.1 decimal correction) is a documented placeholder rather than a real pack
# size, seen identically on EC32/AS33P/S12L and others. A car that reports it
# is far more likely to be emitting the placeholder than to genuinely hold
# 72.5 kWh — and a car that genuinely does gets its figure from its profile.
BATTERY_CAPACITY_PLACEHOLDER_RAW = 725

# Sanity bounds for an API-reported capacity, in kWh. Wide on purpose: this
# only has to reject nonsense (0, negatives, absurd magnitudes), not second
# guess a plausible pack.
MIN_PLAUSIBLE_BATTERY_KWH = 5.0
MAX_PLAUSIBLE_BATTERY_KWH = 200.0

# Deriving a capacity from the pack's own energy reading and its SOC needs a
# SOC high enough that the division is not dominated by quantisation. Both
# inputs arrive in tenths, so at 25% the worst case is well under 1%; below
# that the error grows fast and the BMS energy estimate is least trustworthy
# there anyway.
MIN_SOC_FOR_DERIVED_CAPACITY_PCT = 25.0

# An SOC over 100% is not a reading, it is a decoding fault: the India charge
# frame's SOC is an unsigned field the decoder scales without bounding, so a
# corrupt one divides down to a smaller capacity that still looks plausible
# (37.1 kWh at 127% reads as 29.2 kWh). The kWh band below cannot see that,
# so the bad input has to be rejected here.
MAX_SOC_FOR_DERIVED_CAPACITY_PCT = 100.0


def derive_battery_capacity_kwh(pack_energy_kwh, soc_pct):
    """Usable capacity implied by the pack's own energy reading and its SOC.

    For a car that reports the energy sitting in the pack in real kWh but no
    capacity at all, ``energy / SOC`` recovers the usable pack size from the
    car's own two figures. No per-model table to maintain, and — unlike a
    profile keyed on a series code — no way to mis-key a variant: a bigger
    pack simply reports more energy at the same SOC, so a car answers for
    itself (#302).

    Guarded on SOC at both ends: the division amplifies error as SOC falls,
    and an SOC above 100% is a decoding fault whose result stays inside the
    resolver's plausibility band. Returns ``None`` when either input is
    missing, or the SOC is outside the trusted range.

    :param pack_energy_kwh: energy currently in the pack, kWh.
    :param soc_pct: state of charge, percent.
    :returns: usable capacity in kWh, rounded to 0.1, or ``None``.
    """
    if pack_energy_kwh is None or soc_pct is None:
        return None
    if pack_energy_kwh <= 0:
        return None
    if not (
        MIN_SOC_FOR_DERIVED_CAPACITY_PCT <= soc_pct <= MAX_SOC_FOR_DERIVED_CAPACITY_PCT
    ):
        return None
    return round(pack_energy_kwh / (soc_pct / 100.0), 1)


def resolve_battery_capacity(
    override_kwh,
    profile_kwh,
    api_raw,
    *,
    factor,
    derived_kwh=None,
):
    """Resolve the usable battery capacity and say where it came from.

    Precedence is the one the integration has always documented, with one
    tier appended below it: user override > our per-model profile > the API's
    own figure > a capacity derived from the car's own pack energy and SOC.
    Returns ``(capacity_kwh, source)`` where source is ``"user_override"``,
    ``"profile"``, ``"api"``, ``"derived"``, or ``None`` when nothing usable
    is available.

    Resolving this in one place matters: the Total Battery Capacity sensor
    honoured all three tiers, but ``known_battery_capacity_kwh`` — which the
    charge-session and SOC-efficiency maths read — only ever saw the first
    two. So an unprofiled car showed a populated capacity sensor next to three
    blank sensors derived from it (#262, #302).

    The API tier is guarded: the placeholder is rejected, as are values
    outside a wide plausibility band. A rejected API value falls through to
    the derived tier and, failing that, yields ``None`` — which is honest:
    better a blank capacity than energy figures confidently derived from a
    number the car made up.

    The derived tier sits last on purpose. Only a backend that has evidence
    its pack-energy field is real kWh should supply ``derived_kwh`` — on the
    global protocol that figure is reconstructed from fields inflated ~3× on
    some models, so deriving there would manufacture exactly the confidently
    wrong capacity this resolver exists to refuse. It is passed in rather
    than computed here for that reason.
    """
    if override_kwh is not None:
        return override_kwh, "user_override"
    if profile_kwh is not None:
        return profile_kwh, "profile"
    if api_raw is not None and api_raw != BATTERY_CAPACITY_PLACEHOLDER_RAW:
        capacity = round(api_raw * factor, 2)
        if MIN_PLAUSIBLE_BATTERY_KWH <= capacity <= MAX_PLAUSIBLE_BATTERY_KWH:
            return capacity, "api"
    if derived_kwh is None:
        return None, None
    if not MIN_PLAUSIBLE_BATTERY_KWH <= derived_kwh <= MAX_PLAUSIBLE_BATTERY_KWH:
        return None, None
    return derived_kwh, "derived"


# Target SOC is reported as an enum, not a percentage.
TARGET_SOC_PERCENT_BY_CODE = {1: 40, 2: 50, 3: 60, 4: 70, 5: 80, 6: 90, 7: 100}

# Below this SOC a range projection amplifies noise too much to be useful: at
# 5% SOC a single percentage point of error swings the result by 20%.
MIN_SOC_PCT_FOR_RANGE_PROJECTION = 12.0


def resolve_fuel_tank_litres(override_litres, profile_litres):
    """Resolve the petrol tank size and say where it came from.

    Mirrors resolve_battery_capacity, with one real difference: the SAIC API
    reports no tank size at all, so there is no third "api" tier to fall back
    to — only a user override and our per-model figure.

    Returns ``(litres, source)`` where source is ``"user_override"``,
    ``"profile"``, or ``None`` when neither is available (in which case the
    fuel sensors report % used but not litres, L/100km or mpg, as before).

    The override exists because tank sizes are market-split in ways the
    series code can't distinguish — the MG HS PHEV is documented at 37 L for
    some markets, and owners of 2025/26 UK cars report filling far more than
    that (#354). A per-owner override settles it without us having to pick a
    single number for a model that genuinely ships with more than one.
    """
    if override_litres is not None:
        return override_litres, "user_override"
    if profile_litres is not None:
        return profile_litres, "profile"
    return None, None


def project_range_at_target(current_range, soc_pct, target_soc_pct, *, min_soc_pct=MIN_SOC_PCT_FOR_RANGE_PROJECTION):
    """Project the range the car will have at ``target_soc_pct``, or None.

    Used when the car won't tell us itself (#262). A PHEV has no target SOC
    concept at all, so its IMCU appears to have nothing to project to and
    returns 0 — but the projection is pure ratio work on the range figure the
    car does report, so it needs no battery capacity and is unaffected by any
    capacity override the user has set. Verified against a BEV that reported
    both: 257 km at 51.7% SOC projected to an 80% target gives 398 km, where
    the car itself said 410.

    Whatever unit ``current_range`` is in comes back out; callers pass km.

    Returns None rather than a poor guess when the inputs can't support one:
    below ``min_soc_pct`` the projection amplifies noise too much, and a
    result below the current range means something is stale, since charging
    to a higher SOC cannot reduce your range.
    """
    if current_range is None or soc_pct is None or target_soc_pct is None:
        return None
    if soc_pct < min_soc_pct or current_range <= 0:
        return None
    if not 0 < target_soc_pct <= 100 or target_soc_pct < soc_pct:
        return None
    projected = round(current_range / soc_pct * target_soc_pct, 1)
    if projected < current_range:
        return None
    return projected


# Fields where a zero means "the car isn't reporting this", not a real value.
# A charge that added no range, or a range-after-charging of zero, is not a
# measurement — it's an absence. Cars differ: an MG IM5 reports a retained
# chrgngAddedElecRng between charges, while an MGS6 and an HS PHEV report 0
# throughout (#262, #326). Publishing that 0 makes an absent field look like a
# working sensor, which is how it went unnoticed for years.
ZERO_MEANS_UNREPORTED_FIELDS = frozenset(
    {"chrgngAddedElecRng", "imcuChrgngEstdElecRng"}
)


def is_unreported_zero(field, raw):
    """True when a falsy reading for this field means 'no data', not zero."""
    return field in ZERO_MEANS_UNREPORTED_FIELDS and not raw


# ── Charging-data freshness (#262) ──────────────────────────────────────────
#
# The charging endpoint fails independently of vehicle status (SAIC-side
# timeouts / return code 4 that can last hours), and when it does every
# charging sensor quietly holds its last value. Nothing previously said so:
# the Data Freshness sensor is driven by vehicle status alone, so it could
# read "live" while the charging figures were hours old. This tracks the
# charging endpoint on its own axis.
#
# States stay lowercase snake_case so automations/templates can match on them;
# translations/<lang>.json -> entity.sensor.charging_data_freshness provides
# the display labels.
CHARGING_DATA_FRESHNESS_LIVE = "live"
CHARGING_DATA_FRESHNESS_STALE = "stale"
CHARGING_DATA_FRESHNESS_NO_DATA = "no_data"
CHARGING_DATA_FRESHNESS_STATES = (
    CHARGING_DATA_FRESHNESS_LIVE,
    CHARGING_DATA_FRESHNESS_STALE,
    CHARGING_DATA_FRESHNESS_NO_DATA,
)
LAST_ERROR_MAX_CHARS = 200


class ChargingFreshnessTracker:
    """Record charging-endpoint outcomes and derive a freshness state.

    - live:    the most recent charging fetch succeeded.
    - stale:   the most recent fetch failed, but an earlier one succeeded, so
               the charging sensors are holding values from ``last_success``.
    - no_data: fetches have been attempted but none has succeeded since Home
               Assistant started, so there is nothing to hold (the charging
               sensors show unknown).
    - None:    no fetch attempted yet.

    Timestamps are supplied by the caller (timezone-aware UTC in the
    integration), which keeps this deterministic and testable.
    """

    def __init__(self):
        self.last_success = None
        self.last_attempt = None
        self.stale_since = None
        self.consecutive_failures = 0
        self.last_error = None
        self._last_attempt_ok = None

    def record_success(self, now):
        """The charging endpoint returned usable data at ``now``."""
        self.last_success = now
        self.last_attempt = now
        self.stale_since = None
        self.consecutive_failures = 0
        self.last_error = None
        self._last_attempt_ok = True

    def record_failure(self, now, reason=None):
        """A charging fetch (or the whole update cycle) failed at ``now``.

        ``stale_since`` marks the first failure of the current run, so the
        outage length is visible without scanning history.
        """
        if self._last_attempt_ok is not False:
            self.stale_since = now
        self.last_attempt = now
        self.consecutive_failures += 1
        # Capped: this lands in a state attribute, and SAIC error text can be
        # long.
        self.last_error = str(reason)[:LAST_ERROR_MAX_CHARS] if reason else None
        self._last_attempt_ok = False

    @property
    def state(self):
        """Current freshness state (see class docstring)."""
        if self._last_attempt_ok is None:
            return None
        if self._last_attempt_ok:
            return CHARGING_DATA_FRESHNESS_LIVE
        if self.last_success is None:
            return CHARGING_DATA_FRESHNESS_NO_DATA
        return CHARGING_DATA_FRESHNESS_STALE

    def attributes(self, now):
        """Supporting evidence for the freshness sensor.

        ``data_age_minutes`` is how old the values the charging sensors are
        currently showing are -- 0 when live, growing while stale.
        """
        attrs = {"consecutive_failures": self.consecutive_failures}
        if self.last_success is not None:
            attrs["last_success"] = self.last_success.isoformat()
            age = (now - self.last_success).total_seconds() / 60
            attrs["data_age_minutes"] = max(0, round(age))
        if self.stale_since is not None:
            attrs["stale_since"] = self.stale_since.isoformat()
        if self.last_error:
            attrs["last_error"] = self.last_error
        return attrs


def format_outage(seconds):
    """'2 h 7 min', '45 min', 'under a minute'."""
    minutes = int(max(0, seconds) // 60)
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def charging_freshness_change(before_state, before_since, tracker, now, tz=None):
    """The log message for a change in Charging Data Freshness, or None.

    Nothing was logged when charging data went stale or came back, so an
    outage only showed in the sensor's history (@HarryFlatter, #445: a
    two-hour SAIC outage on 20 Oct 2026). One line when it goes, one when it
    returns with how long it was gone; nothing while it stays the same.

    :param before_state: the tracker's state before this outcome was recorded.
    :param before_since: its ``stale_since`` before this outcome was recorded.
    :param tz: time zone for the clock time in the message (HA's own).
    """
    after = tracker.state
    if after == before_state:
        return None
    if after == CHARGING_DATA_FRESHNESS_LIVE:
        if before_since is None:
            return None  # first fetch after startup: nothing to report
        return f"back after {format_outage((now - before_since).total_seconds())}"
    reason = tracker.last_error or "no reason given"
    if after == CHARGING_DATA_FRESHNESS_STALE:
        held = tracker.last_success.astimezone(tz).strftime("%H:%M")
        return f"not available ({reason}); charging sensors are holding the values from {held}"
    if after == CHARGING_DATA_FRESHNESS_NO_DATA:
        return f"not available yet ({reason}); charging sensors stay unknown until it arrives"
    return None


# ── Phantom since-charge counter resets (#262) ──────────────────────────────
#
# Some cars reset their own since-charge counters without a charge. Captured in
# @HarryFlatter's log (MG HS PHEV): after a ~2 h SAIC outage the first good
# response had mileageSinceLastCharge 6100 -> 0, powerUsageSinceLastCharge
# 266 -> 0, lastChargeEndingPower reset to the pack's current energy, and a
# charge record stamped mid-outage with startTime 0 -- while SOC, plug state,
# charging status and odometer were all unchanged. A genuine charge record in
# the same log carries a real start and end time.
#
# SinceChargeCounterGuard accepts a reset only with positive evidence of a
# charge, and otherwise holds the previous figures and keeps counting on top
# of them. It fails safe: when evidence is ambiguous it ACCEPTS the reset,
# i.e. exactly the behaviour before this guard existed.

# SOC rise (percentage points) that proves a charge while the odometer hasn't
# moved -- parked SOC wobble is a few tenths.
COUNTER_RESET_SOC_RISE_PARKED_PCT = 1.0
# SOC rise that proves a charge even if the car was also driven in between --
# well beyond what regen can add between two polls.
COUNTER_RESET_SOC_RISE_ANY_PCT = 5.0

# A since-charge counter only counts as reset when it falls below this share
# of its previous value: a reset (a charge, or a phantom one) takes it back
# to about zero. A smaller fall is the car's figure wobbling, and the higher
# value is kept until the car's passes it. @Heiko-Schneider's MG4, 14-16 Oct
# 2026 (#436): Power Usage Since Last Charge going 25.0 -> 24.9 -> 25.0 ->
# 24.9 kWh. Each dip was taken as a phantom reset and the whole previous
# figure added on top, nine times: 297.9 kWh shown for the car's 45.0.
COUNTER_RESET_FRACTION = 0.5


# Raw odometer units (0.1 km): the charge baseline is only re-saved when it
# moves by more than 1 km.
BASELINE_PERSIST_TOLERANCE = 10

# mileageSinceLastCharge is a 16-bit field; SAIC sends its maximum, 65535
# (6553.5 km), as "no figure". Seen on an HS Super Hybrid straight after a
# charge, parked and plugged in, with powerUsageSinceLastCharge 0 (#555): shown
# as 4,072 mi. The same value would also be what a car driven more than
# 6553.5 km since its last charge gets stuck at.
SINCE_CHARGE_KM_NO_FIGURE = 65535


class SinceChargeCounterGuard:
    """Hold the since-charge counters through a reset that wasn't a charge.

    Readings are raw API values: ``km`` (mileageSinceLastCharge), ``kwh``
    (powerUsageSinceLastCharge), ``ending`` (lastChargeEndingPower),
    ``start``/``end`` (the charge record's times), ``soc`` (percent),
    ``odo`` (odometer, raw) and ``plugged`` (any plug/charging indication).

    A reset is a since-charge counter going DOWN, or the charge record's end
    time changing. It is accepted when any of these was seen since the last
    reading (``charge_seen`` spans polls, and is spent once the car drives):

    - the car plugged in / charging (status, gun, or plug flags);
    - SOC up by COUNTER_RESET_SOC_RISE_PARKED_PCT with the odometer unmoved,
      or by COUNTER_RESET_SOC_RISE_ANY_PCT regardless;
    - a new charge record with a real start time before its end time.

    Otherwise it's ignored: each counter that dropped is folded into an
    offset (the counters reset to 0, so everything after it is new usage on
    top of what was shown), and lastChargeEndingPower is held. The next
    genuine charge clears all of it.

    Second SAIC fault, same field: mileageSinceLastCharge sometimes carries
    the ODOMETER instead (@HarryFlatter's HS PHEV: 61120 == odometer 61120
    after the 23 Sep charge, rising with it -- 61150/61150, 61160/61160 --
    until the next plug-in reset it to 0; the 25 Sep charge ended correctly
    at 0). Third: 65535, SAIC's "no figure" (SINCE_CHARGE_KM_NO_FIGURE, #555).
    A reading whose km equals the odometer, or is 65535, is never trusted: it plays
    no part in reset detection, and the figure is worked out from
    ``baseline_odo`` -- the odometer at the last charge, i.e. odo - km from
    every sane reading (constant while driving, as both rise together). If
    the same reading accepts a genuine charge, the charge just happened, so
    the baseline becomes this odometer and the figure is 0. With no baseline
    it's reported as None (sensors hold their last value) rather than the
    odometer.
    """

    def __init__(self):
        self.last = None
        self.offset_km = 0
        self.offset_kwh = 0
        self.held_ending = None
        self.charge_seen = False
        self.ignored_at = None
        self.ignored_count = 0
        self.baseline_odo = None
        self.odometer_in_km = False
        self._accepted_reset = False
        self.wobbled = []

    # -- persistence (stored alongside trip stats) --

    def to_dict(self, *, india=False):
        return {
            **({"india_provenance": self.india_provenance}
               if india is True and hasattr(self, "india_provenance") else {}),
            "last": self.last,
            "offset_km": self.offset_km,
            "offset_kwh": self.offset_kwh,
            "held_ending": self.held_ending,
            "charge_seen": self.charge_seen,
            "ignored_at": self.ignored_at,
            "ignored_count": self.ignored_count,
            "baseline_odo": self.baseline_odo,
        }

    @classmethod
    def from_dict(cls, data, *, india=False):
        guard = cls()
        if isinstance(data, dict):
            if india is True and isinstance(data.get("india_provenance"), dict):
                guard.india_provenance = data["india_provenance"]
            guard.last = data.get("last")
            guard.offset_km = data.get("offset_km") or 0
            guard.offset_kwh = data.get("offset_kwh") or 0
            guard.held_ending = data.get("held_ending")
            guard.charge_seen = bool(data.get("charge_seen"))
            guard.ignored_at = data.get("ignored_at")
            guard.ignored_count = data.get("ignored_count") or 0
            guard.baseline_odo = data.get("baseline_odo")
        return guard

    @property
    def holding(self):
        """True while figures are being held over an ignored reset."""
        return bool(self.offset_km or self.offset_kwh or self.held_ending is not None)

    def attributes(self):
        attrs = {
            "counter_reset_held": self.holding,
            "mileage_since_charge_from_odometer": self.odometer_in_km,
        }
        if self.ignored_at:
            attrs["ignored_counter_reset_at"] = self.ignored_at
            attrs["ignored_counter_resets"] = self.ignored_count
        return attrs

    # -- evidence --

    @staticmethod
    def _dropped(last, reading, key):
        new, old = reading.get(key), last.get(key)
        return new is not None and old is not None and new < old

    @classmethod
    def _fell_to_reset(cls, last, reading, key):
        """Dropped far enough to be a reset (see COUNTER_RESET_FRACTION)."""
        return cls._dropped(last, reading, key) and (
            reading[key] < last[key] * COUNTER_RESET_FRACTION
        )

    @classmethod
    def _wobbled(cls, last, reading, key):
        """Dipped a little: the car's figure wobbling, not a reset."""
        return cls._dropped(last, reading, key) and not cls._fell_to_reset(
            last, reading, key
        )

    def repair_one_sided_hold(self):
        """Undo holds that wobbles built up before COUNTER_RESET_FRACTION.

        A reset takes both counters back together; a hold on only one of
        them (energy but not distance, as on #436's MG4) can only have come
        from that counter wobbling. Returns True when anything was cleared.
        """
        repaired = False
        if self.offset_kwh and not self.offset_km:
            self.offset_kwh = 0
            repaired = True
        if self.offset_km and not self.offset_kwh:
            self.offset_km = 0
            repaired = True
        return repaired

    @staticmethod
    def _soc_evidence(last, reading):
        new, old = reading.get("soc"), last.get("soc")
        if new is None or old is None:
            return False
        rise = new - old
        if rise >= COUNTER_RESET_SOC_RISE_ANY_PCT:
            return True
        odo_new, odo_old = reading.get("odo"), last.get("odo")
        return (
            rise >= COUNTER_RESET_SOC_RISE_PARKED_PCT
            and odo_new is not None
            and odo_new == odo_old
        )

    @staticmethod
    def _record_evidence(last, reading):
        start, end = reading.get("start"), reading.get("end")
        return (
            bool(start)
            and end is not None
            and start < end
            and start != last.get("start")
        )

    # -- main entry point --

    def adjusted(self, reading):
        """The reading with any held offsets / ending power applied."""
        out = dict(reading)
        if out.get("km") is not None:
            out["km"] = self.offset_km + out["km"]
        if out.get("kwh") is not None:
            out["kwh"] = self.offset_kwh + out["kwh"]
        if self.held_ending is not None:
            out["ending"] = self.held_ending
        return out

    @staticmethod
    def _km_is_odometer(reading):
        km, odo = reading.get("km"), reading.get("odo")
        return km is not None and bool(odo) and km == odo

    @classmethod
    def _km_untrusted(cls, reading):
        """SAIC's km is the odometer (#262) or its "no figure" 65535 (#555)."""
        return (
            cls._km_is_odometer(reading)
            or reading.get("km") == SINCE_CHARGE_KM_NO_FIGURE
        )

    def process(self, now_iso, reading):
        """Feed one raw reading. Returns ``(adjusted, event, persist)``.

        ``event`` is None, "ignored" or "accepted" (a reset accepted while
        figures were being held). ``persist`` says the state is worth saving:
        on any event, on every change while holding, and whenever the charge
        baseline moves, so a restart can't lose either.

        ``adjusted["km_from_odometer"]`` is True when SAIC's km was the
        odometer or 65535 and was replaced (possibly by None).
        """
        bogus = self._km_untrusted(reading)
        # The last km as stored: 65535 there means a version before #555 took
        # it as a real figure (this one stores the worked-out one instead).
        prev_km = (self.last or {}).get("km")
        logic_reading = dict(reading, km=None) if bogus else reading
        self._accepted_reset = False
        baseline_before = self.baseline_odo

        adjusted, event, persist = self._process(now_iso, logic_reading)
        odo = reading.get("odo")

        if bogus:
            if self._accepted_reset:
                self.baseline_odo = odo  # a genuine charge, just now
            elif (
                prev_km == SINCE_CHARGE_KM_NO_FIGURE
                and self.baseline_odo is not None
                and odo
                and odo - self.baseline_odo >= SINCE_CHARGE_KM_NO_FIGURE
            ):
                # Worked out from a 65535 taken as a real figure (before #555
                # was fixed): no baseline at all is better.
                self.baseline_odo = None
            if (
                self.baseline_odo is None
                and odo
                and reading.get("km") == SINCE_CHARGE_KM_NO_FIGURE
                and reading.get("kwh") == 0
            ):
                # "No figure" with nothing used since the charge: the car
                # hasn't been driven since it, so it's 0 from here (#555).
                self.baseline_odo = odo
            km_out = None
            if (
                self.baseline_odo is not None
                and odo
                and odo >= self.baseline_odo
            ):
                km_out = odo - self.baseline_odo
            adjusted["km"] = km_out
            self.last["km"] = km_out
        elif adjusted.get("km") is not None and odo:
            self.baseline_odo = odo - adjusted["km"]
        adjusted["km_from_odometer"] = bogus
        self.odometer_in_km = bogus

        # Save when the baseline genuinely moves (a charge, or the first one
        # seen) -- not on the odd tenth of a km if SAIC's mileage and odometer
        # tick at slightly different moments while driving.
        if self.baseline_odo is not None and (
            baseline_before is None
            or abs(self.baseline_odo - baseline_before) > BASELINE_PERSIST_TOLERANCE
        ):
            persist = True
        return adjusted, event, persist

    def _process(self, now_iso, reading):
        """Feed one raw reading (km already cleared if it was the odometer). Returns ``(adjusted, event, persist)``.

        ``event`` is None, "ignored" or "accepted" (a reset accepted while
        figures were being held). ``persist`` says the state is worth saving:
        on any event, and on every change while holding, so a restart can't
        drop the held figures back to the raw post-reset ones.
        """
        if reading.get("plugged"):
            self.charge_seen = True
        last = self.last
        self.last = dict(reading)
        if last is None:
            return self.adjusted(reading), None, self.holding

        # A counter that only dipped keeps its previous value (#436), as if
        # the car had reported that. Never a reset, never added to.
        self.wobbled = [
            key for key in ("km", "kwh") if self._wobbled(last, reading, key)
        ]
        if self.wobbled:
            reading = dict(reading)
            for key in self.wobbled:
                reading[key] = last[key]
            self.last = dict(reading)

        reset = (
            self._fell_to_reset(last, reading, "km")
            or self._fell_to_reset(last, reading, "kwh")
            or (
                reading.get("end") is not None
                and last.get("end") is not None
                and reading["end"] != last["end"]
            )
        )
        if not reset:
            if self._dropped(reading, last, "km"):  # km went UP: car driven
                # Plug evidence from before a drive says nothing about a
                # reset after it.
                self.charge_seen = bool(reading.get("plugged"))
            return self.adjusted(reading), None, self.holding and reading != last

        evidence = (
            self.charge_seen
            or self._soc_evidence(last, reading)
            or self._record_evidence(last, reading)
        )
        if evidence:
            self._accepted_reset = True
            was_holding = self.holding
            self.offset_km = self.offset_kwh = 0
            self.held_ending = None
            self.charge_seen = bool(reading.get("plugged"))
            return self.adjusted(reading), ("accepted" if was_holding else None), was_holding

        # Phantom: counters reset to 0, so fold the whole previous raw value
        # of each counter that dropped into its offset.
        if self._fell_to_reset(last, reading, "km"):
            self.offset_km += last["km"]
        if self._fell_to_reset(last, reading, "kwh"):
            self.offset_kwh += last["kwh"]
        if (
            self.held_ending is None
            and last.get("ending") is not None
            and reading.get("ending") != last.get("ending")
        ):
            self.held_ending = last["ending"]
        self.ignored_at = now_iso
        self.ignored_count += 1
        return self.adjusted(reading), "ignored", True


# ── Code-8 rejection advice ─────────────────────────────────────────────────
#
# SAIC answers several different rejections with return code 8. Until
# 2026-09-24 every one was reported as "remote command limit reached -- start
# the car with the physical key", including a transient rejection that cleared
# by itself 74 seconds later. The notification now quotes SAIC's own message
# and only gives advice that message supports.


_LIMIT_WORDS = ("limit", "maximum", "exceed", "number of times")
# SAIC's message for the remote-command limit doesn't always use the word: on
# an MG4 Urban it's "Too frequent operations. Please use the physical key to
# restart the vehicle, lock the car and turn off the engine, and then try
# again.(71)" (#470). Telling you to restart the car with the key is the limit;
# "too frequent" on its own isn't (see below).
_KEY_RESTART_WORDS = ("physical key", "restart the vehicle")


def command_rejection_is_limit(saic_message) -> bool:
    """True only when SAIC's own message says a limit has been reached, or
    says to restart the car with the key, which is what resets it.

    Code 8 on its own doesn't: on 2026-10-02 an MGS6 answered two commands
    with "Request failed. Please check the vehicle status and try again.(8)"
    about a minute after a climate session had ended, and accepted the next
    one 15 seconds later. (Why is not known. The car was not answering status
    requests at the time; a stop followed by a start the next day was
    accepted straight away.)
    """
    text = (saic_message or "").lower()
    return any(word in text for word in _LIMIT_WORDS + _KEY_RESTART_WORDS)


def command_rejection_advice(saic_message):
    """What to tell the user, based only on what SAIC's message says."""
    text = (saic_message or "").lower()
    if command_rejection_is_limit(saic_message):
        # Waiting doesn't reset it (#470): only a start with the key does.
        return (
            "SAIC won't accept more remote commands until the car has been "
            "started with the key. Start it, switch it off and lock it, then "
            "try again. Waiting won't reset it."
        )
    if "frequent" in text:
        return "SAIC says commands are being sent too often. Wait a minute and try again."
    if "network status" in text or "(253)" in text:
        # #488: SAIC said this after 15 s of not hearing back from an HS PHEV,
        # which had unlocked anyway. It means "no confirmation", not "no".
        return (
            "SAIC didn't hear back from the car in time, so the car may still "
            "have done it. Check the car before trying again."
        )
    return (
        "Try again in a minute. If every command keeps being rejected, check "
        "the log for SAIC's full response."
    )


def parse_holiday_until(raw):
    """Holiday Mode Until from the options: an aware UTC datetime, or None."""
    from datetime import datetime, timezone

    if isinstance(raw, datetime):
        value = raw
    elif isinstance(raw, str) and raw:
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def v2l_enabled(coordinator) -> bool:
    """True when the V2L sensors are added (the Has V2L option)."""
    return bool(getattr(coordinator, "has_v2l", False))


# Charging statuses with their own polling interval.
DC_CHARGING_STATUS = 10
# 11 was taken to be "super offboard" DC charging and polled as DC charging.
# An MGS6 reports it with a V2L adapter in the port and nothing flowing
# (8 Nov 2026).
V2L_ADAPTER_STATUS = 11
V2X_DISCHARGING_STATUS = 13

# Charging, and not DC (10) or discharging (13): 3 and 12 only say "Charging".
AC_CHARGING_STATUSES = frozenset({1, 3, 12})
# No single-phase supply reads this high, so it is the voltage between phases.
THREE_PHASE_MIN_VOLTS = 300


def charger_input_power_kw(volts, amps, charging_status):
    """The on-board charger's AC input power in kW, unrounded (#494).

    On three phases the car reports the voltage between phases (about 400 V)
    and the current per phase, so the power is √3 x volts x amps: an MG4 at
    404 V and 9.0 A drew 6.2 kW by its wallbox, not 3.64 kW. Only while AC
    charging. A three-phase supply with 230 V between phases (Norway, for
    example) can't be told from single phase by its voltage.
    """
    power = volts * amps / 1000.0
    if charging_status in AC_CHARGING_STATUSES and volts >= THREE_PHASE_MIN_VOLTS:
        power *= sqrt(3)
    return power


# Battery heating (PTC). On/off is bmsPTCHeatReqDspCmd (1 heating, 2 off), as
# in mg-saic-client (is_battery_heating) and the MQTT gateway.
# bmsPTCHeatResp / ptcHeatResp is the reason heating stopped or wasn't
# started (HeatingStopReason in mg-saic-client). Seen on cars, Nov 2026:
# - MGS6, charging at 28%, 4 C: the start command's reply was ptcHeatResp 4,
#   ptcHeatReqDspCmd 2, and the iSmart app, asked the same, showed "Battery
#   pack does not need to be heated".
# - HS PHEV (#487), full and plugged in: reply ptcHeatResp 0, ptcHeatReqDspCmd
#   2, heating stayed off.
# The polls afterwards showed bmsPTCHeatResp back at 0 both times, so the
# reason is only in the command's reply.
BATTERY_HEATING_ON = 1
BATTERY_HEATING_REASONS = {
    2: "the battery is too low to heat",
    3: "a heating stop condition was reached",
    4: "the battery pack doesn't need to be heated",
    5: "the heating stop time was reached",
    7: "the battery heating system reported a fault",
}


def is_battery_heating(chrg_mgmt) -> bool:
    """Whether the car reports battery heating as running."""
    return getattr(chrg_mgmt, "bmsPTCHeatReqDspCmd", None) == BATTERY_HEATING_ON


def battery_heating_reason(code) -> str | None:
    """The car's reason for heating stopping or not starting, or None."""
    return BATTERY_HEATING_REASONS.get(code)


def battery_heating_refusal(response) -> str | None:
    """Why the car didn't start battery heating, from its reply to the command.

    None when the reply says it's heating, or doesn't say either way (no
    reply, or no ptcHeatReqDspCmd): only a clear "off" counts as declined.
    """
    if response is None:
        return None
    state = getattr(response, "ptcHeatReqDspCmd", None)
    if state is None or state == BATTERY_HEATING_ON:
        return None
    code = getattr(response, "ptcHeatResp", None)
    reason = battery_heating_reason(code)
    if reason:
        return f"The car says {reason} (reason {code})"
    return f"The car didn't start it and didn't say why (reason {code})"


def power_tailgate_enabled(coordinator) -> bool:
    """True when Open Boot uses the power tailgate and Close Boot is added.

    Needs the Has Power Tailgate option and a backend that sends the power
    tailgate command (the global one; India doesn't).
    """
    if not getattr(coordinator, "has_power_tailgate", False):
        return False
    from .backends import Feature

    supports = getattr(coordinator, "backend_supports", None)
    return bool(supports(Feature.POWER_TAILGATE)) if supports else True
