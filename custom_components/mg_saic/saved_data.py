"""The car's last status and charging data, saved across restarts.

After a restart the integration knows nothing about the car until the car
answers. James's MGS6, 15 Oct 2026: Home Assistant restarted at 12:43 while
the car wasn't answering (the iSmart app said "Vehicle not responding" too),
and the lock, climate, doors, windows, battery level, range, mileage and the
rest stayed unavailable until it did, because the last values only lived in
memory.

So the last status and charging replies the car gave are kept in the
integration's storage, and shown at startup when the car doesn't answer.
Data Freshness still says the figures aren't current; the next poll that
gets an answer replaces them.

The replies are the SAIC client's dataclasses; they are stored as plain
dicts with their class, and rebuilt the way the client builds them from the
API's JSON (dacite).
"""

from __future__ import annotations

import dataclasses
import importlib
from datetime import datetime, timedelta
from typing import Any

# How much older than the saved status the saved charging reply may be and
# still be shown at startup: the same poll, give or take a slow charging
# request. Anything older is from before the charging request started failing
# (#546).
SAVED_CHARGING_MAX_GAP = timedelta(minutes=10)


def encode_vehicle_data(reply: Any) -> dict[str, Any] | None:
    """A storable form of one reply, or None if it isn't a dataclass."""
    if reply is None or not dataclasses.is_dataclass(reply) or isinstance(reply, type):
        return None
    cls = type(reply)
    return {
        "type": f"{cls.__module__}:{cls.__qualname__}",
        "data": dataclasses.asdict(reply),
    }


def decode_vehicle_data(saved: dict[str, Any] | None) -> Any:
    """Rebuild a reply saved by encode_vehicle_data, or None if it can't be."""
    if not isinstance(saved, dict):
        return None
    type_name = saved.get("type")
    data = saved.get("data")
    if not isinstance(type_name, str) or ":" not in type_name or not isinstance(data, dict):
        return None
    module_name, _, qualname = type_name.partition(":")
    try:
        import dacite

        target: Any = importlib.import_module(module_name)
        for part in qualname.split("."):
            target = getattr(target, part)
        if not dataclasses.is_dataclass(target):
            return None
        return dacite.from_dict(target, data)
    except Exception:  # noqa: BLE001 - a bad save must never break setup
        return None


def saved_charging_is_current(saved: dict[str, Any] | None) -> bool:
    """Whether the saved charging reply came with the saved status.

    Each save keeps the time the charging reply itself came
    (``charging_saved_at``): when the charging request fails, the last reply is
    carried forward while the status moves on. A charging reply more than
    SAVED_CHARGING_MAX_GAP older than the status isn't current. Nor is one
    saved before that time was kept (2.0.0 and earlier), since its age can't be
    told (#546: an HS PHEV showed a 73.6% saved mid-charge days earlier after
    every restart).
    """
    if not isinstance(saved, dict):
        return False
    status_at = _parse_time(saved.get("saved_at"))
    charging_at = _parse_time(saved.get("charging_saved_at"))
    if status_at is None or charging_at is None:
        return False
    return status_at - charging_at <= SAVED_CHARGING_MAX_GAP


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None
