# File: trip_stats.py
"""Trip and efficiency statistics for MG SAIC vehicles (#301).

This module derives per-trip statistics (distance, energy/fuel used, and
efficiency) from the odometer, state-of-charge and fuel-level snapshots the
coordinator already collects, plus the known battery capacity and (for
combustion models) a per-model fuel-tank size.

Design (see discussion #301)
----------------------------
The SAIC message queue fires a type-323 "vehicle start" message on every
ignition-on, which the account poller turns into an immediate data refresh,
so the coordinator sees a fresh odometer/SOC/fuel reading right at the start
of a drive. There is no shutdown message, but the coordinator independently
detects the power-on -> power-off transition (``is_powered_on``) on a poll
and records ``last_powered_off_time``. So a trip is:

    OPEN   on the power-on transition   -> snapshot (odometer, soc, fuel, ts)
    CLOSE  on the power-off transition  -> snapshot again, compute the trip

Closing on power-off (rather than on the *next* start) means the end SOC/fuel
are captured before any charging or refuelling begins, which removes the
"charged between drives" ambiguity for the energy maths.

The maths in this file is deliberately pure and free of Home Assistant
imports so it can be unit-tested directly. ``TripStatsManager`` wraps it with
the HA ``Store`` persistence and event firing.

Accuracy notes
--------------
* Distance (odometer delta) is exact once the car is off.
* SOC and fuel level are integer percentages, so energy/fuel figures are
  coarse for very short trips.
* Trip *duration* is start-message time to power-off *detection* time, so it
  can trail the real shutdown by up to a poll interval — treat as approximate.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, replace
from datetime import datetime, timezone
import json
from math import isfinite
from typing import Any


INDIA_PROVENANCE_VERSION = 1
INDIA_PROVENANCE_MAX_BYTES = 6144
_INDIA_ORIGIN_TEXT = ("source", "field", "operation", "method", "resolution", "substitution")
_INDIA_ORIGIN_NUMBERS = (
    "value", "factor", "energy_correction", "current_factor", "voltage_factor",
    "updated_at", "reset_count", "offset_value", "offset_updated_at",
)
_INDIA_INPUTS = (
    "raw", "offset", "previous_raw", "odometer", "distance", "baseline", "soc", "range",
    "soc_pct", "pack_energy_kwh", "capacity_kwh", "bmsPackVol", "bmsPackCrnt",
    "bmsChrgSts", "battery_energy_kwh", "power_usage_since_last_charge_kwh",
)
_INDIA_SNAPSHOT_FIELDS = (
    "ts", "odometer_km", "soc_pct", "fuel_pct", "since_charge_km",
    "since_charge_kwh", "capacity_kwh", "tank_litres", "range_km",
    "pack_energy_kwh", "record_start", "record_end", "chargingDuration",
    "power_kw", "soc_low_pct",
)
_INDIA_TRIP_FIELDS = (
    "ts", "odometer_km", "soc_pct", "fuel_pct", "since_charge_km",
    "since_charge_kwh", "capacity_kwh", "tank_litres",
)
_INDIA_CHARGE_FIELDS = (
    "ts", "soc_pct", "odometer_km", "range_km", "pack_energy_kwh",
    "record_start", "record_end", "chargingDuration", "power_kw", "capacity_kwh",
)


def _india_text(value, limit=96):
    if not isinstance(value, str) or len(value) > limit:
        return None
    try:
        # Bound the serialized representation too (including escaped controls).
        return value if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) - 2 <= limit else None
    except UnicodeEncodeError:
        return None


def _india_number(value):
    # Booleans, non-finite values and arbitrary-size integers are not telemetry.
    if type(value) is int:
        return value if value.bit_length() <= 64 else None
    if type(value) is float and isfinite(value):
        return value
    return None


def _india_time(value):
    if _india_number(value) is not None:
        return value
    text = _india_text(value, 40)
    if text is not None:
        try:
            datetime.fromisoformat(text)
            return text
        except ValueError:
            pass
    return None


def _india_origin_leaf(origin):
    """Copy only bounded scalars; never copy a caller's nested containers."""
    if not isinstance(origin, dict):
        return {"source": "unknown", "measurement_time": None}
    result = {}
    for key in _INDIA_ORIGIN_TEXT:
        value = _india_text(origin.get(key), 48 if key in ("source", "field") else 96)
        if value is not None:
            result[key] = value
    for key in _INDIA_ORIGIN_NUMBERS:
        value = _india_number(origin.get(key))
        if value is None and key in ("updated_at", "offset_updated_at"):
            value = _india_time(origin.get(key))
        if value is None and key == "value":
            value = _india_text(origin.get(key), 64)
        if value is not None:
            result[key] = value
    if "measurement_time" in origin:
        # Source-selection compares these clocks numerically. ISO labels remain
        # valid in ts.value/updated_at, but cannot become a retained source clock.
        result["measurement_time"] = _india_number(origin["measurement_time"])
    if type(origin.get("held")) is bool:
        result["held"] = origin["held"]
    result.setdefault("source", "unknown")
    return result


def compact_india_origin(origin):
    """Keep the selected value's origin, with at most four direct input leaves.

    Old reset metadata can contain arbitrarily deep ancestry. This function
    never walks that history. A short selected-raw/filtered chain can recover
    an original clock without substituting the time at which it was restored.
    """
    result = _india_origin_leaf(origin)
    if not isinstance(origin, dict):
        return result
    selected = origin
    seen = set()
    for _ in range(8):
        if not isinstance(selected, dict) or id(selected) in seen:
            break
        seen.add(id(selected))
        stamp = _india_number(selected.get("measurement_time"))
        if stamp is not None:
            if result.get("measurement_time") is None:
                result["measurement_time"] = stamp
            break
        inputs = selected.get("inputs")
        selected = inputs.get("raw") if isinstance(inputs, dict) else selected.get("input")
    inputs = origin.get("inputs")
    if isinstance(inputs, dict):
        leaves = {}
        for key in _INDIA_INPUTS:
            if isinstance(inputs.get(key), dict):
                leaf = _india_origin_leaf(inputs[key])
                # An input identifies an observation, not another calculation.
                for description in ("operation", "method", "substitution"):
                    leaf.pop(description, None)
                leaves[key] = leaf
                if len(leaves) == 4:
                    break
        if leaves:
            result["inputs"] = leaves
    target = origin.get("target_soc")
    if isinstance(target, dict):
        result["target_soc"] = _india_origin_leaf(target)
    return result


def _bounded_india_provenance(result):
    """Put a final byte ceiling on optional descriptions, never numeric state."""
    def size():
        return len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    if size() <= INDIA_PROVENANCE_MAX_BYTES:
        return result
    # Only our freshly built, finite, shallow structure is visited here.
    pending = [result]
    while pending:
        item = pending.pop()
        if not isinstance(item, dict):
            continue
        if "source" in item:
            for key in ("inputs", "operation", "method", "target_soc"):
                item.pop(key, None)
        pending.extend(value for value in item.values() if isinstance(value, dict))
    result["summary_only"] = True
    if size() <= INDIA_PROVENANCE_MAX_BYTES:
        return result
    # The fixed schemas below fit within the ceiling using these minimal
    # origins. Keep every selected field's source, clock and held flag.
    pending = [result]
    while pending:
        item = pending.pop()
        if "source" in item:
            for key in tuple(item):
                if key not in ("source", "field", "measurement_time", "held"):
                    item.pop(key)
        for key in ("calculations", "power_record", "calculation"):
            item.pop(key, None)
        pending.extend(value for value in item.values() if isinstance(value, dict))
    return result


def compact_india_provenance(value, *, kind="snapshot"):
    """Project optional India metadata onto a versioned, bounded schema.

    Missing/unknown versions have no effect on numeric trip or guard state.
    Unversioned PR data is accepted as legacy input. Histories are never
    copied: only the latest trip and current guard inputs may be retained.
    """
    if not isinstance(value, dict):
        return None
    version = value.get("schema_version")
    if version is not None and (type(version) is not int or version != INDIA_PROVENANCE_VERSION):
        return None
    result = {"schema_version": INDIA_PROVENANCE_VERSION}

    def origin(key):
        if isinstance(value.get(key), dict):
            result[key] = compact_india_origin(value[key])

    def group(key, child_kind, fields=None):
        raw = value.get(key)
        if isinstance(raw, dict) and fields is not None:
            raw = {name: raw[name] for name in ("schema_version", "summary_only", *fields) if name in raw}
        item = compact_india_provenance(raw, kind=child_kind)
        if item is not None:
            result[key] = item

    if kind == "snapshot":
        for key in _INDIA_SNAPSHOT_FIELDS:
            origin(key)
    elif kind in ("trip", "charge"):
        for key in ("start", "end"):
            group(key, "snapshot", _INDIA_TRIP_FIELDS if kind == "trip" else _INDIA_CHARGE_FIELDS)
        if kind == "trip":
            group("baseline", "snapshot", ("since_charge_km", "since_charge_kwh"))
        capacity = value.get("capacity_kwh")
        if isinstance(capacity, dict):
            if isinstance(capacity.get("origin"), dict):
                result["capacity_kwh"] = {
                    "value": _india_number(capacity.get("value")),
                    "origin": compact_india_origin(capacity["origin"]),
                }
            else:
                origin("capacity_kwh")
        calculations = value.get("calculations")
        if isinstance(calculations, dict):
            methods = {}
            for key in ("distance_km", "energy_kWh"):
                item = calculations.get(key)
                if not isinstance(item, dict):
                    continue
                method = _india_text(item.get("operation"), 48)
                inputs = item.get("inputs")
                if method is not None:
                    methods[key] = {"operation": method}
                    if isinstance(inputs, (list, tuple)):
                        methods[key]["inputs"] = [
                            name for name in inputs[:3] if _india_text(name, 48) is not None
                        ]
            if kind == "charge":
                for key in ("energy_soc", "energy_counter", "range_added", "average_power", "energy_measured"):
                    description = _india_text(calculations.get(key))
                    if description is not None:
                        methods[key] = description
                    elif key == "energy_measured" and isinstance(calculations.get(key), str):
                        methods[key] = "power_integration_with_boundary_estimates"
            if methods:
                result["calculations"] = methods
        power = value.get("power_record")
        if isinstance(power, dict):
            result["power_record"] = {
                key: number for key in ("kwh", "first_ts", "first_kw", "last_ts", "last_kw",
                                        "samples", "max_gap_s", "held_zero_ts", "ignored_zero_samples")
                if (number := _india_number(power.get(key))) is not None
            }
    elif kind == "tally":
        latest = value.get("latest_trip")
        history = value.get("trips")
        if latest is None and isinstance(history, list) and history:
            latest = history[-1]
        latest = compact_india_provenance(latest, kind="trip")
        if latest is not None:
            result["latest_trip"] = latest
        origin("since_charge_km")
    elif kind == "driving":
        group("tally", "tally")
        for key in ("parked_reference", "distance_since_charge", "energy_since_charge"):
            origin(key)
    elif kind == "guard":
        for key in ("last", "raw"):
            items = value.get(key)
            if isinstance(items, dict):
                result[key] = {field: compact_india_origin(items[field])
                               for field in ("km", "kwh", "ending", "odo")
                               if isinstance(items.get(field), dict)}
        for key in ("offset_km", "offset_kwh", "held_ending", "baseline_odo"):
            origin(key)
    elif kind == "sensor":
        group("baseline", "snapshot", ("ts", "soc_pct", "odometer_km", "soc_low_pct"))
        for key in ("distance", "energy", "soc_pct", "odometer_km", "capacity_kwh"):
            origin(key)
    else:
        raise ValueError(f"Unknown India provenance kind: {kind}")
    calculation = _india_text(value.get("calculation"))
    if calculation is not None:
        result["calculation"] = calculation
    if value.get("summary_only") is True:
        result["summary_only"] = True
    return _bounded_india_provenance(result) if len(result) > 1 else None


def _compact_india_record(record, kind, *, india=True):
    if not isinstance(record, dict) or "india_provenance" not in record:
        return record
    selected = dict(record)
    raw = selected.pop("india_provenance")
    metadata = compact_india_provenance(raw, kind=kind) if india is True else None
    if metadata is not None:
        selected["india_provenance"] = metadata
    return selected

# Minimum SOC rise (%) above the lowest point seen since the baseline was set
# for the car to be considered charging. Above the post-drive pack rebound
# (typically 0.1-0.4%), below any charge worth rebasing on.
SOC_CHARGE_RISE_PCT = 0.5

# A SOC rise only counts as a charge if the car hasn't moved since the last
# parked reading. Charging happens standing still; regen needs movement, so a
# moved odometer means the gain came from driving (#354). 0.05 km is below the
# API's 0.1 km odometer resolution, so any real movement clears it.
REGEN_ODOMETER_MOVED_KM = 0.05

# Minimum SOC rise (%) for a plugged-in period to be recorded as a charge.
# Filters out a plug-in that delivered nothing and the small SOC rebound the
# pack reports after a drive.
MIN_CHARGE_SOC_PCT = 0.5

# A fuel-level RISE of at least this many percentage points across a trip is
# treated as a refuel rather than sender noise (#354, @HarryFlatter).
#
# Unlike the SOC side, there is no refuel-session tracking to check against --
# the car reports no "refuelling" state, and a refuel leaves no trace beyond
# the level going up, so this is a magnitude judgement rather than evidence.
# Fuel senders are genuinely noisy (slosh on hills and cornering moves the
# reading by a few points either way), so the threshold has to clear that
# noise floor. 5 points is roughly 2 litres in a 37 L tank -- below any real
# splash-and-dash, comfortably above ordinary slosh.
REFUEL_MIN_RISE_PCT = 5.0

# Abandon (rather than record) a charge session left open longer than this —
# a missed charge-stop shouldn't produce a nonsense figure days later.
MAX_OPEN_CHARGE_SECONDS = 48 * 3600
# A charge that stops while the car stays plugged in, without the car saying
# it has finished, is treated as paused rather than over -- cars pause briefly
# as the battery nears full, and a charger can pause one too. If it is still
# not charging this long after the first reading that saw it stopped, the
# charge is taken to have ended when it stopped.
CHARGE_PAUSE_MAX_SECONDS = 20 * 60
# The car's charge record is only kept for a charge closed against an earlier
# "stopped" reading (see charge_end_from_stopped) if it ended no later than
# this after that reading -- otherwise it may be a later charge's.
STOPPED_RECORD_MARGIN_S = 600

# Reject an odometer delta larger than this (km) as a single trip — protects
# against odometer rollover, the uint16 saturation sentinel slipping through,
# or a garbage reading. A genuine single drive won't exceed this.
MAX_PLAUSIBLE_TRIP_KM = 2000.0

# Minimum odometer movement (km) for a retrospective (never-seen-live) trip to
# be recorded, so odometer rounding / parking shuffles aren't logged as trips.
MIN_RETRO_TRIP_KM = 1.0

# Some cars' since-charge counters (mileageSinceLastCharge/powerUsageSinceLast
# Charge) reset spuriously — without an actual charge — including, it turns
# out, exactly at a trip's closing poll (#301, confirmed live on a BEV: SOC
# fell smoothly through the reset, so it wasn't a real charge). When that
# happens the counter-based distance computes as (post-reset value) minus a
# baseline that was JUST rebased to match it in the same poll, i.e. 0 - 0 = 0
# — a valid-looking number, not a missing one, so it would otherwise silently
# report "no trip" even though the odometer clearly moved. If the odometer
# shows a real drive (>= ODOMETER_SANITY_MIN_KM) while the counter says less
# than COUNTER_TRUST_MIN_KM, the counter is discarded for this trip (distance
# AND energy) and the odometer/SOC fallback is used instead.
ODOMETER_SANITY_MIN_KM = 1.0
COUNTER_TRUST_MIN_KM = 0.5

# A trip open longer than this (seconds) is assumed stuck — the power-off poll
# was missed — and is force-closed so it stops blocking new trips. Set well
# beyond any plausible single drive.
MAX_OPEN_TRIP_SECONDS = 24 * 3600

# Below this distance a trip's efficiency is not shown as the headline
# figure (#407, @hoffeck). The odometer moves in whole kilometres on the
# cars seen so far, so a trip's distance can be out by up to a kilometre
# either way: a "1 km" trip is anything from just over 0 to just under 2 km,
# and two 1 km trips on an MG4 came out at 2.7 and 9.43 km/kWh. At 2 km
# (1.2 miles) the worst case is still +/-50 %, at 5 km +/-20 %; 2 km is where
# the reported problem stops, and a higher bar would hide more real trips.
# The figures are still worked out and kept in the *_soc / *_counter
# attributes; only the primary ones are left blank.
MIN_EFFICIENCY_TRIP_KM = 2.0

# Efficiency ratio helpers.
KM_PER_MILE = 1.609344


@dataclass
class TripSnapshot:
    """A single reading taken at a trip boundary.

    Carries both the raw odometer/SOC/fuel (fallback) and the car's own
    cumulative since-last-charge counters, which are the preferred source for
    distance and electric energy — see compute_completed_trip.
    """

    ts: str  # ISO-8601 timestamp string (storage-friendly)
    odometer_km: float
    soc_pct: float | None = None
    fuel_pct: float | None = None
    # Car's cumulative counters since the last charge (reset to ~0 at each
    # charge). Preferred for distance/energy because they're the car's own
    # measurements and don't depend on when the trip snapshot was taken.
    since_charge_km: float | None = None
    since_charge_kwh: float | None = None

    def to_dict(self, *, india=False) -> dict[str, Any]:
        # Optional India metadata stays outside the global dataclass/constructor.
        data = asdict(self)
        metadata = compact_india_provenance(getattr(self, "india_provenance", None)) if india is True else None
        if metadata is not None:
            data["india_provenance"] = metadata
        return data

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None, *, india=False) -> "TripSnapshot | None":
        if not d:
            return None

        def _f(key):
            v = d.get(key)
            return None if v is None else float(v)

        try:
            snapshot = cls(
                ts=d["ts"],
                odometer_km=float(d["odometer_km"]),
                soc_pct=_f("soc_pct"),
                fuel_pct=_f("fuel_pct"),
                since_charge_km=_f("since_charge_km"),
                since_charge_kwh=_f("since_charge_kwh"),
            )
            metadata = compact_india_provenance(d.get("india_provenance")) if india is True else None
            if metadata is not None:
                snapshot.india_provenance = metadata
            return snapshot
        except (KeyError, TypeError, ValueError):
            return None


