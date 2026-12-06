# File: quiet_hours.py
"""Quiet hours: no live polls overnight, only reads of SAIC's stored status.

Every poll asks the car itself for a live reading, so the car wakes to answer.
On an MGS6 that shows as a dip on a monitor fitted to the 12 V battery at
every poll; on an MG HS PHEV charging on a myenergi zappi, owners see the
headlights and brake lights come on at every poll while it charges (#269).

SAIC also keeps a copy of the car's last status (see cached_status.py), and
reading that does not contact the car. Tested on an MGS6, 6-7 Oct 2026:

- 28 reads, no 12 V dip at any of them.
- The car updates the copy by itself when it is plugged in and when a charge
  starts (to the second), when it is switched off after a drive, and about
  every 4 hours while parked. Not during a charge, and not for an unlock.
- The copy carries a "charging now" flag, ``extendedData2``: 1 while
  charging, 0 otherwise. In @HarryFlatter's HS PHEV logs the same field in
  the live status is 1 exactly while the car is charging.
- 3 reads in 28 came back with nonsense values, so only the time and the
  charging flag are used.

An MG HS PHEV is different (@HarryFlatter, 11 Oct 2026, zappi; @paulfcarney-
ship-it, 10 Oct, granny charger): it writes the copy when the charge starts
(00:30:09, to the second) but before it is charging, so the flag is still 0,
and does not write again until well after the charge. So a rewrite of the
copy while the car is plugged in, short of its target, also counts as "a
charge may have started".

So, between a start and an end time the owner sets, while the Live Polling
switch is off and the car is switched off:

- each scheduled poll becomes a read of the stored copy instead;
- when that read shows a charge has started since the last live poll -- the
  flag on, or the copy rewritten while plugged in and short of the target --
  one live poll records it (and, on an HS, flashes the lights once);
- one live poll when the charge should have finished, from the car's own
  "time remaining" or the battery level, target and power. Owners report the
  lights only flash while charging, so by then it normally will not. If the
  car has not finished (a smart tariff pausing it), nothing more is asked
  until the charging flag shows it has started again;
- at the end time Live Polling comes back on, with one live poll to catch up.

With a charger status entity picked (CONF_QUIET_CHARGER_ENTITY), the charger
says when: one live poll the moment it starts charging, one once it has
stopped for CHARGER_STOP_SETTLE, and the stored copy is only the fallback.
With CONF_CHARGER_ALL_DAY ticked as well, the charger is followed the same
way outside quiet hours, so a short daytime charge isn't missed between two
scheduled polls.

A car switched on during quiet hours is polled as normal, and a refresh the
owner asks for (Update Vehicle Data) always reaches the car.

No Home Assistant imports: the coordinator does the scheduling, and this is
testable directly.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any, Optional

CONF_QUIET_HOURS = "quiet_hours"
CONF_QUIET_HOURS_START = "quiet_hours_start"
CONF_QUIET_HOURS_END = "quiet_hours_end"
# An optional entity from the owner's charger (a zappi, Ohme or Pod Point
# status, say) that says when the car is charging. The car never tells SAIC
# when a charge starts, and an HS PHEV flashes its lights at every live poll
# while charging -- but it also flashes them by itself as a charge starts.
# Polling the moment the charger says "charging" lands inside that flash, and
# polling once it has stopped lands after the car has: no extra flashes
# (@HarryFlatter, #269, from his security camera on 13 Oct).
CONF_QUIET_CHARGER_ENTITY = "quiet_charging_charger_entity"
# Follow that charger outside quiet hours too: one live poll when it starts
# charging and one once it has stopped, at any time of day. Off unless ticked,
# because on an HS each of those polls flashes the lights. @HarryFlatter's
# HS PHEV on Intelligent Octopus Go, 22 Nov 2026 (#488): a dispatch charge
# from 20:31 to 20:55 fell between two hourly polls (19:46 and 21:01), and his
# zappi was only followed from 23:00 to 06:00, so it was never seen.
CONF_CHARGER_ALL_DAY = "charger_entity_all_day"
# How long the charger must say "not charging" before the "finished" poll, so
# a charger's brief pauses (a zappi's one-minute "Waiting for EV") don't
# each cost a poll.
CHARGER_STOP_SETTLE = timedelta(minutes=2)
# A charger that was offline for at least this long and comes back saying
# "charging" has started a charge. James's Ohme Go, Dec 2026: it sleeps when
# idle, so every charge started straight from "unavailable" (unavailable at
# 04:51, charging at 22:30), and the start was never followed. A blip, or Home
# Assistant starting, is far shorter, and still isn't taken as a change.
CHARGER_ASLEEP_MIN = timedelta(minutes=10)
# A charger saying "charging" when the car was full at a live reading this
# recent doesn't cost a poll, and nor does the stop after it. @HarryFlatter's
# HS PHEV, 14 Oct 2026: his zappi said "Charging" for about a minute at 04:36,
# half an hour after the 04:07 poll had found the car at 100%, and the start
# and stop polls that followed could each have flashed the lights.
FULL_READING_MAX_AGE = timedelta(hours=2)
# The Live Polling switch's state, and when it was last set (ISO, UTC), so it
# survives a restart.
CONF_QUIET_HOURS_LIVE_POLLING = "quiet_hours_live_polling"
CONF_QUIET_HOURS_LIVE_POLLING_AT = "quiet_hours_live_polling_at"

DEFAULT_QUIET_HOURS_START = time(hour=22, minute=0)
DEFAULT_QUIET_HOURS_END = time(hour=7, minute=0)

# Added to the expected finish so the check lands after the charge, not on
# its last minutes (when an HS would still be charging, and flashing): this,
# or FINISH_CHECK_MARGIN_SHARE of the time remaining if that is longer. The
# car's own estimate runs short: @HarryFlatter's HS, 13 Oct, said 39 minutes
# to go at 00:39 and finished at 01:38, 20 minutes late, after a zappi pause
# and the slow last few %. With 15 minutes the check found it still charging.
FINISH_CHECK_MARGIN = timedelta(minutes=30)
FINISH_CHECK_MARGIN_SHARE = 0.25
# Never sooner than this after the poll that worked it out.
FINISH_CHECK_MIN = timedelta(minutes=15)
# When nothing says how long the charge will take.
FINISH_CHECK_FALLBACK = timedelta(hours=2)
# Finish checks timed from an older charging reading, because the latest
# charging request failed (#269: a Cyberster often doesn't answer it). Two:
# the one Quiet Charging starts with, and one retry. After that it waits for
# the end time, rather than waking a car that keeps not answering.
MAX_FINISH_CHECKS_FROM_OLD_READING = 2
# Below this the "power" is a car waiting, not charging, and gives no estimate.
MIN_CHARGING_POWER_KW = 0.3
# A live poll writes the stored copy too, a second or two after the status it
# returns (HS PHEV: 22:40:31 returned, 22:40:33 stored). A copy no newer than
# this after the last live status is that poll's own write, not news.
STORED_REWRITE_MARGIN_S = 120


def parse_hhmm(value: Any, default: time) -> time:
    """A stored "HH:MM" (or "HH:MM:SS") as a time; ``default`` if unusable."""
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if not isinstance(value, str):
        return default
    parts = value.strip().split(":")
    if len(parts) not in (2, 3):
        return default
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return default
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return default
    return time(hour=hour, minute=minute)


def format_hhmm(value: time) -> str:
    """The form a time is stored in."""
    return f"{value.hour:02d}:{value.minute:02d}"


def quiet_all_day(start: time, end: time) -> bool:
    """Equal start and end times: Quiet Charging all day, with no flips.

    From 2.0.0-beta08. @Kappa71's MG4 Urban (#269) set 00:00 to 00:00 to
    stop every wake-up -- each one closes the HV contactors and cycles the
    grille shutter. Equal times used to mean no window, yet both timers still
    fired at that minute: Quiet Charging went off with a catch-up live poll
    and straight back on, waking the car every midnight. Had they fired the
    other way round, it would have been left off, polling as normal all day.
    """
    return start.replace(tzinfo=None) == end.replace(tzinfo=None)


def in_quiet_window(now: time, start: time, end: time) -> bool:
    """Whether ``now`` (local time of day) falls between start and end.

    The window usually crosses midnight (22:00 to 07:00). It includes the
    start and excludes the end. Equal start and end means all day (see
    quiet_all_day).
    """
    now = now.replace(second=0, microsecond=0, tzinfo=None)
    start = start.replace(tzinfo=None)
    end = end.replace(tzinfo=None)
    if start == end:
        return True
    if start < end:
        return start <= now < end
    return now >= start or now < end


def last_scheduled_flip(
    now: datetime, start: time, end: time
) -> Optional[tuple[datetime, bool]]:
    """The most recent start or end time at or before ``now``, and its state.

    ``now`` is local and timezone-aware. The state is what that time sets
    Live Polling to: off at the start, on at the end. None when the times
    are equal (all day): nothing ever flips it.
    """
    if start == end:
        return None
    flips = []
    for days_back in (0, 1):
        day = (now - timedelta(days=days_back)).date()
        for at, state in ((start, False), (end, True)):
            moment = datetime.combine(day, at.replace(tzinfo=None), tzinfo=now.tzinfo)
            if moment <= now:
                flips.append((moment, state))
    return max(flips, key=lambda flip: flip[0]) if flips else None


def live_polling_after_restart(
    saved_on: Any,
    saved_at: Optional[datetime],
    now: datetime,
    start: time,
    end: time,
) -> bool:
    """Live Polling after a restart: as it was left, unless a flip was missed.

    ``saved_on`` / ``saved_at``: the switch's state and when it was set, as
    saved. ``now``: local, timezone-aware. Switched on by hand at 23:30 and
    Home Assistant restarting at 01:00, it stays on. Restarting after the end
    time has passed since, it takes the end time's state; with nothing saved,
    whatever the clock says.
    """
    from_clock = not in_quiet_window(now.time(), start, end)
    if not isinstance(saved_on, bool) or saved_at is None:
        return from_clock
    if saved_at.tzinfo is None or saved_at > now:
        return from_clock
    flip = last_scheduled_flip(now, start, end)
    if flip is not None and flip[0] > saved_at:
        return flip[1]
    return saved_on


def parse_saved_at(value: Any) -> Optional[datetime]:
    """A saved ISO timestamp as an aware datetime, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def charger_says_charging(state: Any) -> Optional[bool]:
    """Whether the charger entity's state means the car is charging.

    ``on`` (a binary sensor) or ``charging`` in any capitalisation (zappi
    "Charging", Ohme and Pod Point "charging"). None when there is no usable
    state (unknown, unavailable, missing), so a charger dropping off the
    network is not taken as the charge ending.
    """
    if not isinstance(state, str):
        return None
    value = state.strip().lower()
    if value in ("", "unknown", "unavailable", "none"):
        return None
    return value in ("on", "charging")