@dataclass
class ChargeSnapshot:
    """A reading taken at the start or end of a charging session (#262).

    ``pack_energy_kwh`` is the car's own estimate of the energy sitting in the
    pack, derived as ``lastChargeEndingPower - powerUsageSinceLastCharge``
    (both already decimal-corrected, and scaled by the per-model energy
    correction where one applies). That identity holds at both boundaries: at
    the end of a charge the since-charge counter is ~0, so the expression
    collapses to lastChargeEndingPower itself.
    """

    ts: str  # ISO-8601 timestamp string (storage-friendly)
    soc_pct: float | None = None
    pack_energy_kwh: float | None = None
    odometer_km: float | None = None
    range_km: float | None = None  # remaining electric range at the boundary
    # The car's own record of its most recent charge (rvsChargeStatus
    # startTime / endTime, epoch seconds) as it stood at this boundary. HA
    # only sees a session start or end when it polls -- up to a whole
    # interval late at each end -- so this is what gives the real duration.
    record_start: float | None = None
    record_end: float | None = None

    def to_dict(self, *, india=False) -> dict[str, Any]:
        # Optional India metadata stays outside the global dataclass/constructor.
        data = asdict(self)
        metadata = compact_india_provenance(getattr(self, "india_provenance", None)) if india is True else None
        if metadata is not None:
            data["india_provenance"] = metadata
        return data

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None, *, india=False) -> "ChargeSnapshot | None":
        if not d:
            return None

        def _f(key):
            v = d.get(key)
            return None if v is None else float(v)

        try:
            snapshot = cls(
                ts=d["ts"],
                soc_pct=_f("soc_pct"),
                pack_energy_kwh=_f("pack_energy_kwh"),
                odometer_km=_f("odometer_km"),
                range_km=_f("range_km"),
                record_start=_f("record_start"),
                record_end=_f("record_end"),
            )
            metadata = compact_india_provenance(d.get("india_provenance")) if india is True else None
            if metadata is not None:
                snapshot.india_provenance = metadata
            return snapshot
        except (KeyError, TypeError, ValueError):
            return None


# The car's charge record must end no later than this after HA saw the session
# end (clock skew between the car, SAIC and HA).
CAR_RECORD_END_SLACK_S = 600
# ...and can't claim a charge longer than this (a corrupt record).
CAR_RECORD_MAX_DURATION_S = 48 * 3600


def _car_charge_window(start, end):
    """The car's own (start, end) for this session, in epoch seconds, or None.

    Only when it's demonstrably THIS session's record: the record's end
    changed during the session (so it isn't the previous charge's), it ends
    inside HA's observed window, and it's a sane span.
    """
    rec_start = getattr(end, "record_start", None)
    rec_end = getattr(end, "record_end", None)
    if not rec_start or not rec_end or rec_end <= rec_start:
        return None
    if rec_end - rec_start > CAR_RECORD_MAX_DURATION_S:
        return None
    if rec_end == getattr(start, "record_end", None):
        return None  # unchanged since the session began: the previous charge
    try:
        seen_start = datetime.fromisoformat(start.ts).timestamp()
        seen_end = datetime.fromisoformat(end.ts).timestamp()
    except (TypeError, ValueError):
        return None
    if not (seen_start <= rec_end <= seen_end + CAR_RECORD_END_SLACK_S):
        return None
    return rec_start, rec_end


def track_charge_record(tracker, snapshot, *, previous_end=None):
    """Follow the car's charge record across restarts, while a session is open.

    The car restarts its record -- startTime, and its Charging Duration
    counter -- every time charging itself restarts. @HarryFlatter's HS PHEV,
    2 Oct (times BST), charged in three stretches:

        00:36:43 -> 01:37:44     38 s pause
        01:38:22 -> 01:54:45     36 s pause
        01:55:21 -> 02:21:33

    At the end only the last stretch was left in the record, so Last Charge
    showed 26 minutes at 19.8 kW for a charge of 1 h 44 min at about 5 kW.

    While the car is charging, startTime is the start of the stretch now
    running and endTime is where the previous one (or the previous charge)
    stopped -- so startTime is later than endTime. Each poll this keeps the
    earliest such start, and when the start moves on it counts an
    interruption and adds up the pause the car reports (new start - the end
    before it).

    ``previous_end`` is the record's end as it stood on the last reading
    BEFORE charging (when there was one). If the first charging reading
    already shows a different end, a stretch began and ended between those
    two polls and its start was never seen: ``missed_start``.

    Returns ``(tracker, changed)``. ``tracker`` is a plain dict (it is stored)
    or None when the car has given nothing usable yet.
    """
    rec_start = getattr(snapshot, "record_start", None)
    rec_end = getattr(snapshot, "record_end", None)
    if not rec_start:
        return tracker, False
    if rec_end and rec_start <= rec_end:
        # A finished record, not a stretch in progress.
        return tracker, False
    if tracker is None:
        return {
            "first_start": rec_start,
            "last_start": rec_start,
            "paused_s": 0.0,
            "interruptions": 0,
            "missed_start": bool(
                previous_end and rec_end and rec_end != previous_end
            ),
        }, True
    last_start = tracker.get("last_start")
    if not last_start or rec_start <= last_start:
        return tracker, False
    tracker = dict(tracker)
    if rec_end and last_start < rec_end < rec_start:
        tracker["paused_s"] = float(tracker.get("paused_s") or 0.0) + (
            rec_start - rec_end
        )
    else:
        # It restarted, but the end of the stretch before isn't in the
        # record, so how long it paused isn't known.
        tracker["unmeasured_pauses"] = int(tracker.get("unmeasured_pauses") or 0) + 1
    tracker["interruptions"] = int(tracker.get("interruptions") or 0) + 1
    tracker["last_start"] = rec_start
    return tracker, True


def _session_car_window(car_window, tracker):
    """The whole session from the car's records: the final record (``car_window``,
    already checked to be this session's) widened back to the earliest start
    seen while it was open.

    Returns ``(start, end, paused_s, interruptions, missed_start,
    unmeasured_pauses)``: the last is how many of the restarts had a pause of
    unknown length, which ``paused_s`` leaves out and the duration so includes.
    """
    rec_start, rec_end = car_window
    first = tracker.get("first_start") if tracker else None
    if (
        not first
        or first > rec_start
        or rec_end - first > CAR_RECORD_MAX_DURATION_S
    ):
        return rec_start, rec_end, 0.0, 0, False, 0
    paused = float(tracker.get("paused_s") or 0.0)
    interruptions = int(tracker.get("interruptions") or 0)
    unmeasured = int(tracker.get("unmeasured_pauses") or 0)
    if rec_start > (tracker.get("last_start") or rec_start):
        # It restarted once more after the last poll that saw it charging.
        # How long that pause was is not known.
        interruptions += 1
        unmeasured += 1
    if paused < 0 or paused >= rec_end - first:
        paused = 0.0
    return (
        first, rec_end, paused, interruptions,
        bool(tracker.get("missed_start")), unmeasured,
    )


# The longest stretch without a power reading that counts as measured. A
# longer one -- between two readings, or at either end of the charge -- is
# filled in, but counted as filled in (energy_measured_estimated_kWh), so a
# charge that was mostly unseen doesn't count towards Battery Capacity.
# @dni990's ZS EV (#508): readings every half hour until 21:58, then none
# until 06:49 under Quiet Charging, two minutes after the charge ended.
MEASURED_ENERGY_MAX_EDGE_S = 3600

# Battery Capacity (Measured Over Time): the usable capacity worked out from
# each big charge, as measured energy in / % added. Only charges that add at
# least this much count -- on a small one the % rounding swamps it.
CAPACITY_MIN_SOC_ADDED_PCT = 30.0
# ...whose measured energy is mostly measured, not filled in at the ends...
CAPACITY_MAX_ESTIMATED_SHARE = 0.25
# ...from at least this many power readings.
CAPACITY_MIN_SAMPLES = 3
# The sensor shows the average of the last few, to smooth a few percent of
# per-charge noise.
CAPACITY_AVERAGE_OF = 5
# Charges too small to count on their own add up while the car stays where
# it is (#269 thread, an IM6 charging from a socket at ~2 kW, following his
# solar: 30% of ~100 kWh is ~15 hours, and the charge stops whenever the sun
# goes or a pause passes CHARGE_PAUSE_MAX_SECONDS). Only the charging is added
# -- each charge's own energy and % added -- so the battery drain while it sat
# paused doesn't count. The parts are dropped once the car has been driven
# (odometer moved) or the first is older than this.
CAPACITY_COMBINE_MAX_S = 4 * 86400
# Odometer movement that means the car was driven between two charges.
CAPACITY_COMBINE_MAX_KM = 0.5
# Battery Health (Estimated): the reference capacity is the average of this
# many charges, the first ones measured (or the ones around an official
# reading the owner enters).
HEALTH_BASELINE_CHARGES = CAPACITY_AVERAGE_OF


def _add_power_reading(tracker, at, power_kw):
    """One more reading on the running total (``tracker`` is already a copy).

    Energy over a gap longer than MEASURED_ENERGY_MAX_EDGE_S is also added to
    ``gap_estimated_kwh``: a straight line between two readings that far
    apart is a guess, not a measurement.
    """
    gap = at - tracker["last_ts"]
    energy = (tracker["last_kw"] + power_kw) / 2.0 * gap / 3600.0
    tracker["kwh"] += energy
    if gap > MEASURED_ENERGY_MAX_EDGE_S:
        tracker["gap_estimated_kwh"] = (
            float(tracker.get("gap_estimated_kwh") or 0.0) + energy
        )
    tracker["max_gap_s"] = max(float(tracker.get("max_gap_s") or 0.0), gap)
    tracker["last_ts"] = at
    tracker["last_kw"] = float(power_kw)
    tracker["samples"] = int(tracker.get("samples") or 0) + 1
    return tracker


def _settle_held_zero(tracker):
    """Count a zero reading that was being held back (see track_charge_power)."""
    held = tracker.pop("held_zero_ts", None)
    if held is not None and held > tracker["last_ts"]:
        _add_power_reading(tracker, held, 0.0)
    return tracker


def _settle_stopped_zero(tracker, charge_end=None):
    """Deal with a zero reading taken a long time after the last one, once
    the charge had stopped (see track_charge_power).

    When the car says the charge ended between the two readings, the reading
    is left out: measured_charge_energy holds the last power until that end
    and nothing after it. Otherwise it is counted like any other reading --
    a straight line over a long gap, so counted as filled in.
    """
    stopped = tracker.pop("stopped_zero_ts", None)
    if stopped is None or stopped <= tracker["last_ts"]:
        return tracker
    if charge_end and tracker["last_ts"] < charge_end <= stopped:
        tracker["held_to_end"] = True
        return tracker
    return _add_power_reading(tracker, stopped, 0.0)


def track_charge_power(tracker, ts, power_kw, *, charging=False):
    """Add one reading of the pack's charging power to the running total.

    Energy between two readings is the average of the two powers times the
    time between them. How good that is depends entirely on how often the
    car is polled: a reading a minute on a DC charger follows the taper; one
    every half hour on AC is fine while the power is steady and misses
    whatever happened in between.

    ``charging``: the car said it was charging at this reading. A reading of
    exactly zero is then suspect. @hoffeck's MG4 EV Urban (#407, 7 Oct 2026)
    gave one 0.0 kW between 9 kW readings on a half-hour AC charge while the
    battery level kept rising; averaged in like any other reading it took
    about 0.3 kWh off a 3.9 kWh charge, which was the whole of the gap
    between this figure and the one worked out from the battery level. So a
    zero while charging is held back until the next reading: if power is
    flowing again it was a blip and is left out (and counted in
    ``ignored_zero_samples``); if the next reading is zero too, or the charge
    has paused or ended, it was real and is counted.

    A zero reading once the charge has stopped (``charging`` False), more
    than MEASURED_ENERGY_MAX_EDGE_S after a reading with power flowing, is
    held back too. @dni990's ZS EV (#508): 1.9 kW at 21:58, then no reading
    until 06:49 under Quiet Charging, by when the charge had ended (06:47).
    A straight line from 1.9 kW to 0 across those nine hours lost about 8 kWh
    of a 31 kWh charge, and the power was steady until 06:47. So it waits for
    the charge to close: if the car says it ended in between, the power is
    held until then (see _settle_stopped_zero and measured_charge_energy).

    ``tracker`` is a plain dict (it is stored) or None before the first
    reading. A missing or nonsensical power leaves it unchanged.
    """
    if (
        not isinstance(power_kw, (int, float))
        or isinstance(power_kw, bool)
        or power_kw != power_kw  # NaN
        or power_kw < 0
    ):
        return tracker
    try:
        at = datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return tracker
    if tracker is None:
        return {
            "kwh": 0.0,
            "first_ts": at,
            "first_kw": float(power_kw),
            "last_ts": at,
            "last_kw": float(power_kw),
            "samples": 1,
            "max_gap_s": 0.0,
        }
    held = tracker.get("held_zero_ts")
    stopped = tracker.get("stopped_zero_ts")
    if at <= max(tracker["last_ts"], held or 0.0, stopped or 0.0):
        return tracker
    tracker = dict(tracker)
    if stopped is not None:
        # Another reading after it: the charge carried on, so it counts.
        _settle_stopped_zero(tracker)
    elif (
        not charging
        and held is None
        and power_kw == 0
        and tracker["last_kw"] > 0
        and at - tracker["last_ts"] > MEASURED_ENERGY_MAX_EDGE_S
    ):
        tracker["stopped_zero_ts"] = at
        tracker["max_gap_s"] = max(
            float(tracker.get("max_gap_s") or 0.0), at - tracker["last_ts"]
        )
        return tracker
    if held is not None:
        if charging and power_kw > 0:
            # Power either side of it: a blip. Leave it out.
            del tracker["held_zero_ts"]
            tracker["ignored_zero_samples"] = (
                int(tracker.get("ignored_zero_samples") or 0) + 1
            )
        else:
            _settle_held_zero(tracker)
    elif charging and power_kw == 0 and tracker["last_kw"] > 0:
        tracker["held_zero_ts"] = at
        return tracker
    return _add_power_reading(tracker, at, power_kw)


def capacity_sample(charge):
    """The battery's usable capacity as measured on one charge, or None.

    Measured energy into the pack divided by the % it added: 25 kWh for 33%
    is 75.8 kWh. Unlike the range figures this doesn't depend on driving or
    weather, so its trend over months shows battery fade. Only big charges
    whose energy was mostly measured count (see CAPACITY_*).
    """
    if not isinstance(charge, dict):
        return None
    energy = charge.get("energy_measured_kWh")
    added = charge.get("soc_added_pct")
    edges = charge.get("energy_measured_estimated_kWh") or 0.0
    samples = charge.get("energy_measured_samples") or 0
    if not isinstance(energy, (int, float)) or not isinstance(added, (int, float)):
        return None
    if energy <= 0 or added < CAPACITY_MIN_SOC_ADDED_PCT:
        return None
    if samples < CAPACITY_MIN_SAMPLES or edges > energy * CAPACITY_MAX_ESTIMATED_SHARE:
        return None
    if charge.get("energy_measured_unseen_s"):
        # Part of the charge had no reading within an hour of it (#508).
        return None
    capacity = energy / added * 100.0
    if not 5.0 <= capacity <= 250.0:
        return None
    return {
        "at": charge.get("charge_end_ts") or charge.get("end_ts"),
        "capacity_kWh": round(capacity, 1),
        "energy_kWh": round(float(energy), 3),
        "soc_added_pct": round(float(added), 1),
    }


def capacity_part(charge):
    """One finished charge's measurement, for adding up with others in the
    same stay (see CAPACITY_COMBINE_MAX_S), or None if it isn't usable.

    The same checks as capacity_sample, except the 30% and the number of
    readings, which apply to the total. A part that fails them is left out
    entirely -- its energy and its % together -- so the others still count.
    """
    if not isinstance(charge, dict):
        return None
    energy = charge.get("energy_measured_kWh")
    added = charge.get("soc_added_pct")
    edges = charge.get("energy_measured_estimated_kWh") or 0.0
    samples = charge.get("energy_measured_samples") or 0
    if not isinstance(energy, (int, float)) or not isinstance(added, (int, float)):
        return None
    if energy <= 0 or added <= 0 or samples < 2:
        return None
    if edges > energy * CAPACITY_MAX_ESTIMATED_SHARE:
        return None
    if charge.get("energy_measured_unseen_s"):
        return None
    odometer = charge.get("odometer_km")
    return {
        "at": charge.get("charge_end_ts") or charge.get("end_ts"),
        "energy_kWh": float(energy),
        "soc_added_pct": float(added),
        "samples": int(samples),
        "odometer_km": odometer if isinstance(odometer, (int, float)) else None,
    }


def same_stay(parts, part) -> bool:
    """Whether ``part`` follows ``parts`` without the car being driven, and
    within CAPACITY_COMBINE_MAX_S of the first."""
    if not parts or part is None:
        return False
    first, last = parts[0], parts[-1]
    if last.get("odometer_km") is None or part.get("odometer_km") is None:
        return False
    if abs(part["odometer_km"] - last["odometer_km"]) > CAPACITY_COMBINE_MAX_KM:
        return False
    began, now = _instant(first.get("at")), _instant(part.get("at"))
    if began is None or now is None or now < began:
        return False
    return now - began <= CAPACITY_COMBINE_MAX_S


# What happened to the last finished charge, for Battery Capacity (Measured
# Over Time)'s last_charge_result attribute (asked by @mws1 on MGEVs, whose
# 41.8% charge didn't move Battery Health and nothing said why). Translated
# under the sensor's state_attributes.
CAPACITY_COUNTED = "counted"
CAPACITY_ADDING_UP = "adding_up"
CAPACITY_GAP = "gap_over_an_hour"
CAPACITY_ESTIMATED = "mostly_estimated"
CAPACITY_UNDER_MIN = "under_30_pct"
CAPACITY_FEW_READINGS = "too_few_readings"
CAPACITY_NOT_MEASURED = "not_measured"
CAPACITY_OUT_OF_RANGE = "out_of_range"
CAPACITY_RESULTS = (
    CAPACITY_COUNTED,
    CAPACITY_ADDING_UP,
    CAPACITY_GAP,
    CAPACITY_ESTIMATED,
    CAPACITY_UNDER_MIN,
    CAPACITY_FEW_READINGS,
    CAPACITY_NOT_MEASURED,
    CAPACITY_OUT_OF_RANGE,
)


def capacity_left_out(charge):
    """Why a finished charge can't count on its own, or None if it can.

    The same checks as capacity_sample, in the order an owner can act on:
    nothing measured, more than an hour without a reading (#508), mostly
    estimated, under 30%, too few readings, an impossible figure.
    """
    if not isinstance(charge, dict):
        return CAPACITY_NOT_MEASURED
    energy = charge.get("energy_measured_kWh")
    added = charge.get("soc_added_pct")
    edges = charge.get("energy_measured_estimated_kWh") or 0.0
    samples = charge.get("energy_measured_samples") or 0
    if not isinstance(energy, (int, float)) or not isinstance(added, (int, float)):
        return CAPACITY_NOT_MEASURED
    if energy <= 0 or added <= 0:
        return CAPACITY_NOT_MEASURED
    if charge.get("energy_measured_unseen_s"):
        return CAPACITY_GAP
    if edges > energy * CAPACITY_MAX_ESTIMATED_SHARE:
        return CAPACITY_ESTIMATED
    if added < CAPACITY_MIN_SOC_ADDED_PCT:
        return CAPACITY_UNDER_MIN
    if samples < CAPACITY_MIN_SAMPLES:
        return CAPACITY_FEW_READINGS
    if not 5.0 <= energy / added * 100.0 <= 250.0:
        return CAPACITY_OUT_OF_RANGE
    return None


# Last Charge Energy (Measured): where each charge's figure came from, and
# why one couldn't be measured. The charge is unknown rather than too low,
# so the Spritmonitor integration sends nothing for it.
MEASURED_FROM_CHARGER_INPUT = "charger_input"
MEASURED_FROM_BATTERY = "battery"
MEASURED_GAP = "gap_over_an_hour"
MEASURED_ESTIMATED = "mostly_estimated"
MEASURED_NONE = "not_measured"
# A charge with no power readings that added less than this (%) is a blip
# (a 37-second "charge" at 76.7 %, James's MGS6, 4 Dec), not a charge that
# went unmeasured.
MEASURED_IGNORE_BELOW_PCT = 1.0


def measured_charge_figure(charge):
    """One charge's measured energy: (kWh, source, None), or (None, None,
    reason) when it couldn't be measured, or (None, None, None) for a blip.

    The charger's AC input (wall side, the nearer to what a wallbox meter or
    a public charger counts: within about 3 % of James's Ohme, 10 Dec) where
    the car reported it, otherwise the battery's (about 10 % lower on AC: what
    the on-board charger loses). Never the battery % x capacity estimate. A
    charge more than an hour from a reading, or with more than a quarter of
    its energy filled in, isn't measured (the same rules as Battery Capacity).
    """
    if not isinstance(charge, dict):
        return None, None, None
    for prefix, source in (
        ("energy_input_measured_", MEASURED_FROM_CHARGER_INPUT),
        ("energy_measured_", MEASURED_FROM_BATTERY),
    ):
        energy = charge.get(prefix + "kWh")
        if not isinstance(energy, (int, float)) or isinstance(energy, bool) or energy <= 0:
            continue
        if charge.get(prefix + "unseen_s"):
            return None, None, MEASURED_GAP
        edges = charge.get(prefix + "estimated_kWh") or 0.0
        if edges > energy * CAPACITY_MAX_ESTIMATED_SHARE:
            return None, None, MEASURED_ESTIMATED
        return round(float(energy), 3), source, None
    added = charge.get("soc_added_pct")
    if isinstance(added, (int, float)) and added < MEASURED_IGNORE_BELOW_PCT:
        return None, None, None
    return None, None, MEASURED_NONE


def combined_capacity_sample(parts):
    """A capacity sample from several charges in one stay, or None while they
    add up to less than CAPACITY_MIN_SOC_ADDED_PCT."""
    if not parts:
        return None
    energy = sum(p["energy_kWh"] for p in parts)
    added = sum(p["soc_added_pct"] for p in parts)
    readings = sum(p["samples"] for p in parts)
    if added < CAPACITY_MIN_SOC_ADDED_PCT or readings < CAPACITY_MIN_SAMPLES:
        return None
    capacity = energy / added * 100.0
    if not 5.0 <= capacity <= 250.0:
        return None
    return {
        "at": parts[-1].get("at"),
        "capacity_kWh": round(capacity, 1),
        "energy_kWh": round(energy, 3),
        "soc_added_pct": round(added, 1),
        "charges": len(parts),
    }