def charger_woke_charging(old_state: Any, new_state: Any) -> bool:
    """Whether the charger came back from offline saying "charging" after at
    least CHARGER_ASLEEP_MIN (a charger that sleeps between charges).

    Needs a real previous state that was unknown or unavailable, and both
    states' change times; anything less isn't taken as a charge starting.
    """
    if old_state is None or new_state is None:
        return False
    old_value = getattr(old_state, "state", None)
    if not isinstance(old_value, str) or old_value.strip().lower() not in ("unavailable", "unknown"):
        return False
    if charger_says_charging(getattr(new_state, "state", None)) is not True:
        return False
    went = getattr(old_state, "last_changed", None)
    came = getattr(new_state, "last_changed", None)
    if not isinstance(went, datetime) or not isinstance(came, datetime):
        return False
    try:
        return came - went >= CHARGER_ASLEEP_MIN
    except TypeError:  # one naive, one aware
        return False


def stored_charging_flag(summary: Optional[dict]) -> Optional[int]:
    """The stored copy's "charging now" flag (1/0), or None if absent."""
    fields = (summary or {}).get("fields") or {}
    flag = fields.get("extendedData2")
    if isinstance(flag, bool) or not isinstance(flag, int):
        return None
    return flag


def stored_lock_status(summary: Optional[dict]) -> Optional[int]:
    """The stored copy's lock state (1 locked, 0 unlocked), or None."""
    fields = (summary or {}).get("fields") or {}
    value = fields.get("lockStatus")
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
        return None
    return value


def stored_status_epoch(reply: Any) -> Optional[int]:
    """When SAIC last heard from the car (the reply's statusTime), or None."""
    raw = getattr(reply, "statusTime", None) if reply is not None else None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return int(raw)
    return None


def stored_charge_started(
    flag: Optional[int],
    stored_epoch: Optional[int],
    *,
    known_charging: bool,
    last_live_status_epoch: Optional[int],
    already_polled_epoch: Optional[int] = None,
) -> bool:
    """Whether the stored copy says a charge has started that we have not seen.

    The flag must be on, the integration must not already think the car is
    charging, and the copy must be newer than the status the last live poll
    returned -- so a flag left over from before that poll can't fire it again
    -- and than any copy a live poll has already been spent on.
    """
    if flag != 1 or known_charging or stored_epoch is None:
        return False
    if already_polled_epoch is not None and stored_epoch <= already_polled_epoch:
        return False
    if last_live_status_epoch is None:
        return True
    return stored_epoch > last_live_status_epoch


def stored_rewrite_while_plugged(
    stored_epoch: Optional[int],
    *,
    known_charging: bool,
    plugged_in: bool,
    last_live_status_epoch: Optional[int],
    already_polled_epoch: Optional[int],
    soc_pct: Optional[float],
    target_pct: Optional[float],
    lock_changed: bool = False,
) -> bool:
    """Whether the car has rewritten the stored copy as a charge may start.

    An MG HS PHEV writes the copy at the moment a charge starts, but with the
    charging flag still 0. So: plugged in, not already known to be charging,
    short of its target (a full car has nothing to charge, and its routine
    reports every few hours are not news), and a copy newer than both the
    last live status (beyond that poll's own write) and any copy a live poll
    has already been spent on.

    ``lock_changed``: the copy's lock state differs from the last live
    poll's. Counts instead of "plugged in" for a car Home Assistant last saw
    unplugged: @paulfcarney-ship-it's HS PHEV, 11 Oct, last polled unplugged
    and locked at 18:52, plugged in at 19:02 after quiet charging started --
    the copy written then said unlocked. A routine report doesn't change the
    lock state.
    """
    if known_charging or stored_epoch is None:
        return False
    if not (plugged_in or lock_changed):
        return False
    if already_polled_epoch is not None and stored_epoch <= already_polled_epoch:
        return False
    if (
        last_live_status_epoch is not None
        and stored_epoch <= last_live_status_epoch + STORED_REWRITE_MARGIN_S
    ):
        return False
    numbers = (soc_pct, target_pct)
    if all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in numbers
    ) and soc_pct >= target_pct:
        return False
    return True