def _instant(value):
    """A moment written as text, as epoch seconds; None if it isn't one.

    A time with no zone is taken as UTC, which is how they are stored.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return round(moment.timestamp())


def _at_or_before(moment, reference):
    """True when ``moment`` (epoch seconds) is at or before ``reference``
    (text), or when ``reference`` can't be read (so a reference that may
    include the moment is treated as including it)."""
    ref = _instant(reference)
    return ref is None or moment <= ref


def measured_capacity(samples):
    """Average of the last CAPACITY_AVERAGE_OF capacity samples, or None."""
    recent = [s for s in (samples or []) if isinstance(s, dict)][-CAPACITY_AVERAGE_OF:]
    if not recent:
        return None
    return round(sum(s["capacity_kWh"] for s in recent) / len(recent), 1)


def battery_health(samples, baseline, official):
    """Battery Health (Estimated): the battery's capacity now as a % of a
    reference, worked out from the integration's own measurements.

    Asked for by James (2 Nov 2026) after an IM6 owner's Battery Capacity
    (Measured Over Time) read 101-103% of the usable figure the integration
    holds for his car: that % compares two figures counted differently (energy
    lost as heat inside the battery counts as going in; the car's 0-100% isn't
    exactly its quoted kWh), so it isn't a health figure. Comparing the car
    with itself, measured the same way each time, cancels those out.

    - ``baseline``: {capacity_kWh, ...}, the average of the first
      HEALTH_BASELINE_CHARGES charges measured -- 100%.
    - ``official``: {pct, capacity_kWh, ...}, an official health % the owner
      entered, and the measured average when it was entered. Wins over the
      baseline. Until that average exists the official % itself is shown.

    Never above 100%: per-charge noise can put today's average a little over
    the reference, and a battery doesn't grow. Whole numbers only, as it is an
    estimate. Returns {value, source, reference_kWh, reference_pct, current_kWh}
    or None when there's nothing to go on yet.
    """
    current = measured_capacity(samples)
    if isinstance(official, dict) and official.get("pct"):
        pct = float(official["pct"])
        anchor = official.get("capacity_kWh")
        value = pct * current / float(anchor) if anchor and current else pct
        return {
            "value": int(round(min(100.0, value))),
            "source": "official",
            "reference_kWh": anchor,
            "reference_pct": pct,
            "current_kWh": current,
        }
    if isinstance(baseline, dict) and baseline.get("capacity_kWh") and current:
        value = 100.0 * current / float(baseline["capacity_kWh"])
        return {
            "value": int(round(min(100.0, value))),
            "source": "measured",
            "reference_kWh": baseline["capacity_kWh"],
            "reference_pct": 100.0,
            "current_kWh": current,
        }
    return None


def measured_charge_energy(tracker, *, charge_start=None, charge_end=None):
    """Energy into the pack from the power readings taken during a charge.

    Suggested by @hoffeck (#407): Last Charge Energy is the SOC change times
    the pack size, which is a calculation; pack voltage times current, added
    up over the charge, is a measurement.

    The readings only cover first reading to last. The two ends are filled in
    from the car's own start and end times (epoch seconds), taking the power
    to have been what the nearest reading saw -- on his DC charge the first
    reading came about two minutes in, by which time the battery had gained
    3.8 %. What was filled in is reported separately so it can be judged,
    together with any gap of more than MEASURED_ENERGY_MAX_EDGE_S between
    readings.

    An end longer than that is not filled in -- one reading says too little
    about hours either side of it -- but how long it was is reported
    (``energy_measured_unseen_s``), and such a charge doesn't count towards
    Battery Capacity. The exception is a charge whose last reading came long
    before the end, followed by a zero reading once it had ended (see
    _settle_stopped_zero): the power is held until the car's end time. Until
    2.0.0-beta05 a long end was simply left out and a long gap counted as
    measured, so a mostly unseen charge could count, far too low (#508).

    Returns the keys to add to the charge, or None when there were fewer than
    two readings. ``energy_measured_ignored_zero_samples`` is only there when
    a zero reading was left out (see track_charge_power).
    """
    if tracker and tracker.get("held_zero_ts") is not None:
        # The charge ended on a zero reading: nothing followed to show it was
        # a blip, so it counts.
        tracker = _settle_held_zero(dict(tracker))
    if tracker and tracker.get("stopped_zero_ts") is not None:
        tracker = _settle_stopped_zero(dict(tracker), charge_end)
    if not tracker or int(tracker.get("samples") or 0) < 2:
        return None
    measured = float(tracker.get("kwh") or 0.0)
    ends = 0.0
    unseen = 0.0
    lead = (tracker["first_ts"] - charge_start) if charge_start else 0
    if 0 < lead <= MEASURED_ENERGY_MAX_EDGE_S:
        ends += tracker["first_kw"] * lead / 3600.0
    elif lead > MEASURED_ENERGY_MAX_EDGE_S:
        unseen += lead
    tail = (charge_end - tracker["last_ts"]) if charge_end else 0
    if 0 < tail and (tail <= MEASURED_ENERGY_MAX_EDGE_S or tracker.get("held_to_end")):
        ends += tracker["last_kw"] * tail / 3600.0
    elif tail > MEASURED_ENERGY_MAX_EDGE_S:
        unseen += tail
    total = measured + ends
    # Filled in: both ends, and any long gap already inside ``measured``.
    edges = ends + float(tracker.get("gap_estimated_kwh") or 0.0)
    if total <= 0:
        return None
    result = {
        "energy_measured_kWh": round(total, 3),
        "energy_measured_estimated_kWh": round(edges, 3),
        "energy_measured_samples": int(tracker["samples"]),
        "energy_measured_max_gap_s": int(round(tracker.get("max_gap_s") or 0)),
    }
    ignored = int(tracker.get("ignored_zero_samples") or 0)
    if ignored:
        result["energy_measured_ignored_zero_samples"] = ignored
    if unseen:
        result["energy_measured_unseen_s"] = int(round(unseen))
    return result


def charge_session_progress(start, snapshot, tracker, *, charging, stretch_s=None):
    """How long the open charge has spent charging, as of ``snapshot``.

    The figure Last Charge reports when the charge ends, worked out while it
    is still going: the stretches already finished, plus the one now running,
    with the pauses left out. It moves when the car is polled, not in between.

    @HarryFlatter's HS PHEV, 4 Oct 2026 (times BST), charged in four stretches
    with three pauses of under a minute. The car's own Charging Duration
    counter restarts with each stretch, so the readings HA took of it were
    11 s, 403 s, 1085 s, 21 s, 261 s and 0 -- nothing that adds up to the
    1 h 43 min 5 s the car spent charging:

        reading   counter   stretches before it   so far
        00:32:13     11 s                    0      11 s
        01:02:57    403 s               1413 s    1816 s
        01:14:18   1085 s               1413 s    2498 s
        01:45:04     21 s               4270 s    4291 s
        02:15:51    261 s               5829 s    6090 s
        (ended)                                   6185 s

    ``start`` is the session's opening snapshot, ``tracker`` the car's record
    as followed by track_charge_record (already updated with this reading).

    ``charging``: a stretch is running now. Its length so far is the car's own
    counter (``stretch_s``, seconds) when that is believable, so that this
    figure is the finished stretches plus what Charging Duration shows; and
    otherwise the time since the stretch started. Not charging means the
    reading landed in a pause, and the car's record then ends where the last
    stretch stopped.

    Returns a dict (it is stored), or None when this reading says nothing new
    (the previous figure then stands).
    """
    if snapshot is None:
        return None
    try:
        seen = datetime.fromisoformat(snapshot.ts).timestamp()
    except (AttributeError, TypeError, ValueError):
        return None
    first = tracker.get("first_start") if tracker else None
    if not first:
        # The car gives no record of its own (or none yet): all there is to go
        # on is when HA's readings were taken, as at the end of the charge.
        elapsed = _duration_seconds(getattr(start, "ts", None), snapshot.ts)
        if elapsed is None:
            return None
        return {
            "duration_s": elapsed,
            "duration_source": "polls",
            "interruptions": 0,
            "paused_s": 0,
            "as_of": snapshot.ts,
        }

    last = tracker.get("last_start") or first
    paused = float(tracker.get("paused_s") or 0.0)
    interruptions = int(tracker.get("interruptions") or 0)
    unmeasured = int(tracker.get("unmeasured_pauses") or 0)
    if paused < 0:
        paused = 0.0
    if charging:
        since_start = max(0.0, seen - last)
        running = since_start
        if (
            isinstance(stretch_s, (int, float))
            and not isinstance(stretch_s, bool)
            and 0 <= stretch_s <= since_start + CAR_RECORD_END_SLACK_S
        ):
            running = float(stretch_s)
        duration = (last - first - paused) + running
    else:
        rec_start = getattr(snapshot, "record_start", None)
        rec_end = getattr(snapshot, "record_end", None)
        if not rec_start or not rec_end or rec_end < rec_start or rec_start < last:
            # The car has not written the stopped stretch's end yet.
            return None
        if rec_start > last:
            # It restarted, and stopped again, since the last reading. How
            # long that pause was is not known.
            interruptions += 1
            unmeasured += 1
        duration = rec_end - first - paused
    if duration < 0 or duration > CAR_RECORD_MAX_DURATION_S:
        return None
    progress = {
        "duration_s": int(duration),
        "duration_source": "car_partial" if tracker.get("missed_start") else "car",
        "interruptions": interruptions,
        "paused_s": int(round(paused)),
        "charge_start_ts": datetime.fromtimestamp(first, timezone.utc).isoformat(),
        "as_of": snapshot.ts,
    }
    if unmeasured:
        progress["unmeasured_pauses"] = unmeasured
    return progress


def _duration_seconds(start_ts: str, end_ts: str) -> int | None:
    try:
        start = datetime.fromisoformat(start_ts)
        end = datetime.fromisoformat(end_ts)
    except (TypeError, ValueError):
        return None
    delta = (end - start).total_seconds()
    if delta < 0:
        return None
    return int(delta)


def charge_end_from_stopped(
    stopped: "ChargeSnapshot | None", current: "ChargeSnapshot | None"
) -> "ChargeSnapshot | None":
    """The reading a charge should be closed against, when the charging data
    came back long after the charge ended.

    @HarryFlatter's HS PHEV, 14-15 Oct 2026: the charge ended at 04:03 on
    the 14th; the charging request then failed (return code 4) until 01:11
    on the 15th, while the car's status kept answering, at 04:08 with 100%.
    The charge could only be closed when the charging data came back, by
    which time the car had been driven, and it was recorded as 6.1% to
    91.8% (19.9 kWh) instead of 6.1% to 100% (about 21.8 kWh).

    ``stopped`` is the first status-only reading that said the car had
    stopped charging (see TripStatsManager.note_charge_stopped). When the
    battery has dropped or the car has moved since, the charge ends there:
    its battery level, odometer and range, with the car's own charge record
    from ``current`` -- which has the real end time -- if that record ended
    by then.
    """
    if stopped is None or current is None:
        return current
    dropped = (
        stopped.soc_pct is not None
        and current.soc_pct is not None
        and current.soc_pct < stopped.soc_pct
    )
    moved = (
        stopped.odometer_km is not None
        and current.odometer_km is not None
        and current.odometer_km > stopped.odometer_km + 0.5
    )
    if not (dropped or moved):
        return current
    try:
        stopped_epoch = datetime.fromisoformat(stopped.ts).timestamp()
    except (TypeError, ValueError):
        stopped_epoch = None
    keep_record = (
        current.record_end is not None
        and stopped_epoch is not None
        and current.record_end <= stopped_epoch + STOPPED_RECORD_MARGIN_S
    )
    selected = replace(
        current,
        ts=stopped.ts,
        soc_pct=stopped.soc_pct,
        # The status has no pack-energy figure; the one now is after the drive.
        pack_energy_kwh=stopped.pack_energy_kwh,
        odometer_km=(
            stopped.odometer_km
            if stopped.odometer_km is not None
            else current.odometer_km
        ),
        range_km=stopped.range_km,
        record_start=current.record_start if keep_record else None,
        record_end=current.record_end if keep_record else None,
    )
    current_origins = compact_india_provenance(getattr(current, "india_provenance", None))
    stopped_origins = compact_india_provenance(getattr(stopped, "india_provenance", None))
    if current_origins is not None or stopped_origins is not None:
        current_origins = current_origins or {}
        stopped_origins = stopped_origins or {}
        unknown = {"source": "unknown"}
        origins = dict(current_origins)
        origins["ts"] = stopped_origins.get(
            "ts", {"source": "snapshot", "field": "ts", "value": stopped.ts}
        )
        for field in ("soc_pct", "pack_energy_kwh", "range_km"):
            origins[field] = stopped_origins.get(field, unknown)
        origins["odometer_km"] = (
            stopped_origins if stopped.odometer_km is not None else current_origins
        ).get("odometer_km", unknown)
        for field in ("record_start", "record_end"):
            origin = current_origins.get(field, unknown)
            origins[field] = origin if keep_record else {
                "source": "filtered", "operation": "record did not end by stopped reading",
                "input": origin,
            }
        selected.india_provenance = compact_india_provenance(origins)
    return selected


# The since-charge distance counter reads in tenths of a km; it can move this
# much between readings without the car having been driven.
PARKED_COUNTER_SLACK_KM = 0.1


def _counter_delta(current, baseline_value):
    """Delta of a cumulative since-charge counter against the last-close
    baseline. If it went backwards, the counter reset (a charge happened since
    the last close), so the current value IS the delta. Returns None if the
    current value is unavailable.
    """
    if current is None:
        return None
    if baseline_value is None or current < baseline_value:
        return round(current, 3)
    return round(current - baseline_value, 3)


def _overlaps(charge, start_ts, end_ts):
    """True if a completed charge session's window intersects [start_ts, end_ts].

    ``charge`` is a trip_stats manager's ``last_charge`` dict (or None) — the
    same record ``compute_charge_session`` produces, carrying ``start_ts``/
    ``end_ts`` as ISO-8601 strings, which sort correctly as plain strings.
    Returns False on anything malformed rather than raising, since this is
    only ever used to decide whether to trust a heuristic, never something
    load-bearing enough to justify an exception mid-trip-close.
    """
    if not charge:
        return False
    charge_start = charge.get("start_ts")
    charge_end = charge.get("end_ts")
    if not charge_start or not charge_end:
        return False
    return charge_start <= end_ts and charge_end >= start_ts


def _efficiency_block(distance_km, distance_mi, energy_kwh):
    """The 5-key energy/efficiency block for one (distance, energy) pairing.
    Shared by the primary, _counter, and _soc figures so all three stay
    consistent. Returns all-None when either input is missing/non-positive.
    """
    if (
        energy_kwh is None
        or energy_kwh <= 0
        or distance_km is None
        or distance_km <= 0
    ):
        return {
            "energy_kWh": None,
            "efficiency_km_per_kWh": None,
            "efficiency_mi_per_kWh": None,
            "consumption_kWh_per_100km": None,
            "consumption_kWh_per_100mi": None,
        }
    distance_mi = distance_mi if distance_mi is not None else distance_km / KM_PER_MILE
    return {
        "energy_kWh": round(energy_kwh, 3),
        "efficiency_km_per_kWh": round(distance_km / energy_kwh, 2),
        "efficiency_mi_per_kWh": round(distance_mi / energy_kwh, 2),
        "consumption_kWh_per_100km": round(energy_kwh / distance_km * 100.0, 2),
        "consumption_kWh_per_100mi": round(energy_kwh / distance_mi * 100.0, 2),
    }


def compute_completed_trip(
    start: TripSnapshot,
    end: TripSnapshot,
    *,
    baseline: dict[str, Any] | None = None,
    capacity_kwh: float | None,
    tank_litres: float | None,
    is_electric: bool,
    is_combustion: bool,
    retrospective: bool = False,
    last_charge: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Compute a completed-trip dict for the drive ending at ``end``.

    Distance and electric energy come from the car's own cumulative counters
    (``mileageSinceLastCharge`` / ``powerUsageSinceLastCharge``) diffed against
    ``baseline`` — the counter values at the previous trip's close (or ~0 after
    a charge). This is the car's own measurement and, crucially, doesn't depend
    on when the trip's *open* snapshot was taken, so a late/fragmented open no
    longer skews the numbers. Falls back to the odometer delta (and SOC×capacity
    for energy) when the counters aren't available (e.g. non-charging models, or
    a charging-endpoint dropout).

    ``retrospective=True`` marks a trip reconstructed after the fact — one that
    was never observed live (the car wasn't polled while powered) or an open
    trip force-closed as stale. Such trips span an unknown window that may
    include a charge, so the since-charge counters can't be trusted: distance
    comes from the odometer and energy from the SOC change only. The trip is
    flagged ``retrospective: True`` / ``timing: approximate`` so it's
    distinguishable, and its timestamps bound the gap rather than the drive.

    Beyond the primary (unprefixed) distance/energy/efficiency figures — which
    keep picking counter-preferred-with-odometer/SOC-fallback exactly as
    before, for backward compatibility — this also exposes the counter-only
    and odometer+SOC-only figures independently as ``*_counter`` / ``*_soc``
    (energy) and ``distance_*_counter`` / ``distance_*_odometer`` (distance)
    attributes, so both can be compared directly (#301: some cars' counters
    appear to over-report energy even when not obviously reset). The counter
    figures are raw/unfiltered here — shown even when ``counter_reset_detected``
    discarded them from the primary selection, since a bogus counter reading is
    itself useful to see.

    Returns ``None`` when no plausible distance can be established. Individual
    electric/fuel figures are ``None`` when their inputs are missing.
    """
    if start is None or end is None:
        return None

    base_km = baseline.get("since_charge_km") if baseline else None
    base_kwh = baseline.get("since_charge_kwh") if baseline else None

    # Odometer delta is always computable and never resets mid-trip — used as
    # the fallback distance, the odometer-side of the *_soc figures, and the
    # sanity check against the counter below.
    odometer_delta_km = round(end.odometer_km - start.odometer_km, 2)
    odometer_delta_mi = odometer_delta_km / KM_PER_MILE

    # Raw counter-derived distance/energy — unfiltered by the reset sanity
    # check, so the *_counter attributes show what the counter actually said
    # even when it's discarded from the primary figures below.
    raw_counter_km = None if retrospective else _counter_delta(end.since_charge_km, base_km)
    raw_counter_kwh = (
        None
        if retrospective or not is_electric
        else _counter_delta(end.since_charge_kwh, base_kwh)
    )
    # The energy counter keeps counting while the car is parked (12 V top-ups,
    # battery management, climate), so measured from the end of the previous
    # trip it took in the whole time parked as well. A MG IM6, Oct 2026: a
    # short drive after 18 hours parked read 35 kWh/100km. Since 1.4.0-beta13
    # a trip's energy runs from its own start -- when the car hadn't moved
    # before the start reading, which is the usual case. If it had (the
    # reading came late), the start of the drive is in that gap too, so the
    # old figure stands and ``energy_includes_parked`` says so.
    parked_before_kwh = None
    energy_includes_parked = False
    if (
        raw_counter_kwh is not None
        and start.since_charge_kwh is not None
        and start.since_charge_km is not None
        and end.since_charge_kwh is not None
        and end.since_charge_kwh >= start.since_charge_kwh
    ):
        reset_since_baseline = base_km is None or start.since_charge_km < base_km
        not_moved = (
            reset_since_baseline
            or start.since_charge_km - base_km <= PARKED_COUNTER_SLACK_KM
        )
        if not_moved:
            drive_kwh = round(end.since_charge_kwh - start.since_charge_kwh, 3)
            parked_before_kwh = round(max(0.0, raw_counter_kwh - drive_kwh), 3)
            raw_counter_kwh = drive_kwh
        else:
            energy_includes_parked = True

    # SOC-derived energy, computed independently whenever SOC data allows it —
    # not just as a fallback for when the counter is missing. Paired with the
    # odometer distance (not the counter distance) for the *_soc figures, so
    # it's a fully self-consistent "odometer + SOC only" view.
    soc_used_pct = None
    soc_energy_kwh = None
    charged_during_park = False
    if is_electric and start.soc_pct is not None and end.soc_pct is not None:
        soc_delta = round(start.soc_pct - end.soc_pct, 1)
        # A rise here is not on its own evidence of an external charge — a
        # PHEV/HEV's engine or regen can legitimately raise SOC net across a
        # trip with nothing plugged in at all (#354's mistake, one code path
        # over: any SOC rise treated as proof of an outside event). The
        # positive check available here is the manager's own charge-session
        # tracking: if a completed charge's window actually overlaps this
        # trip, that is real evidence, not an inference from SOC alone.
        #
        # Without that evidence, a negative soc_used_pct is left as a
        # genuine net gain rather than hidden — _efficiency_block already
        # returns all-None below when energy is zero or negative, so the
        # (meaningless) efficiency figures blank themselves out on their
        # own; the raw SOC/energy delta stays visible rather than the whole
        # block vanishing along with a misleading "charged" flag.
        if soc_delta < 0 and _overlaps(last_charge, start.ts, end.ts):
            charged_during_park = True
        else:
            soc_used_pct = soc_delta
            if capacity_kwh:
                soc_energy_kwh = round(soc_delta / 100.0 * capacity_kwh, 3)

    # ── Distance: prefer the since-charge counter, else the odometer delta ────
    # Retrospective trips always use the odometer (the counter may have reset in
    # the unobserved gap).
    counter_km = raw_counter_km

    # Sanity check: if the odometer shows a real drive but the counter says
    # (near) nothing, the counter reset mid-trip without an actual charge — a
    # known SAIC data-quality quirk, not tied to any one model. Trusting a
    # bogus ~0 counter value here would silently drop the whole trip (0 looks
    # like valid data, not "missing"), so discard the counter for BOTH distance
    # and energy and fall back to the odometer/SOC path instead. (This only
    # affects the primary figures — the raw *_counter attributes still show it.)
    counter_reset_detected = (
        counter_km is not None
        and odometer_delta_km >= ODOMETER_SANITY_MIN_KM
        and counter_km < COUNTER_TRUST_MIN_KM
    )
    if counter_reset_detected:
        counter_km = None

    distance_km = counter_km
    if distance_km is None:
        distance_km = odometer_delta_km
    if distance_km <= 0 or distance_km > MAX_PLAUSIBLE_TRIP_KM:
        return None

    distance_mi = distance_km / KM_PER_MILE
    trip: dict[str, Any] = {
        "distance_km": round(distance_km, 2),
        "distance_mi": round(distance_mi, 2),
        # Always available regardless of which source is primary — lets any
        # trip's distance be checked against the other source directly.
        "distance_km_counter": round(raw_counter_km, 2) if raw_counter_km is not None else None,
        "distance_mi_counter": (
            round(raw_counter_km / KM_PER_MILE, 2) if raw_counter_km is not None else None
        ),
        "distance_km_odometer": odometer_delta_km,
        "distance_mi_odometer": round(odometer_delta_mi, 2),
        "start_ts": start.ts,
        "end_ts": end.ts,
        "duration_s": _duration_seconds(start.ts, end.ts),
        # Electric
        "soc_used_pct": None,
        "energy_kWh": None,
        "efficiency_km_per_kWh": None,
        "efficiency_mi_per_kWh": None,
        "consumption_kWh_per_100km": None,
        "consumption_kWh_per_100mi": None,
        "charged_during_park": False,
        # Fuel
        "fuel_used_pct": None,
        "fuel_used_litres": None,
        "fuel_consumption_L_per_100km": None,
        "fuel_economy_mpg_uk": None,
        "fuel_economy_mpg_us": None,
        "refuel_detected": False,
    }
    if parked_before_kwh is not None:
        trip["parked_before_kWh"] = parked_before_kwh
    if energy_includes_parked:
        trip["energy_includes_parked"] = True
    if counter_reset_detected:
        # Distance came from the odometer (see above) because the since-charge
        # counter reset mid-trip without an actual charge; the counter's energy
        # figure is equally untrustworthy for this trip, so force the SOC
        # fallback below rather than trusting a near-zero counter value.
        trip["counter_reset_detected"] = True

    # ── Electric energy (BEV/PHEV) ───────────────────────────────────────────
    if is_electric:
        trip["charged_during_park"] = charged_during_park
        trip["soc_used_pct"] = soc_used_pct

        # Primary (unprefixed): counter-preferred, SOC-fallback — unchanged
        # behaviour from before this attribute expansion.
        primary_energy = None if retrospective or counter_reset_detected else raw_counter_kwh
        if primary_energy is None:
            primary_energy = soc_energy_kwh
        trip.update(_efficiency_block(distance_km, distance_mi, primary_energy))

        # Counter-only view: counter distance + counter energy, both raw/
        # unfiltered — a fully self-consistent "trust the counter" figure.
        for key, value in _efficiency_block(
            raw_counter_km, None, raw_counter_kwh
        ).items():
            trip[f"{key}_counter"] = value

        # Odometer+SOC-only view: odometer distance + SOC energy — a fully
        # self-consistent "trust SOC" figure, computed independently of
        # whether the counter was available or trusted for this trip.
        for key, value in _efficiency_block(
            odometer_delta_km, odometer_delta_mi, soc_energy_kwh
        ).items():
            trip[f"{key}_soc"] = value

        if distance_km < MIN_EFFICIENCY_TRIP_KM:
            # Too short for the ratio to mean anything (see the constant).
            # Distance, SOC used and energy stay; so do the *_soc/_counter
            # figures above, for anyone who wants them anyway.
            trip["short_trip"] = True
            for key in (
                "efficiency_km_per_kWh",
                "efficiency_mi_per_kWh",
                "consumption_kWh_per_100km",
                "consumption_kWh_per_100mi",
            ):
                trip[key] = None

    # ── Fuel (ICE/HEV/PHEV) ──────────────────────────────────────────────────
    if is_combustion and tank_litres:
        # Surfaced so an owner can see which tank size is in use without
        # digging through options -- tank sizes are market-split for the same
        # model, so "is it using mine?" is a reasonable question (#354). It's
        # the setting, not a figure worked out from this trip, so it's there
        # on every trip: until 2.0.0-beta10 it went with the litres, and was
        # missing on a refuel trip (@HarryFlatter, #516) or a slosh trip.
        trip["fuel_tank_litres"] = tank_litres
    if is_combustion and start.fuel_pct is not None and end.fuel_pct is not None:
        fuel_used = round(start.fuel_pct - end.fuel_pct, 1)
        # A rise means the level went UP across the trip. How far up decides
        # what it was (#354): @HarryFlatter refuelled ~100 yards into a drive,
        # and because his car keeps one trip open across a short stop, the
        # whole refuel landed inside the trip -- producing "fuel used: -48%"
        # for 4.35 miles of driving. Technically correct, and useless: the
        # figure is dominated by the refuel, not by anything he burned.
        #
        # There is no refuel-session tracking to appeal to, unlike the SOC
        # case above which has real charge sessions -- so this is a magnitude
        # judgement, not evidence. Past the threshold the reading cannot be
        # sender noise and the figures are omitted rather than shown wrong,
        # matching how a confirmed charge already suppresses the electric
        # figures. Below it, a small rise IS most likely noise, so the raw
        # number is still reported honestly rather than being flagged as a
        # refuel that probably never happened.
        if -fuel_used >= REFUEL_MIN_RISE_PCT:
            # Named refuel_detected, not refuelled_during_park (its name until
            # 1.2.9-beta6): nothing here examines whether the car was parked.
            # It compares the fuel level at the start of the trip against the
            # end, so on a car that holds one trip open across a short stop
            # the "park" was never part of the test.
            trip["refuel_detected"] = True
        elif fuel_used < 0:
            trip["fuel_used_pct"] = fuel_used
        else:
            trip["fuel_used_pct"] = fuel_used
            if tank_litres:
                litres = round(fuel_used / 100.0 * tank_litres, 2)
                trip["fuel_used_litres"] = litres
                if litres > 0:
                    l_per_100km = round(litres / distance_km * 100.0, 2)
                    trip["fuel_consumption_L_per_100km"] = l_per_100km
                    if l_per_100km > 0:
                        # HA has no fuel-consumption device class, so provide
                        # mpg here for imperial users (both gallon definitions).
                        trip["fuel_economy_mpg_uk"] = round(282.481 / l_per_100km, 1)
                        trip["fuel_economy_mpg_us"] = round(235.215 / l_per_100km, 1)

    if retrospective:
        # Reconstructed after the fact: distance is sound but the drive happened
        # somewhere in the gap, so timestamps bound the gap (duration overstated)
        # and multiple short hops may be merged into one.
        trip["retrospective"] = True
        trip["timing"] = "approximate"

    if getattr(start, "india_provenance", None) is not None or getattr(end, "india_provenance", None) is not None:
        trip["india_provenance"] = {
            "start": getattr(start, "india_provenance", None),
            "end": getattr(end, "india_provenance", None),
            "baseline": (baseline or {}).get("india_provenance"),
            "calculations": {
                "distance_km": {
                    "operation": "counter_delta" if counter_km is not None else "odometer_delta",
                    "inputs": (["end.since_charge_km", "baseline.since_charge_km"] if counter_km is not None
                               else ["end.odometer_km", "start.odometer_km"]),
                },
                "energy_kWh": {
                    "operation": "counter_delta" if not retrospective and not counter_reset_detected and raw_counter_kwh is not None else "soc_capacity",
                    "inputs": (["end.since_charge_kwh", "start.since_charge_kwh" if parked_before_kwh is not None else "baseline.since_charge_kwh"]
                               if not retrospective and not counter_reset_detected and raw_counter_kwh is not None
                               else ["start.soc_pct", "end.soc_pct", "end.capacity_kwh"]),
                },
                "energy_counter": ("end.since_charge_kwh - start.since_charge_kwh" if parked_before_kwh is not None
                                   else "counter_delta(end.since_charge_kwh, baseline.since_charge_kwh); current value after counter reset or missing baseline"),
                "soc_used_pct": "start.soc_pct - end.soc_pct",
                "energy_soc": "soc_used_pct / 100 * end.capacity_kwh",
                "efficiency": "selected distance / selected energy; _counter and _soc use their respective inputs",
                "fuel": "(start.fuel_pct - end.fuel_pct) / 100 * end.tank_litres",
            },
        }
    return _compact_india_record(trip, "trip")


def compute_since_charge_efficiency(
    distance_km: float | None, energy_kwh: float | None
) -> dict[str, Any] | None:
    """Efficiency from the API's own since-last-charge distance and energy.

    Needs no persistence — both inputs come straight from the charging
    endpoint (``mileageSinceLastCharge`` / ``powerUsageSinceLastCharge``).
    """
    if not distance_km or not energy_kwh or distance_km <= 0 or energy_kwh <= 0:
        return None
    distance_mi = distance_km / KM_PER_MILE
    return {
        "distance_km": round(distance_km, 2),
        "distance_mi": round(distance_mi, 2),
        "energy_kWh": round(energy_kwh, 3),
        "efficiency_km_per_kWh": round(distance_km / energy_kwh, 2),
        "efficiency_mi_per_kWh": round(distance_mi / energy_kwh, 2),
        "consumption_kWh_per_100km": round(energy_kwh / distance_km * 100.0, 2),
        "consumption_kWh_per_100mi": round(energy_kwh / distance_mi * 100.0, 2),
    }


# The car's since-charge distance counter has to drop by more than this to
# count as a charge between trips (it reads in tenths of a km).
SINCE_CHARGE_DROP_KM = 0.05


def add_trip_to_driving_tally(
    tally: dict[str, Any] | None,
    trip: dict[str, Any] | None,
    start: "TripSnapshot | None",
    end: "TripSnapshot",
) -> dict[str, Any] | None:
    """Add one finished trip to the driving done since the last charge.

    For Efficiency Since Last Charge (Driving Only) and Parked Energy Since
    Last Charge. The car's own since-charge counters (what Efficiency Since
    Last Charge uses) count everything the car has used since it charged,
    parked or driving. A MG IM6 owner, Oct 2026: 6.2 kWh over 26 km
    (23.9 kWh/100km) after 18 hours parked. Adding up the trips leaves the
    parked time out.

    The tally belongs to one charge: it starts again when the car's
    since-charge distance has dropped since the last trip (a charge between
    them). Cars that don't report that counter get no tally.
    """
    if trip is None or end is None or end.since_charge_km is None:
        return tally
    end_km = end.since_charge_km
    start_km = getattr(start, "since_charge_km", None) if start is not None else None
    last_km = (tally or {}).get("since_charge_km")
    new_charge = (
        tally is None
        or last_km is None
        or (start_km is not None and start_km < last_km - SINCE_CHARGE_DROP_KM)
        or end_km < last_km - SINCE_CHARGE_DROP_KM
    )
    if new_charge:
        tally = {
            "distance_km": 0.0,
            "energy_kWh": 0.0,
            "trips": 0,
            "trips_without_energy": 0,
            "approximate_trips": 0,
        }
    else:
        tally = dict(tally)
    distance = trip.get("distance_km")
    # The trip's energy runs from its own start since 1.4.0-beta13, so the
    # time parked is already left out -- except on a trip pieced together
    # afterwards, or one whose start reading came after the car had moved.
    energy = trip.get("energy_kWh")
    approximate = bool(trip.get("retrospective") or trip.get("energy_includes_parked"))
    if isinstance(distance, (int, float)) and distance > 0:
        tally["distance_km"] = round(tally["distance_km"] + distance, 3)
        tally["trips"] += 1
        if isinstance(energy, (int, float)) and energy > 0:
            tally["energy_kWh"] = round(tally["energy_kWh"] + energy, 3)
        else:
            tally["trips_without_energy"] += 1
        if approximate:
            tally["approximate_trips"] += 1
    tally["since_charge_km"] = round(end_km, 3)
    if trip.get("india_provenance") is not None:
        tally["india_provenance"] = {
            "latest_trip": trip["india_provenance"],
            "since_charge_km": (getattr(end, "india_provenance", None) or {}).get("since_charge_km"),
        }
    return _compact_india_record(tally, "tally")


def compute_driving_since_charge(
    tally: dict[str, Any] | None,
    total_km: float | None,
    total_kwh: float | None,
    *,
    open_trip_start: "TripSnapshot | None" = None,
) -> dict[str, Any] | None:
    """Driving-only efficiency and parked energy since the last charge.

    ``total_km`` / ``total_kwh`` are the car's since-charge counters now (the
    figures Efficiency Since Last Charge uses). ``open_trip_start`` is the
    reading a drive in progress started from, so the drive isn't counted as
    parked before it has finished.
    """
    if total_km is None or total_kwh is None:
        return None
    last_km = (tally or {}).get("since_charge_km")
    open_start_km = getattr(open_trip_start, "since_charge_km", None)
    same_charge = (
        tally is not None
        and last_km is not None
        and total_km >= last_km - SINCE_CHARGE_DROP_KM
        and (open_start_km is None or open_start_km >= last_km - SINCE_CHARGE_DROP_KM)
    )
    if not same_charge:
        tally = {"distance_km": 0.0, "energy_kWh": 0.0, "trips": 0,
                 "trips_without_energy": 0, "approximate_trips": 0}
    driving_km = tally["distance_km"]
    driving_kwh = tally["energy_kWh"]
    # While driving, the energy so far this drive is neither parked nor yet
    # in the tally: count up to where the drive started.
    reference_kwh = total_kwh
    open_start_kwh = getattr(open_trip_start, "since_charge_kwh", None)
    if open_start_kwh is not None and open_start_kwh <= total_kwh:
        reference_kwh = open_start_kwh
    result: dict[str, Any] = {
        "driving_distance_km": round(driving_km, 2),
        "driving_distance_mi": round(driving_km / KM_PER_MILE, 2),
        "driving_energy_kWh": round(driving_kwh, 3),
        "parked_energy_kWh": round(max(0.0, reference_kwh - driving_kwh), 3),
        "energy_since_charge_kWh": round(total_kwh, 3),
        "distance_since_charge_km": round(total_km, 2),
        "trips": tally["trips"],
        "trips_without_energy": tally["trips_without_energy"],
        "approximate_trips": tally["approximate_trips"],
        "trip_in_progress": open_trip_start is not None,
        "efficiency_km_per_kWh": None,
        "efficiency_mi_per_kWh": None,
        "consumption_kWh_per_100km": None,
        "consumption_kWh_per_100mi": None,
    }
    if driving_km > 0 and driving_kwh > 0:
        result.update({
            "efficiency_km_per_kWh": round(driving_km / driving_kwh, 2),
            "efficiency_mi_per_kWh": round(driving_km / KM_PER_MILE / driving_kwh, 2),
            "consumption_kWh_per_100km": round(driving_kwh / driving_km * 100.0, 2),
            "consumption_kWh_per_100mi": round(
                driving_kwh / (driving_km / KM_PER_MILE) * 100.0, 2
            ),
        })
    if tally.get("india_provenance") is not None:
        result["india_provenance"] = {
            "tally": tally["india_provenance"],
            "parked_reference": (getattr(open_trip_start, "india_provenance", None) or {}).get("since_charge_kwh")
                                if open_start_kwh is not None and open_start_kwh <= total_kwh else None,
            "calculation": "driving distance / driving energy; parked energy = max(0, reference energy - driving energy)",
        }
    return _compact_india_record(result, "driving")


def compute_soc_since_reset_efficiency(
    baseline_soc_pct: float | None,
    current_soc_pct: float | None,
    baseline_odometer_km: float | None,
    current_odometer_km: float | None,
    capacity_kwh: float | None,
) -> dict[str, Any] | None:
    """Efficiency since the SOC-detected reset point, as an SOC/odometer-only
    alternative to compute_since_charge_efficiency's counter-only figure (#301).

    Independent of the car's own since-last-charge counters entirely — uses
    only the odometer (never resets) and SOC×capacity (reported to 0.1%, so
    accurate even over short distances). Requested because two of the fields
    it replaces (mileageSinceLastCharge/powerUsageSinceLastCharge) are
    reported unreliably on some cars (spurious resets) and not reported at all
    on others (permanently Unknown, e.g. some MGS5s) — this sensor works on
    both, since it never touches those fields.

    The "reset point" here is whenever SOC was last seen to rise while parked
    (a charge) — see TripStatsManager.note_soc_reset_baseline, which only
    evaluates this while parked so a mid-drive regen uptick can't trigger it.
    Because the baseline isn't necessarily "at 100% right after a full
    charge" (a partial charge, or any other SOC rise, also triggers it), this
    is honestly a "since reset" figure rather than a charge-accurate one, but
    it uses the same epoch boundary as the counter-based figure it's
    replacing/complementing.

    Returns ``None`` when there's no baseline yet or SOC hasn't dropped.
    """
    if (
        baseline_soc_pct is None
        or current_soc_pct is None
        or baseline_odometer_km is None
        or current_odometer_km is None
    ):
        return None
    distance_km = round(current_odometer_km - baseline_odometer_km, 2)
    soc_used_pct = round(baseline_soc_pct - current_soc_pct, 1)
    if distance_km <= 0 or soc_used_pct <= 0 or not capacity_kwh:
        return None
    energy_kwh = round(soc_used_pct / 100.0 * capacity_kwh, 3)
    if energy_kwh <= 0:
        return None
    distance_mi = distance_km / KM_PER_MILE
    return {
        "distance_km": distance_km,
        "distance_mi": round(distance_mi, 2),
        "soc_used_pct": soc_used_pct,
        "baseline_soc_pct": baseline_soc_pct,
        "energy_kWh": energy_kwh,
        "efficiency_km_per_kWh": round(distance_km / energy_kwh, 2),
        "efficiency_mi_per_kWh": round(distance_mi / energy_kwh, 2),
        "consumption_kWh_per_100km": round(energy_kwh / distance_km * 100.0, 2),
        "consumption_kWh_per_100mi": round(energy_kwh / distance_mi * 100.0, 2),
    }




def compute_charge_session(
    start: "ChargeSnapshot",
    end: "ChargeSnapshot",
    *,
    capacity_kwh: float | None,
    car_record: dict[str, Any] | None = None,
    power_record: dict[str, Any] | None = None,
    input_power_record: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Energy delivered into the battery during one charging session (#262).

    Requested by @HarryFlatter: the API reports charging *power* live and
    ``powerUsageSinceLastCharge`` (energy taken *out* since the last charge),
    but nothing for "how much did that charge put *in*" — which is what you
    need when you're charging on someone else's supply and want to settle up.
    There is no ``lastChargeStartingPower`` field to subtract, so it has to be
    measured across the session.

    Two independent figures are produced, in the same
    show-both-and-let-the-car-tell-us style as the trip sensors:

    * ``soc``     — (SOC rise) × usable capacity. Always available on a car
      that reports SOC and has a known capacity, and SOC is reported to 0.1 %.
    * ``counter`` — the delta of the car's own pack-energy figure
      (``lastChargeEndingPower - powerUsageSinceLastCharge``). Independent of
      the capacity we hold for the model, but it relies on the car refreshing
      lastChargeEndingPower promptly at the end of the session.

    The SOC figure is the headline value because it is available on every
    model; the counter figure rides along as an attribute so the two can be
    compared on real cars. Both are *battery-side* energy — always less than
    the energy drawn at the wall, which also covers charger and cable losses.

    Returns ``None`` when neither method can produce a plausible figure.
    """
    if start is None or end is None:
        return None

    result: dict[str, Any] = {"start_ts": start.ts, "end_ts": end.ts}

    # start_ts/end_ts stay HA's observed window (the trip-overlap check relies
    # on it). Duration -- and so average power -- prefers the car's own charge
    # record when it's demonstrably this session's: on a 30-minute interval a
    # 28-minute charge was logged as 1 h 31 min at 0.63 kW (~2 kW really).
    #
    # The car restarts its record whenever charging restarts, so on its own
    # the final record only covers the last stretch. ``car_record`` is what
    # was followed while the session was open (track_charge_record): the
    # real start, and the pauses to leave out. duration_s is time spent
    # charging -- start to end, less the pauses the car reported.
    duration_s = _duration_seconds(start.ts, end.ts)
    car_window = _car_charge_window(start, end)
    missed_start = False
    rec_start = rec_end = None
    if car_window is not None:
        rec_start, rec_end, paused_s, interruptions, missed_start, unmeasured = (
            _session_car_window(car_window, car_record)
        )
        duration_s = int(rec_end - rec_start - paused_s)
        result["charge_start_ts"] = datetime.fromtimestamp(rec_start, timezone.utc).isoformat()
        result["charge_end_ts"] = datetime.fromtimestamp(rec_end, timezone.utc).isoformat()
        if interruptions:
            result["interruptions"] = interruptions
            result["paused_s"] = int(round(paused_s))
            if unmeasured:
                # #460: @HarryFlatter saw 1 interruption and 0 s paused on
                # charges a zappi kept pausing overnight. The car's record
                # showed the restarts, but no poll saw the pauses, so their
                # length isn't known: 0 s looked like a measurement. They're
                # counted here instead, and the duration includes them.
                result["unmeasured_pauses"] = unmeasured
    if duration_s is not None:
        result["duration_s"] = duration_s
        if car_window is None:
            result["duration_source"] = "polls"
        else:
            # car_partial: an earlier stretch began and ended between two
            # polls, so the start shown is later than the real one.
            result["duration_source"] = "car_partial" if missed_start else "car"

    energy_soc = None
    if start.soc_pct is not None and end.soc_pct is not None:
        soc_added = round(end.soc_pct - start.soc_pct, 1)
        result["soc_start_pct"] = round(start.soc_pct, 1)
        result["soc_end_pct"] = round(end.soc_pct, 1)
        result["soc_added_pct"] = soc_added
        if soc_added >= MIN_CHARGE_SOC_PCT and capacity_kwh:
            energy_soc = round(soc_added / 100.0 * capacity_kwh, 3)

    energy_counter = None
    if start.pack_energy_kwh is not None and end.pack_energy_kwh is not None:
        delta = round(end.pack_energy_kwh - start.pack_energy_kwh, 3)
        # Guard against the car not having refreshed lastChargeEndingPower yet
        # (delta <= 0) or reporting something larger than the pack can hold.
        if delta > 0 and (capacity_kwh is None or delta <= capacity_kwh * 1.05):
            energy_counter = delta

    if energy_soc is None and energy_counter is None:
        return None

    energy = energy_soc if energy_soc is not None else energy_counter
    result["energy_added_kWh"] = energy
    result["method"] = "soc" if energy_soc is not None else "counter"
    if energy_soc is not None:
        result["energy_added_kWh_soc"] = energy_soc
    if energy_counter is not None:
        result["energy_added_kWh_counter"] = energy_counter
    # Range added by the charge (#262, @HarryFlatter). The API's own
    # chrgngAddedElecRng is a live during-session counter that resets, and on
    # the cars seen so far it never leaves 0 even mid-charge — so the useful
    # figure is the difference between the range at each boundary, from the
    # field that demonstrably does work.
    if start.range_km is not None and end.range_km is not None:
        range_added = round(end.range_km - start.range_km, 1)
        result["range_start_km"] = start.range_km
        result["range_end_km"] = end.range_km
        if range_added >= 0:
            result["range_added_km"] = range_added

    if start.odometer_km is not None:
        result["odometer_km"] = start.odometer_km
    # A third figure, alongside the two above: measured from the power
    # readings taken while the charge ran. The headline figure is unchanged.
    measured = measured_charge_energy(
        power_record,
        charge_start=None if missed_start else rec_start,
        charge_end=rec_end,
    )
    if measured:
        result.update(measured)
    # And the same from the on-board charger's AC input (wall side), on the
    # cars whose input scales are known, for Last Charge Energy (Measured).
    # None on a DC charge: the on-board charger isn't used.
    measured_input = measured_charge_energy(
        input_power_record,
        charge_start=None if missed_start else rec_start,
        charge_end=rec_end,
    )
    if measured_input:
        result.update({
            key.replace("energy_measured_", "energy_input_measured_"): value
            for key, value in measured_input.items()
        })
    # No average when the real start was never seen: the duration is then
    # only a lower bound, and the power worked out from it would be too high.
    if duration_s and duration_s > 0 and energy and not missed_start:
        result["average_power_kW"] = round(energy / (duration_s / 3600.0), 2)
    if getattr(start, "india_provenance", None) is not None or getattr(end, "india_provenance", None) is not None:
        result["india_provenance"] = {
            "start": getattr(start, "india_provenance", None), "end": getattr(end, "india_provenance", None),
            "power_record": power_record,
            "capacity_kwh": {
                "value": capacity_kwh,
                "origin": (getattr(end, "india_provenance", None) or {}).get("capacity_kwh", {"source": "unknown"}),
            },
            "calculations": {
                "energy_soc": "(end.soc_pct - start.soc_pct) / 100 * capacity_kwh",
                "energy_counter": "end.pack_energy_kwh - start.pack_energy_kwh",
                "range_added": "end.range_km - start.range_km",
                "average_power": "selected energy / duration_s * 3600",
                "energy_measured": "trapezoidal integral of charge voltage * current at power_record source times; existing edge estimates",
            },
        }
    return _compact_india_record(result, "charge")


# A charge never seen live (see reconstruct_unseen_charge) must have raised the
# battery by at least this much. Higher than MIN_CHARGE_SOC_PCT: with no
# charging reading to go on, a small rise is more likely the pack's own
# rebound or rounding than a charge.
MIN_UNSEEN_CHARGE_SOC_PCT = 1.0
# ...or this much when the car keeps no record of its last charge to confirm
# that one ended in between.
MIN_UNSEEN_CHARGE_SOC_PCT_NO_RECORD = 2.0
# The car's record of a charge no poll saw is only taken as its duration when
# the energy over it comes to no more than this: above it, the record must
# be just the last stretch of a longer charge. @HarryFlatter's HS, 11 Oct: a
# 4-minute record for 6.7 kWh (about 100 kW) -- the last stretch of a
# 1 h 47 min charge. @paulfcarney-ship-it's HS, 12 Oct: 5 h 46 min for
# 11.8 kWh (2 kW on a granny charger) -- the whole charge.
MAX_UNSEEN_RECORD_POWER_KW = 22.0


def _reading_differs(a: "ChargeSnapshot | None", b: "ChargeSnapshot | None") -> bool:
    """Whether two readings differ in anything a charge is measured from.

    The time of the reading doesn't count: a car sitting plugged in at the
    same level gives the same reading every poll, and saving each one would
    write to disk at every poll for nothing.
    """
    if (a is None) != (b is None):
        return True
    if a is None:
        return False
    return (
        a.soc_pct != b.soc_pct
        or a.record_start != b.record_start
        or a.record_end != b.record_end
        or a.odometer_km != b.odometer_km
        or a.pack_energy_kwh != b.pack_energy_kwh
    )


def reconstruct_unseen_charge(
    before: "ChargeSnapshot | None",
    after: "ChargeSnapshot | None",
    *,
    capacity_kwh: float | None,
) -> dict[str, Any] | None:
    """A charge that started and finished between two readings, or None.

    Neither reading charging, and the car not moved in between (plugged in or
    not at the first: it may have been plugged in after it). Quiet hours
    can do this: @HarryFlatter's HS PHEV, 11 Oct 2026, read at 23:40 plugged
    in at 71 %, charged 00:30-02:24 with no live poll, read at 06:09 at 100 %.
    Nothing had seen it charging, so no charge was recorded at all.

    The car's own record is the evidence that a charge ended in between: its
    end moved, and the new end lies between the two readings. The record
    restarts whenever charging restarts, so it may cover only the last
    stretch (02:13-02:17 that night). It is used as the duration only when
    it starts after the first reading and the energy over it is a believable
    charging rate (MAX_UNSEEN_RECORD_POWER_KW); even then it may miss an
    earlier stretch, so it is marked car_partial and no average power is
    given. The energy comes from the battery's rise, as for any charge.
    """
    if before is None or after is None:
        return None
    if before.soc_pct is None or after.soc_pct is None:
        return None
    try:
        seen_before = datetime.fromisoformat(before.ts).timestamp()
        seen_after = datetime.fromisoformat(after.ts).timestamp()
    except (TypeError, ValueError):
        return None
    if not 0 < seen_after - seen_before <= MAX_OPEN_CHARGE_SECONDS:
        return None
    if (
        before.odometer_km is not None
        and after.odometer_km is not None
        and abs(after.odometer_km - before.odometer_km) > REGEN_ODOMETER_MOVED_KM
    ):
        return None  # driven in between: not a charge on its own
    rise = round(after.soc_pct - before.soc_pct, 1)
    rec_start = getattr(after, "record_start", None)
    rec_end = getattr(after, "record_end", None)
    if rec_end:
        if rec_end == getattr(before, "record_end", None):
            return None  # the car's last charge is still the one from before
        if not (seen_before <= rec_end <= seen_after + CAR_RECORD_END_SLACK_S):
            return None
        if rise < MIN_UNSEEN_CHARGE_SOC_PCT:
            return None
    elif rise < MIN_UNSEEN_CHARGE_SOC_PCT_NO_RECORD:
        return None

    result: dict[str, Any] = {
        "start_ts": before.ts,
        "end_ts": after.ts,
        "reconstructed": True,
        "duration_source": "not_seen",
        "soc_start_pct": round(before.soc_pct, 1),
        "soc_end_pct": round(after.soc_pct, 1),
        "soc_added_pct": rise,
    }
    if rec_end:
        result["charge_end_ts"] = datetime.fromtimestamp(
            rec_end, timezone.utc
        ).isoformat()
    energy_soc = (
        round(rise / 100.0 * capacity_kwh, 3) if capacity_kwh else None
    )
    energy_counter = None
    if before.pack_energy_kwh is not None and after.pack_energy_kwh is not None:
        delta = round(after.pack_energy_kwh - before.pack_energy_kwh, 3)
        if delta > 0 and (capacity_kwh is None or delta <= capacity_kwh * 1.05):
            energy_counter = delta
    if energy_soc is None and energy_counter is None:
        return None
    result["energy_added_kWh"] = (
        energy_soc if energy_soc is not None else energy_counter
    )
    if rec_start and rec_end and seen_before <= rec_start < rec_end:
        span_s = rec_end - rec_start
        rate_kw = result["energy_added_kWh"] / (span_s / 3600.0)
        if span_s <= CAR_RECORD_MAX_DURATION_S and rate_kw <= MAX_UNSEEN_RECORD_POWER_KW:
            result["duration_s"] = int(span_s)
            result["duration_source"] = "car_partial"
            result["charge_start_ts"] = datetime.fromtimestamp(
                rec_start, timezone.utc
            ).isoformat()
    result["method"] = "soc" if energy_soc is not None else "counter"
    if energy_soc is not None:
        result["energy_added_kWh_soc"] = energy_soc
    if energy_counter is not None:
        result["energy_added_kWh_counter"] = energy_counter
    if before.range_km is not None and after.range_km is not None:
        range_added = round(after.range_km - before.range_km, 1)
        result["range_start_km"] = before.range_km
        result["range_end_km"] = after.range_km
        if range_added >= 0:
            result["range_added_km"] = range_added
    if before.odometer_km is not None:
        result["odometer_km"] = before.odometer_km
    if getattr(before, "india_provenance", None) is not None or getattr(after, "india_provenance", None) is not None:
        result["india_provenance"] = {
            "start": getattr(before, "india_provenance", None), "end": getattr(after, "india_provenance", None),
            "calculations": {
                "energy_soc": "(end.soc_pct - start.soc_pct) / 100 * end.capacity_kwh",
                "energy_counter": "end.pack_energy_kwh - start.pack_energy_kwh",
                "range_added": "end.range_km - start.range_km",
            },
        }
    return _compact_india_record(result, "charge")


# HA imports are done lazily inside methods so the pure functions above can be
# imported and unit-tested without Home Assistant installed.

STORAGE_VERSION = 1
EVENT_TRIP_COMPLETED = "mg_saic_trip_completed"
EVENT_CHARGE_COMPLETED = "mg_saic_charge_completed"


class TripStatsManager:
    """Owns the open/last trip state for one VIN and persists it across restarts.

    Lifecycle:
      * ``async_load`` once during coordinator setup.
      * ``open`` when a drive is detected (power_mode on) and no trip is open.
      * ``close`` when the drive ends (power_mode off) -> stores ``last_trip``,
        fires the ``mg_saic_trip_completed`` event, clears the open snapshot.
      * ``async_save`` persists after each open/close.

    Only the *open* snapshot needs to survive a restart (so a trip in progress
    isn't lost), plus the last completed trip so the sensors repopulate
    immediately after a restart rather than showing Unknown.
    """

    # Pure callers may implement lightweight subclasses without HA setup.
    # Metadata still requires explicit India context in that case.
    india = False

    def __init__(self, hass, entry_id: str, vin: str, *, india=False) -> None:
        self._hass = hass
        self.india = india is True
        self._vin = vin
        self._entry_id = entry_id
        self._store = None  # created in async_load
        self.open_snapshot: TripSnapshot | None = None
        # The latest reading of the open trip taken with no charging cable
        # in. If charging has begun by the time the trip is closed, this is
        # where the battery was before it did -- see close().
        self.open_trip_unplugged: TripSnapshot | None = None
        self.last_trip: dict[str, Any] | None = None
        # Trips since the last charge, added up -- see
        # add_trip_to_driving_tally.
        self.driving_since_charge: dict[str, Any] | None = None
        # Since-charge counter values at the last trip close (rebased to ~0 when
        # a charge resets the counter). Distance/energy for the next trip diff
        # against this — see note_since_charge / close.
        self.since_charge_baseline: dict[str, Any] | None = None
        # The most recent reading taken while parked with no trip open. Used to
        # reconstruct trips that were never seen live (the car wasn't polled
        # while powered) — see detect_missed_trip.
        self.last_parked_snapshot: TripSnapshot | None = None
        # SOC/odometer at the last-seen "since reset" epoch boundary — a charge
        # (SOC rise) observed while parked. Powers the SOC-based Efficiency
        # Since Charge (SOC) sensor, entirely independent of the since-charge
        # counter fields — see note_soc_reset_baseline.
        self.soc_reset_baseline: dict[str, Any] | None = None
        # The previous parked SOC/odometer reading. Used to tell a charge from
        # regen: both raise SOC, but only regen moves the odometer (#354).
        self.last_parked_soc_reading: dict[str, Any] | None = None
        # Last snapshot seen while plugged in but NOT yet charging. Used as the
        # charge baseline when a session opens, so energy delivered before the
        # first "charging" poll is not lost (see note_charge_state).
        self.pre_charge_snapshot: "ChargeSnapshot | None" = None
        # The last reading with no charge open and the car not charging,
        # plugged in or not. A whole charge between it and the next reading is
        # recorded from the two (see reconstruct_unseen_charge). None while a
        # charge is open.
        self.idle_charge_reading: "ChargeSnapshot | None" = None
        # The car's status charging flag has been seen at 1 while its charging
        # data said charging, so the flag can be believed (#269, #520). Kept
        # so it holds after a restart, before the next charge confirms it.
        self.charging_flag_seen = False
        # Charging-session tracking (#262): the snapshot taken when a charge
        # started, and the last completed charge. Powers the Last Charge Energy
        # sensor — the API has no "energy added by that charge" field.
        self.open_charge: ChargeSnapshot | None = None
        # The car's own charge record as followed across restarts while the
        # session is open -- see track_charge_record.
        self.open_charge_record: dict[str, Any] | None = None
        # The first reading that saw an open charge stopped but not finished
        # (see CHARGE_PAUSE_MAX_SECONDS). None while charging.
        self.charge_paused_snapshot: ChargeSnapshot | None = None
        # The first status-only reading (no charging data) that said the open
        # charge had stopped -- see charge_end_from_stopped.
        self.charge_stopped_snapshot: ChargeSnapshot | None = None
        # How long the open charge has spent charging so far, as of the
        # latest reading -- see charge_session_progress. None when no charge
        # is open.
        self.charge_progress: dict[str, Any] | None = None
        # The open charge's power readings, added up -- see track_charge_power.
        self.open_charge_power: dict[str, Any] | None = None
        self.last_charge: dict[str, Any] | None = None
        # Phantom counter-reset guard state (#262) -- see
        # logic.SinceChargeCounterGuard. Persisted so held figures survive a
        # restart instead of dropping back to the raw post-reset values.
        self.counter_reset_guard: dict[str, Any] | None = None
        # Last Powered On / Last Powered Off / Last Vehicle Activity as ISO
        # strings, so the real times survive a Home Assistant restart. (They
        # used to be restored from entity states looked up by an entity ID the
        # sensors never had, so every restart replaced them with "24 hours
        # ago" -- #262, @HarryFlatter, 30 Sept.) Keys: last_powered_on,
        # last_powered_off, last_vehicle_activity.
        self.activity_times: dict[str, str] | None = None
        # The car's last status and charging replies, for startup when the car
        # doesn't answer -- see saved_data.py. Keys: status, charging,
        # saved_at.
        self.saved_vehicle_data: dict[str, Any] | None = None
        # Estimated Range After Charging as it stood the last time the car
        # was plugged in, shown between charges. Keys: value_km, source,
        # electric_range_km, soc_pct, target_soc_pct, as_of.
        self.range_after_charge: dict[str, Any] | None = None
        # Battery Capacity (Measured Over Time): one entry per qualifying
        # charge (see capacity_sample), newest last, last few kept.
        self.capacity_samples: list[dict[str, Any]] = []
        # Charges since the car was last driven that were too small to count
        # on their own (see note_capacity_sample).
        self.capacity_parts: list[dict[str, Any]] = []
        # What happened to the last finished charge: {charged_at, result,
        # soc_added_pct}, result one of CAPACITY_RESULTS.
        self.capacity_last_charge: dict[str, Any] | None = None
        # The charger's AC input power through an open charge (see
        # note_charge_state), beside open_charge_power.
        self.open_charge_input_power: dict[str, Any] | None = None
        # Last Charge Energy (Measured): the charges since the car was last
        # driven, added up (see note_measured_charge).
        self.measured_since_drive: dict[str, Any] | None = None
        # Battery Health (Estimated) -- see battery_health. The reference from
        # the first charges measured ({capacity_kWh, charges, set_at}), and an
        # official health % the owner entered in Configure ({pct, entered_at,
        # capacity_kWh, anchored_at}; capacity_kWh None until there are
        # enough charges to measure it against).
        self.health_baseline: dict[str, Any] | None = None
        self.health_official: dict[str, Any] | None = None

    def note_capacity_sample(self, charge) -> bool:
        """Add a finished charge's measured capacity, if it qualifies.

        A charge too small to count on its own is kept, and counts once the
        charges since the car was last driven add up to enough (see
        CAPACITY_COMBINE_MAX_S). A charge big enough on its own counts by
        itself, as before.
        """
        sample = capacity_sample(charge)
        part = capacity_part(charge)
        result = CAPACITY_COUNTED if sample is not None else capacity_left_out(charge)
        parts = list(getattr(self, "capacity_parts", None) or [])
        if parts and part is not None and not same_stay(parts, part):
            parts = []
        elif parts and part is None and isinstance(charge, dict):
            odometer = charge.get("odometer_km")
            last = parts[-1].get("odometer_km")
            if (
                not isinstance(odometer, (int, float))
                or last is None
                or abs(odometer - last) > CAPACITY_COMBINE_MAX_KM
            ):
                parts = []
        if sample is not None:
            self.capacity_parts = []
        elif part is not None:
            if parts and parts[-1].get("at") == part.get("at"):
                return False
            parts.append(part)
            sample = combined_capacity_sample(parts)
            self.capacity_parts = [] if sample is not None else parts
            if sample is not None:
                result = CAPACITY_COUNTED
            elif sum(p["soc_added_pct"] for p in parts) >= CAPACITY_MIN_SOC_ADDED_PCT:
                # Enough %, but not enough readings between them yet.
                result = CAPACITY_FEW_READINGS
            else:
                result = CAPACITY_ADDING_UP
        else:
            self.capacity_parts = parts
        self._note_capacity_result(charge, result)
        if sample is None:
            return False
        samples = list(self.capacity_samples or [])
        if samples and sample["at"] is not None and samples[-1].get("at") == sample["at"]:
            return False
        samples.append(sample)
        self.capacity_samples = samples[-CAPACITY_AVERAGE_OF:]
        self._settle_health_references()
        return True

    def note_measured_charge(self, charge) -> bool:
        """Add a finished charge to Last Charge Energy (Measured).

        The charges since the car was last driven are added up, as the
        Spritmonitor integration's charging log counts everything while the
        car is parked as one charge, and reads the car's figure when it's
        driven off: Octopus can split one night into bursts more than
        CHARGE_PAUSE_MAX_SECONDS apart, each a charge here. The total is kept
        until the first charge after the car has been driven, which starts it
        again. A charge that couldn't be measured makes the total unknown
        until then. Returns True when it changed.
        """
        if not isinstance(charge, dict):
            return False
        energy, source, reason = measured_charge_figure(charge)
        if energy is None and reason is None:
            return False  # nothing to add: a blip of no consequence
        since = getattr(self, "measured_since_drive", None)
        odometer = charge.get("odometer_km")
        same_stay = (
            isinstance(since, dict)
            and isinstance(odometer, (int, float))
            and isinstance(since.get("odometer_km"), (int, float))
            and abs(odometer - since["odometer_km"]) <= CAPACITY_COMBINE_MAX_KM
        )
        if not same_stay:
            since = {"kWh": 0.0, "charges": 0, "sources": [], "not_measured": None}
        else:
            since = dict(since, sources=list(since.get("sources") or []))
        since["charges"] += 1
        since["odometer_km"] = odometer if isinstance(odometer, (int, float)) else None
        since["last_charge_end"] = charge.get("charge_end_ts") or charge.get("end_ts")
        since.setdefault("first_charge_start", charge.get("charge_start_ts") or charge.get("start_ts"))
        if energy is None:
            since["not_measured"] = since.get("not_measured") or reason
        else:
            since["kWh"] = round(float(since.get("kWh") or 0.0) + energy, 3)
            if source not in since["sources"]:
                since["sources"].append(source)
        self.measured_since_drive = since
        return True

    def _note_capacity_result(self, charge, result) -> None:
        """Keep what happened to this charge, for last_charge_result."""
        if not isinstance(charge, dict):
            return
        added = charge.get("soc_added_pct")
        self.capacity_last_charge = {
            "charged_at": charge.get("charge_end_ts") or charge.get("end_ts"),
            "result": result,
            "soc_added_pct": round(float(added), 1) if isinstance(added, (int, float)) else None,
        }

    def remove_capacity_sample(self, charged_at) -> dict | None:
        """Take one charge out of Battery Capacity (Measured Over Time).

        Asked for by @dni990 (#508): one bad charge skews the average of five
        for the next five charges. ``charged_at`` is the charge's
        ``charged_at`` from the sensor's ``recent_charges``, as text; any
        way of writing the same moment matches. Returns what was removed, or
        None when no charge in the average ended then (caller saves).

        Battery Health (Estimated) is measured against the first charges
        measured, or the average when an official health % was entered. If
        the removed charge was part of that reference, the reference is set
        again once there are enough charges.
        """
        wanted = _instant(charged_at)
        if wanted is None:
            return None
        samples = list(self.capacity_samples or [])
        for index, sample in enumerate(samples):
            if _instant(sample.get("at")) == wanted:
                break
        else:
            return None
        removed = samples.pop(index)
        self.capacity_samples = samples
        reference_reset = []
        baseline = self.health_baseline
        if baseline and _at_or_before(wanted, baseline.get("set_at")):
            self.health_baseline = None
            reference_reset.append("measured")
        official = self.health_official
        if (
            official
            and official.get("capacity_kWh")
            and _at_or_before(wanted, official.get("anchored_at"))
        ):
            self.health_official = {**official, "capacity_kWh": None, "anchored_at": None}
            reference_reset.append("official")
        self._settle_health_references()
        return {
            "removed": removed,
            "charges_in_average": len(samples),
            "health_reference_reset": reference_reset,
        }

    def _settle_health_references(self) -> bool:
        """Fill in the health references once there are enough charges."""
        samples = self.capacity_samples or []
        if len(samples) < HEALTH_BASELINE_CHARGES:
            return False
        changed = False
        latest_at = samples[-1].get("at")
        if not self.health_baseline:
            self.health_baseline = {
                "capacity_kWh": measured_capacity(samples),
                "charges": len(samples),
                "set_at": latest_at,
            }
            changed = True
        official = self.health_official
        if official and not official.get("capacity_kWh"):
            self.health_official = {
                **official,
                "capacity_kWh": measured_capacity(samples),
                "anchored_at": latest_at,
            }
            changed = True
        return changed

    def set_official_health(self, pct, now_iso=None) -> bool:
        """Take the official health % from the options. Returns True if the
        stored reference changed (caller saves).

        The same % again keeps its reference; a new one is measured against
        the charges as they stand now (or once there are enough of them);
        None clears it, back to the measured baseline.
        """
        current = (self.health_official or {}).get("pct")
        if pct is None:
            if self.health_official is None:
                return False
            self.health_official = None
            return True
        if current is not None and float(current) == float(pct):
            return False
        self.health_official = {
            "pct": float(pct),
            "entered_at": now_iso,
            "capacity_kWh": None,
            "anchored_at": None,
        }
        self._settle_health_references()
        return True

    def _snapshot(self, snapshot):
        """Optional India metadata cannot change the default snapshot contract."""
        if snapshot is None or getattr(snapshot, "india_provenance", None) is None:
            return snapshot
        selected = replace(snapshot)
        metadata = compact_india_provenance(snapshot.india_provenance) if self.india else None
        if metadata is not None:
            selected.india_provenance = metadata
        return selected

    def _record(self, record, kind):
        return _compact_india_record(record, kind, india=self.india)

    async def async_load(self) -> None:
        from homeassistant.helpers.storage import Store

        self._store = Store(
            self._hass, STORAGE_VERSION, f"mg_saic_trips_{self._entry_id}_{self._vin}"
        )
        data = await self._store.async_load() or {}
        self.open_snapshot = TripSnapshot.from_dict(data.get("open_snapshot"), india=self.india)
        self.open_trip_unplugged = (
            TripSnapshot.from_dict(data.get("open_trip_unplugged"), india=self.india)
            if self.open_snapshot
            else None
        )
        self.last_trip = self._record(data.get("last_trip"), "trip")
        self.since_charge_baseline = self._record(data.get("since_charge_baseline"), "snapshot")
        self.last_parked_snapshot = TripSnapshot.from_dict(
            data.get("last_parked_snapshot"), india=self.india
        )
        self.soc_reset_baseline = self._record(data.get("soc_reset_baseline"), "snapshot")
        self.last_parked_soc_reading = self._record(data.get("last_parked_soc_reading"), "snapshot")
        self.driving_since_charge = self._record(data.get("driving_since_charge"), "tally")
        self.open_charge = ChargeSnapshot.from_dict(data.get("open_charge"), india=self.india)
        self.open_charge_record = (
            data.get("open_charge_record") if self.open_charge else None
        )
        self.charge_paused_snapshot = (
            ChargeSnapshot.from_dict(data.get("charge_paused_snapshot"), india=self.india)
            if self.open_charge
            else None
        )
        self.charge_stopped_snapshot = (
            ChargeSnapshot.from_dict(data.get("charge_stopped_snapshot"), india=self.india)
            if self.open_charge
            else None
        )
        self.pre_charge_snapshot = ChargeSnapshot.from_dict(
            data.get("pre_charge_snapshot"), india=self.india
        )
        self.idle_charge_reading = (
            None
            if self.open_charge
            else ChargeSnapshot.from_dict(data.get("idle_charge_reading"), india=self.india)
        )
        self.charge_progress = (
            self._record(data.get("charge_progress"), "charge") if self.open_charge else None
        )
        self.open_charge_power = (
            data.get("open_charge_power") if self.open_charge else None
        )
        self.open_charge_input_power = (
            data.get("open_charge_input_power") if self.open_charge else None
        )
        since = data.get("measured_since_drive")
        self.measured_since_drive = since if isinstance(since, dict) else None
        self.last_charge = self._record(data.get("last_charge"), "charge")
        self.counter_reset_guard = self._record(data.get("counter_reset_guard"), "guard")
        self.activity_times = data.get("activity_times")
        self.saved_vehicle_data = data.get("saved_vehicle_data")
        self.range_after_charge = data.get("range_after_charge")
        self.charging_flag_seen = data.get("charging_flag_seen") is True
        samples = data.get("capacity_samples")
        self.capacity_samples = samples if isinstance(samples, list) else []
        parts = data.get("capacity_parts")
        self.capacity_parts = parts if isinstance(parts, list) else []
        last = data.get("capacity_last_charge")
        self.capacity_last_charge = (
            last if isinstance(last, dict) and last.get("result") in CAPACITY_RESULTS else None
        )
        baseline = data.get("health_baseline")
        self.health_baseline = baseline if isinstance(baseline, dict) else None
        official = data.get("health_official")
        self.health_official = official if isinstance(official, dict) else None
        if not self.capacity_samples:
            # First run with this sensor: start from the last charge, if it
            # qualifies, rather than wait for the next one.
            self.note_capacity_sample(self.last_charge)
        # First run with Battery Health on a car that already has enough
        # charges measured: they become its baseline.
        self._settle_health_references()

    async def async_save(self) -> None:
        """Persist current open/last-trip state and the since-charge baseline."""
        if self._store is None:
            return
        await self._store.async_save(
            {
                "open_snapshot": (
                    self.open_snapshot.to_dict(india=self.india) if self.open_snapshot else None
                ),
                "open_trip_unplugged": (
                    self.open_trip_unplugged.to_dict(india=self.india)
                    if self.open_snapshot and self.open_trip_unplugged
                    else None
                ),
                "last_trip": self._record(self.last_trip, "trip"),
                "since_charge_baseline": self._record(self.since_charge_baseline, "snapshot"),
                "last_parked_snapshot": (
                    self.last_parked_snapshot.to_dict(india=self.india)
                    if self.last_parked_snapshot
                    else None
                ),
                "soc_reset_baseline": self._record(self.soc_reset_baseline, "snapshot"),
                "last_parked_soc_reading": self._record(self.last_parked_soc_reading, "snapshot"),
                "driving_since_charge": self._record(self.driving_since_charge, "tally"),
                "open_charge": (
                    self.open_charge.to_dict(india=self.india) if self.open_charge else None
                ),
                "open_charge_record": self.open_charge_record,
                "charge_paused_snapshot": (
                    self.charge_paused_snapshot.to_dict(india=self.india)
                    if self.charge_paused_snapshot
                    else None
                ),
                "charge_stopped_snapshot": (
                    self.charge_stopped_snapshot.to_dict(india=self.india)
                    if self.open_charge and self.charge_stopped_snapshot
                    else None
                ),
                "pre_charge_snapshot": (
                    self.pre_charge_snapshot.to_dict(india=self.india)
                    if self.pre_charge_snapshot
                    else None
                ),
                "idle_charge_reading": (
                    self.idle_charge_reading.to_dict(india=self.india)
                    if self.idle_charge_reading
                    else None
                ),
                "charge_progress": (
                    self._record(self.charge_progress, "charge") if self.open_charge else None
                ),
                "open_charge_power": (
                    self.open_charge_power if self.open_charge else None
                ),
                "open_charge_input_power": (
                    getattr(self, "open_charge_input_power", None) if self.open_charge else None
                ),
                "measured_since_drive": getattr(self, "measured_since_drive", None),
                "last_charge": self._record(self.last_charge, "charge"),
                "counter_reset_guard": self._record(self.counter_reset_guard, "guard"),
                "activity_times": self.activity_times,
                "saved_vehicle_data": self.saved_vehicle_data,
                "range_after_charge": self.range_after_charge,
                "charging_flag_seen": self.charging_flag_seen is True,
                "capacity_samples": self.capacity_samples,
                "capacity_parts": self.capacity_parts,
                "capacity_last_charge": self.capacity_last_charge,
                "health_baseline": self.health_baseline,
                "health_official": self.health_official,
            }
        )

    def note_since_charge(self, km, kwh, *, india_provenance=None) -> bool:
        """Track the since-charge counters each poll to catch a charge reset.

        When the counter drops below the stored baseline, a charge has zeroed it,
        so rebase to the new low. Returns True if the baseline changed (caller
        may persist). Called every poll from the coordinator.
        """
        india_provenance = compact_india_provenance(india_provenance) if self.india else None
        if km is None:
            return False
        if self.since_charge_baseline is None:
            self.since_charge_baseline = {
                "since_charge_km": round(km, 3),
                "since_charge_kwh": round(kwh, 3) if kwh is not None else 0.0,
            }
            if india_provenance is not None:
                self.since_charge_baseline["india_provenance"] = india_provenance
            return True
        if km < self.since_charge_baseline.get("since_charge_km", 0.0):
            self.since_charge_baseline = {
                "since_charge_km": round(km, 3),
                "since_charge_kwh": round(kwh, 3) if kwh is not None else 0.0,
            }
            if india_provenance is not None:
                self.since_charge_baseline["india_provenance"] = india_provenance
            return True
        return False

    def note_soc_reset_baseline(self, soc_pct, odometer_km, ts, is_charging=None, *, india_provenance=None) -> bool:
        """Track SOC while parked to detect a charge and rebase the SOC-based
        "since reset" baseline — the odometer/SOC-only counterpart to
        note_since_charge, entirely independent of the since-charge counter
        fields (#301: those are unreliable on some cars, absent on others).

        ``is_charging`` is True/False where the car reports it, or None where
        charging data is unavailable — this sensor exists precisely to keep
        working on cars whose charging endpoint is unreliable, so it must
        never *depend* on that signal, only prefer it when present.

        Being called only while parked is not on its own enough to rule out
        regen. The car is parked at the END of a downhill leg too, and on a
        descent big enough for regen to outweigh consumption the first parked
        reading after that leg is HIGHER than the one before it — which is
        indistinguishable from a charge if SOC is all you look at. That is
        exactly what @SteveMSJ hit (#354): 80.0% at home, 3 miles downhill to
        a wood, 80.6% on arrival, and the outbound leg silently dropped from
        the figures because arriving looked like plugging in.

        The discriminator is the odometer. Charging happens standing still;
        regen needs movement. So a SOC rise only counts as a charge if the car
        hasn't moved since the previous parked reading.

        Returns True if any tracked state changed (caller may persist).
        """
        india_provenance = compact_india_provenance(india_provenance) if self.india else None
        if soc_pct is None or odometer_km is None:
            return False

        previous = self.last_parked_soc_reading
        self.last_parked_soc_reading = {
            "soc_pct": round(soc_pct, 1),
            "odometer_km": round(odometer_km, 3),
        }

        if india_provenance is not None:
            self.last_parked_soc_reading["india_provenance"] = india_provenance

        if self.soc_reset_baseline is None:
            self.soc_reset_baseline = self._new_soc_baseline(soc_pct, odometer_km, ts, india_provenance=india_provenance)
            return True

        # Rebase on a rise above the LOWEST SOC seen since the baseline was
        # set, not above the baseline itself. The old rule kept a running
        # maximum, so a charge that stopped below a previous peak never
        # rebased: an 80% baseline, 192 km of driving, then a charge back to
        # 79.3% left the odometer baseline 192 km stale while SOC looked
        # almost untouched — 0.7% "used" over 192 km, and an efficiency figure
        # two orders of magnitude too high.
        #
        # Measuring from the low point also catches a slow trickle charge,
        # where no single poll rises far enough to trip the threshold on its
        # own but the total gain does.
        # The car says it is charging — no inference needed.
        if is_charging:
            self.soc_reset_baseline = self._new_soc_baseline(soc_pct, odometer_km, ts, india_provenance=india_provenance)
            return True

        low = self.soc_reset_baseline.get(
            "soc_low_pct", self.soc_reset_baseline.get("soc_pct", soc_pct)
        )
        if soc_pct >= low + SOC_CHARGE_RISE_PCT:
            # A rise above the low-water mark, but from what? Two conditions
            # must BOTH hold for this to be a charge: the car hasn't moved
            # since the last parked reading (charging happens standing
            # still), AND SOC is higher than that SAME reading — not merely
            # above the low-water mark in general.
            #
            # The second condition is not optional. Without it, a LATER poll
            # sitting at an already-explained regen value looks identical to
            # a fresh charge signal: hasn't moved, still above the low. That
            # is exactly what broke the first version of this fix in the
            # field (#354, confirmed on 1.2.9-beta1 by @SteveMSJ): arrive at
            # a spot via regen, correctly hold; a SECOND poll at the same
            # spot, unmoved, sees "hasn't moved AND above the low" all over
            # again and rebases onto its own earlier "this was regen"
            # conclusion, discarding the outbound leg exactly as before.
            # Comparing against the immediate previous reading rather than
            # the low-water mark closes that gap: sitting still at an
            # unchanged SOC is "nothing new happened", not fresh evidence.
            if (
                previous is not None
                and abs(odometer_km - previous["odometer_km"]) < REGEN_ODOMETER_MOVED_KM
                and soc_pct > previous["soc_pct"]
            ):
                self.soc_reset_baseline = self._new_soc_baseline(soc_pct, odometer_km, ts, india_provenance=india_provenance)
            return True  # held (regen, or nothing new) — or rebased, above

        # Still discharging: track the new low so the next charge is measured
        # from the bottom of this cycle.
        if soc_pct < low:
            self.soc_reset_baseline["soc_low_pct"] = round(soc_pct, 1)
            if india_provenance is not None:
                self.soc_reset_baseline.setdefault("india_provenance", {})["soc_low_pct"] = india_provenance.get("soc_pct", {})
            return True
        return True

    @staticmethod
    def _new_soc_baseline(soc_pct, odometer_km, ts, *, india_provenance=None) -> dict[str, Any]:
        return {
            **({"india_provenance": {**india_provenance, "soc_low_pct": india_provenance.get("soc_pct", {})}} if india_provenance is not None else {}),
            "soc_pct": round(soc_pct, 1),
            "odometer_km": round(odometer_km, 3),
            "ts": ts,
            "soc_low_pct": round(soc_pct, 1),
        }

    def _note_charge_progress(self, snapshot, charging, stretch_s) -> None:
        """Refresh the open charge's running total.

        Not reported as a state change: it moves on every reading, and is
        stored whenever something else is (a restart, a pause, the charge
        opening). After a Home Assistant restart the stored figure stands,
        with its ``as_of``, until the first reading of the car replaces it.
        """
        snapshot = self._snapshot(snapshot)
        progress = charge_session_progress(
            self.open_charge,
            snapshot,
            getattr(self, "open_charge_record", None),
            charging=charging,
            stretch_s=stretch_s,
        )
        if progress is not None:
            if getattr(snapshot, "india_provenance", None) is not None:
                progress["india_provenance"] = {
                    "start": getattr(self.open_charge, "india_provenance", None) if self.open_charge else None,
                    "end": getattr(snapshot, "india_provenance", None),
                    "calculation": "charge record stretches and elapsed chargingDuration, or session boundary duration",
                }
            self.charge_progress = self._record(progress, "charge")

    def charge_session(self) -> dict[str, Any] | None:
        """The charge in progress, or failing that the last one finished.

        While a charge is open: its running total (``in_progress`` True). It
        moves at each reading of the car. Otherwise: the last completed
        charge, so the figure a charge ends on stays put until the next one
        starts. None before any charge has been seen, and for the moment
        between a charge opening after a restart and its first reading.
        """
        if getattr(self, "open_charge", None) is not None:
            progress = getattr(self, "charge_progress", None)
            return self._record({**progress, "in_progress": True}, "charge") if progress else None
        charge = getattr(self, "last_charge", None)
        if not charge or charge.get("duration_s") is None:
            return None
        session = {
            "duration_s": charge["duration_s"],
            "interruptions": int(charge.get("interruptions") or 0),
            "paused_s": int(charge.get("paused_s") or 0),
            "in_progress": False,
        }
        for key in ("duration_source", "charge_start_ts", "charge_end_ts", "unmeasured_pauses"):
            if charge.get(key) is not None:
                session[key] = charge[key]
        if self.india and charge.get("india_provenance") is not None:
            metadata = compact_india_provenance(charge["india_provenance"], kind="charge")
            if metadata is not None:
                session["india_provenance"] = metadata
        return session

    def note_charge_state(
        self,
        is_charging: bool,
        snapshot: "ChargeSnapshot | None",
        *,
        capacity_kwh: float | None,
        now_iso: str,
        is_plugged_in: bool = False,
        charge_paused: bool = False,
        stretch_s: float | None = None,
        power_kw: float | None = None,
        input_power_kw: float | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Open/close a charging session (#262).

        ``charge_paused``: the car is not charging, but it is still plugged in
        and has not said the charge is finished. An open session is then kept
        open rather than closed, so a charge that pauses and resumes is one
        charge even when a poll lands in the pause (see
        CHARGE_PAUSE_MAX_SECONDS). Without it a poll in a half-minute pause
        ended the session, and Last Charge reported only what came after --
        energy included.

        ``stretch_s``: the car's own Charging Duration counter, in seconds.
        Only used for the running total of an open charge
        (``charge_progress``, see charge_session_progress).

        ``power_kw``: the pack's charging power at this reading, for the
        measured energy figure (see track_charge_power).

        ``input_power_kw``: what the on-board charger is drawing from the wall
        at this reading, where the car's input scales are known, tracked the
        same way for Last Charge Energy (Measured).

        Returns ``(completed_charge_or_None, state_changed)``; the caller
        persists when state_changed and fires an event for a completed charge.

        Called only on polls where charging data was actually returned — a
        failed charging fetch drops charging_data to None and flips is_charging
        to False, which would otherwise look exactly like the charge ending.
        That matters here: on some cars (#262) the charging endpoint reliably
        goes quiet the moment a session completes, so treating a dropout as an
        end-of-charge would record a phantom session on every outage.
        """
        snapshot = self._snapshot(snapshot)
        if snapshot is None:
            return None, False

        if is_charging:
            self.idle_charge_reading = None
            # Charging after all (the status's stop was a pause).
            self.charge_stopped_snapshot = None
            if self.open_charge is None:
                # Prefer a snapshot taken while plugged in but not yet
                # charging. Charging routinely starts between polls -- on a
                # scheduled/off-peak charge the car can be plugged in for
                # hours first, and the poll interval only drops to the
                # charging cadence once we have SEEN it charging. James's
                # MGS6: plugged in at 16:43 at 68.9%, first charging poll at
                # 18:51 already reading 72.5%. Baselining on that first
                # charging poll silently discarded ~2.7 kWh, and Last Charge
                # Energy reported 4.83 kWh against the charger's 9.1 kWh.
                #
                # Only used when SOC has not dropped since, so a car that sat
                # plugged in losing charge to vampire drain (or one where the
                # pre-charge reading is simply stale) falls back to the
                # charging snapshot rather than inflating the figure.
                baseline = snapshot
                pre = self.pre_charge_snapshot
                if (
                    pre is not None
                    and pre.soc_pct is not None
                    and snapshot.soc_pct is not None
                    and pre.soc_pct <= snapshot.soc_pct
                ):
                    age = _duration_seconds(pre.ts, now_iso)
                    if age is not None and age <= MAX_OPEN_CHARGE_SECONDS:
                        baseline = pre
                self.open_charge = baseline
                self.pre_charge_snapshot = None
                self.charge_paused_snapshot = None
                # Start following the car's own record. The baseline's
                # record end is only "the end before charging" when the
                # baseline is the earlier, not-yet-charging reading.
                self.open_charge_record, _ = track_charge_record(
                    None,
                    snapshot,
                    previous_end=(
                        baseline.record_end if baseline is not snapshot else None
                    ),
                )
                self._note_charge_progress(snapshot, True, stretch_s)
                self.open_charge_power = track_charge_power(
                    None, snapshot.ts, power_kw, charging=True
                )
                self.open_charge_input_power = track_charge_power(
                    None, snapshot.ts, input_power_kw, charging=True
                )
                return None, True
            # Already charging. The start snapshot stands; keep following the
            # car's record, which restarts whenever charging restarts.
            self.open_charge_record, changed = track_charge_record(
                self.open_charge_record, snapshot
            )
            if getattr(self, "charge_paused_snapshot", None) is not None:
                # It was paused and has resumed. The pause itself is in the
                # car's record, which track_charge_record has just read.
                self.charge_paused_snapshot = None
                changed = True
            self._note_charge_progress(snapshot, True, stretch_s)
            self.open_charge_power = track_charge_power(
                getattr(self, "open_charge_power", None),
                snapshot.ts,
                power_kw,
                charging=True,
            )
            self.open_charge_input_power = track_charge_power(
                getattr(self, "open_charge_input_power", None),
                snapshot.ts,
                input_power_kw,
                charging=True,
            )
            return None, changed

        # Not charging. Remember this as the pre-charge baseline while the car
        # is plugged in, so a session opening on a later poll can reach back
        # to it. Cleared when unplugged so a snapshot from a previous session
        # can never leak into the next one.
        if self.open_charge is None:
            # A whole charge between two readings, neither of which saw it
            # charging (quiet hours, or a long polling interval). Also when
            # the car now says "waiting" rather than finished: an HS PHEV
            # reads Connecting after a charge that stopped short of full, and
            # the car's record shows that stretch ended. If it resumes later,
            # that is recorded as a charge of its own.
            unseen = reconstruct_unseen_charge(
                getattr(self, "idle_charge_reading", None),
                snapshot,
                capacity_kwh=capacity_kwh,
            )
            # Saved when they change, so a restart or reload doesn't lose the
            # reading a charge is measured from. @HarryFlatter, 10 Oct: the
            # integration reloaded at 14:58:02, mid solar top-up; the 14:44
            # reading (70.2 %) had never been saved, so the charge was measured
            # from its own first reading (71.3 %), gained nothing and was
            # dropped.
            new_pre = snapshot if is_plugged_in else None
            changed = _reading_differs(
                self.pre_charge_snapshot, new_pre
            ) or _reading_differs(getattr(self, "idle_charge_reading", None), snapshot)
            self.idle_charge_reading = snapshot
            self.pre_charge_snapshot = new_pre
            self.charge_paused_snapshot = None
            self.charge_stopped_snapshot = None
            self.charge_progress = None
            self.open_charge_power = None
            self.open_charge_input_power = None
            if unseen is not None:
                unseen = self._record(unseen, "charge")
                self.last_charge = unseen
                self.note_measured_charge(unseen)
                return unseen, True
            return None, changed

        # A charge is open and the car is not charging. Paused, or over?
        current = snapshot
        capacity_input = ({
            "value": capacity_kwh,
            "origin": snapshot.india_provenance.get("capacity_kwh", {"source": "unknown"}),
        } if getattr(snapshot, "india_provenance", None) is not None else None)
        end = snapshot
        paused = getattr(self, "charge_paused_snapshot", None)
        if charge_paused:
            if paused is None:
                self.charge_paused_snapshot = snapshot
                self._note_charge_progress(snapshot, False, None)
                self.open_charge_power = track_charge_power(
                    getattr(self, "open_charge_power", None), snapshot.ts, power_kw
                )
                self.open_charge_input_power = track_charge_power(
                    getattr(self, "open_charge_input_power", None), snapshot.ts, input_power_kw
                )
                return None, True
            waited = _duration_seconds(paused.ts, now_iso)
            if waited is not None and waited < CHARGE_PAUSE_MAX_SECONDS:
                self._note_charge_progress(snapshot, False, None)
                self.open_charge_power = track_charge_power(
                    getattr(self, "open_charge_power", None), snapshot.ts, power_kw
                )
                self.open_charge_input_power = track_charge_power(
                    getattr(self, "open_charge_input_power", None), snapshot.ts, input_power_kw
                )
                return None, False
            # It never resumed: the charge ended when it stopped.
            end = paused
        elif (
            paused is not None
            and paused.soc_pct is not None
            and snapshot.soc_pct is not None
            and snapshot.soc_pct < paused.soc_pct
        ):
            # Stopped, then unplugged (and perhaps driven) before this
            # reading: the reading taken when it stopped is the charge's end.
            end = paused
        snapshot = charge_end_from_stopped(
            getattr(self, "charge_stopped_snapshot", None), end
        )

        # The latest reading, not the one the charge is closed against, is
        # what a following charge would start from.
        self.pre_charge_snapshot = current if is_plugged_in else None
        self.idle_charge_reading = current
        self.charge_paused_snapshot = None
        self.charge_stopped_snapshot = None
        start = self.open_charge
        car_record = self.open_charge_record
        power_record = getattr(self, "open_charge_power", None)
        input_power_record = getattr(self, "open_charge_input_power", None)
        self.open_charge = None
        self.open_charge_record = None
        self.charge_progress = None
        self.open_charge_power = None
        self.open_charge_input_power = None

        age = _duration_seconds(start.ts, now_iso)
        if age is not None and age > MAX_OPEN_CHARGE_SECONDS:
            # A charge-stop we never saw. Abandon rather than invent a figure.
            return None, True

        charge = compute_charge_session(
            start,
            snapshot,
            capacity_kwh=capacity_kwh,
            car_record=car_record,
            power_record=power_record,
            input_power_record=input_power_record,
        )
        if charge is None:
            return None, True
        if capacity_input is not None:
            charge.setdefault("india_provenance", {})["capacity_kwh"] = capacity_input
        charge = self._record(charge, "charge")
        self.last_charge = charge
        self.note_capacity_sample(charge)
        self.note_measured_charge(charge)
        return charge, True

    def note_charge_stopped(self, snapshot: "ChargeSnapshot | None") -> bool:
        """The charging data is missing, but the car's status says the open
        charge has stopped: remember the first such reading, to close the
        charge against if the car has moved on by the time the charging data
        comes back (see charge_end_from_stopped). Returns True when stored.
        """
        snapshot = self._snapshot(snapshot)
        if (
            self.open_charge is None
            or snapshot is None
            or snapshot.soc_pct is None
            or getattr(self, "charge_stopped_snapshot", None) is not None
        ):
            return False
        self.charge_stopped_snapshot = snapshot
        return True

    def open(self, snapshot: TripSnapshot) -> bool:
        """Record the start-of-drive snapshot (synchronous). Returns True if a
        new trip was opened.

        If a trip is already open we keep the *earlier* start — a duplicate
        power-on shouldn't reset the odometer baseline mid-drive. Synchronous so
        two rapid polls can't both open (the second sees open_snapshot set).
        Callers persist via async_save afterwards.
        """
        snapshot = self._snapshot(snapshot)
        if self.open_snapshot is not None:
            return False
        self.open_snapshot = snapshot
        self.open_trip_unplugged = None
        return True

    def note_trip_reading(self, snapshot: TripSnapshot) -> None:
        """Remember a reading of the open trip taken with no cable in.

        Not a state change worth a save on its own: it moves on every poll of
        a drive and is stored whenever something else is.
        """
        snapshot = self._snapshot(snapshot)
        if self.open_snapshot is not None and snapshot is not None:
            self.open_trip_unplugged = snapshot

    def close(
        self,
        snapshot: TripSnapshot,
        *,
        capacity_kwh: float | None,
        tank_litres: float | None,
        is_electric: bool,
        is_combustion: bool,
        charging: bool = False,
        at_plug_in: bool = False,
    ) -> dict[str, Any] | None:
        """Close the open trip against ``snapshot`` and return the trip dict
        (synchronous). Returns None (and clears state) if there was no open trip
        or the pair didn't form a plausible trip. Callers persist afterwards.

        ``charging``: the car is already charging at this reading. Some cars
        stay "on" for minutes after parking, so the cable can go in, and the
        battery start to fill, before the power-off that closes the trip is
        seen (#407, @hoffeck's MG4: charging from 15:41:43, power-off seen at
        15:43:52). The battery level at the close is then higher than it was
        when the driving stopped -- on a DC charger higher than at the start
        of the trip -- and the energy used came out at nothing or less, so
        the trip had no efficiency. When charging, the level is taken from
        the last reading of this trip that had no cable in, if that is lower.
        The distance still comes from this reading: the car has not moved.

        ``at_plug_in``: the trip is being closed because the cable went in
        while the car was still on, rather than at power-off.
        """
        snapshot = self._snapshot(snapshot)
        start = self.open_snapshot
        before_charge = getattr(self, "open_trip_unplugged", None) or start
        self.open_snapshot = None
        self.open_trip_unplugged = None
        if start is None:
            return None

        end = snapshot
        soc_before_charge = False
        if (
            charging
            and snapshot.soc_pct is not None
            and before_charge.soc_pct is not None
            and before_charge.soc_pct < snapshot.soc_pct
        ):
            end = replace(snapshot, soc_pct=before_charge.soc_pct)
            if getattr(snapshot, "india_provenance", None) is not None:
                origin = (getattr(before_charge, "india_provenance", None) or {}).get("soc_pct", {
                    "source": "unknown", "measurement_time": None,
                })
                end.india_provenance = {
                    **getattr(snapshot, "india_provenance", None), "soc_pct": {**origin, "substitution": "before_charge"},
                }
            soc_before_charge = True

        trip = compute_completed_trip(
            start,
            end,
            baseline=self.since_charge_baseline,
            capacity_kwh=capacity_kwh,
            tank_litres=tank_litres,
            is_electric=is_electric,
            is_combustion=is_combustion,
            last_charge=self.last_charge,
        )
        if trip is not None:
            if at_plug_in:
                trip["closed_at_plug_in"] = True
            if soc_before_charge:
                trip["end_soc_before_charging"] = True
        # The real reading, not the adjusted one, is what the next trip and
        # the parked baseline start from.
        return self._finalise(trip, snapshot, start)

    def _finalise(
        self,
        trip: dict[str, Any] | None,
        end: TripSnapshot,
        start: TripSnapshot | None = None,
    ) -> dict[str, Any] | None:
        """Common tail for close / detect_missed_trip / force_close_if_stale:
        rebase the since-charge baseline to ``end``, mark ``end`` as the latest
        parked reading, store & fire the trip if one was produced.
        """
        if end.since_charge_km is not None:
            self.since_charge_baseline = {
                "since_charge_km": round(end.since_charge_km, 3),
                "since_charge_kwh": (
                    round(end.since_charge_kwh, 3)
                    if end.since_charge_kwh is not None
                    else 0.0
                ),
            }
            if getattr(end, "india_provenance", None) is not None:
                self.since_charge_baseline["india_provenance"] = getattr(end, "india_provenance", None)
        self.last_parked_snapshot = end
        if trip is not None:
            trip = self._record(trip, "trip")
            self.driving_since_charge = add_trip_to_driving_tally(
                getattr(self, "driving_since_charge", None), trip, start, end
            )
            self.last_trip = trip
            self._fire_event(trip)
        return trip

    def detect_missed_trip(
        self,
        snapshot: TripSnapshot,
        *,
        capacity_kwh: float | None,
        tank_litres: float | None,
        is_electric: bool,
        is_combustion: bool,
    ) -> dict[str, Any] | None:
        """Reconstruct a trip that was never seen live.

        Called on a parked poll when no trip is open. If the odometer has
        advanced since the last parked reading, a drive happened between polls
        (the car wasn't polled while powered). Records it as a retrospective
        trip — odometer distance, SOC-based energy, approximate timestamps — and
        advances the parked baseline. Returns the trip, or None when there was
        no baseline yet or no meaningful movement.
        """
        snapshot = self._snapshot(snapshot)
        start = self.last_parked_snapshot
        if (
            start is None
            or snapshot.odometer_km - start.odometer_km < MIN_RETRO_TRIP_KM
        ):
            # Nothing to reconstruct — just advance the parked baseline.
            self.last_parked_snapshot = snapshot
            return None
        trip = compute_completed_trip(
            start,
            snapshot,
            baseline=None,  # counters can't be trusted across the unseen gap
            capacity_kwh=capacity_kwh,
            tank_litres=tank_litres,
            is_electric=is_electric,
            is_combustion=is_combustion,
            last_charge=self.last_charge,
            retrospective=True,
        )
        return self._finalise(trip, snapshot, start)

    def force_close_if_stale(
        self,
        now_iso: str,
        snapshot: TripSnapshot | None,
        *,
        capacity_kwh: float | None,
        tank_litres: float | None,
        is_electric: bool,
        is_combustion: bool,
    ) -> dict[str, Any] | None:
        """Force-close a trip that has been open implausibly long.

        If the power-off poll was missed (or the car reports 'on' indefinitely),
        a trip can stay open forever and block all new trips. When the open trip
        is older than MAX_OPEN_TRIP_SECONDS, close it as a retrospective trip
        against the current reading (or abandon it, clearing state, if we have no
        reading). Returns the trip, or None if nothing was stale.
        """
        snapshot = self._snapshot(snapshot)
        if self.open_snapshot is None:
            return None
        age = _duration_seconds(self.open_snapshot.ts, now_iso)
        if age is None or age < MAX_OPEN_TRIP_SECONDS:
            return None
        start = self.open_snapshot
        self.open_snapshot = None
        self.open_trip_unplugged = None
        end = snapshot if snapshot is not None else start
        trip = compute_completed_trip(
            start,
            end,
            baseline=None,
            capacity_kwh=capacity_kwh,
            tank_litres=tank_litres,
            is_electric=is_electric,
            is_combustion=is_combustion,
            last_charge=self.last_charge,
            retrospective=True,
        )
        return self._finalise(trip, end, start)

    def _fire_event(self, trip: dict[str, Any]) -> None:
        try:
            self._hass.bus.async_fire(
                EVENT_TRIP_COMPLETED, {"vin": self._vin, **trip}
            )
        except Exception:  # noqa: BLE001 - event firing must never break a poll
            pass

    def fire_charge_event(self, charge: dict[str, Any]) -> None:
        """Fire mg_saic_charge_completed so automations can react to a finished
        charge (#262) — the same contract as the trip event."""
        try:
            self._hass.bus.async_fire(
                EVENT_CHARGE_COMPLETED, {"vin": self._vin, **charge}
            )
        except Exception:  # noqa: BLE001 - event firing must never break a poll
            pass