# The car's "no time remaining yet" figure. chrgngRmnngTime is a 10-bit field.
REMAINING_TIME_NO_VALUE = 1023


def car_remaining_minutes(remaining_minutes: Any, valid_flag: Any) -> Optional[float]:
    """The car's own time remaining (minutes), or None when it hasn't got one.

    It says "no value" with 1023 and the validity flag ``chrgngRmnngTimeV``
    set to 1: on @HarryFlatter's HS PHEV 8 seconds into a charge (3 Nov 2026),
    and after a charge has finished.
    """
    if valid_flag not in (None, 0):
        return None
    if (
        not isinstance(remaining_minutes, (int, float))
        or isinstance(remaining_minutes, bool)
        or not 0 <= remaining_minutes < REMAINING_TIME_NO_VALUE
    ):
        return None
    return float(remaining_minutes)


def remaining_charge_time(
    *,
    remaining_minutes: Any = None,
    remaining_valid_flag: Any = None,
    soc_pct: Optional[float] = None,
    target_pct: Optional[float] = None,
    capacity_kwh: Optional[float] = None,
    power_kw: Optional[float] = None,
) -> Optional[timedelta]:
    """How long the charge in progress should take to finish, or None.

    The car's own figure (``chrgngRmnngTime``, minutes) when it gives one: it
    marks "no value" with 1023 and the validity flag ``chrgngRmnngTimeV`` set
    to 1. Otherwise the battery left to fill at the power going in now.
    """
    from_car = car_remaining_minutes(remaining_minutes, remaining_valid_flag)
    if from_car is not None and from_car > 0:
        return timedelta(minutes=from_car)
    numbers = (soc_pct, target_pct, capacity_kwh, power_kw)
    if any(
        not isinstance(v, (int, float)) or isinstance(v, bool) for v in numbers
    ):
        return None
    if power_kw < MIN_CHARGING_POWER_KW or capacity_kwh <= 0:
        return None
    left_pct = target_pct - soc_pct
    if left_pct <= 0:
        return timedelta(0)
    return timedelta(hours=left_pct / 100.0 * capacity_kwh / power_kw)


def full_at_recent_reading(
    soc_pct: Optional[float],
    target_pct: Optional[float],
    reading_epoch: Optional[int],
    now_epoch: float,
) -> bool:
    """True when the last live reading, under FULL_READING_MAX_AGE old,
    found the battery at or above its target (100% with no target)."""
    if soc_pct is None or reading_epoch is None:
        return False
    if soc_pct < (target_pct if target_pct is not None else 100.0):
        return False
    age = now_epoch - reading_epoch
    # A few minutes the other way allows for the car's clock.
    return -300 <= age <= FULL_READING_MAX_AGE.total_seconds()


def finish_check_delay(remaining: Optional[timedelta]) -> timedelta:
    """How long to wait before the "has it finished?" poll."""
    if remaining is None:
        return FINISH_CHECK_FALLBACK
    margin = max(FINISH_CHECK_MARGIN, remaining * FINISH_CHECK_MARGIN_SHARE)
    return max(remaining + margin, FINISH_CHECK_MIN)
