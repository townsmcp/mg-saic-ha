# File: event.py

from homeassistant.components.event import EventEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN, LOGGER, SAIC_RETURN_CODE_UNREACHABLE
from .errors import is_vehicle_not_locked, return_code_of, saic_message_of
from .logic import command_rejection_advice, command_rejection_is_limit
from .utils import create_device_info
from .naming import use_translated_name

# Event types this entity can fire. Only types listed here may be triggered —
# attempting to fire any other type raises a ValueError (HA core enforces
# this in EventEntity._trigger_event).
EVENT_TYPE_COMMAND_ERROR = "command_error"
EVENT_TYPE_COMMAND_LIMIT_REACHED = "command_limit_reached"
EVENT_TYPE_VEHICLE_NOT_LOCKED = "vehicle_not_locked"
# SAIC refused the command (return code 8) without saying a limit was reached
# or that the vehicle isn't locked -- e.g. "Request failed. Please check the
# vehicle status and try again.(8)". Usually clears by itself.
EVENT_TYPE_COMMAND_REJECTED = "command_rejected"

EVENT_TYPES = [
    EVENT_TYPE_COMMAND_ERROR,
    EVENT_TYPE_COMMAND_LIMIT_REACHED,
    EVENT_TYPE_VEHICLE_NOT_LOCKED,
    EVENT_TYPE_COMMAND_REJECTED,
]

# SAIC return code -> plain-English explanation, so the Logbook shows readable
# text instead of the raw exception string.
#
# NOTE: return code 8 is ambiguous on its own — SAIC reuses it for the real
# remote-command limit, for a command rejected because the vehicle isn't
# locked ("Vehicle not locked...", #374, @stfvrg) and for other refusals
# that clear by themselves ("Request failed. Please check the vehicle status
# and try again.(8)"). Only SAIC's message tells them apart, so code 8 is
# deliberately NOT in this dict: see _code_8_reason.
_RETURN_CODE_REASONS = {
    SAIC_RETURN_CODE_UNREACHABLE: (  # 4
        "The car couldn't be reached — it may be asleep or out of signal. "
        "Please try again shortly."
    ),
}

_COMMAND_LIMIT_REASON = (
    "The remote-command limit was reached. Start the car with the physical "
    "key to reset it."
)

_VEHICLE_NOT_LOCKED_REASON = (
    "The vehicle is not locked. Lock it (key fob or iSmart app), then send "
    "the command again — no physical key start is needed for this."
)


def _code_8_reason(saic_message) -> str:
    """Plain-English reason for a code 8 refusal, from SAIC's own message.

    A limit is only reported when SAIC's message says so. Anything else
    quotes what SAIC said and gives the advice that message supports -- the
    same wording as the persistent notification (logic.command_rejection_advice).
    """
    if command_rejection_is_limit(saic_message):
        return _COMMAND_LIMIT_REASON
    advice = command_rejection_advice(saic_message)
    if saic_message:
        said = str(saic_message).strip()
        if not said.endswith((".", "!", "?", ")")):
            said += "."
        return f"SAIC rejected the command: {said} {advice}"
    return f"SAIC rejected the command. {advice}"


def _humanize_source(source: str) -> str:
    """Turn an internal source id into a readable action label.

    e.g. "Error setting HVAC mode" -> "Setting HVAC mode",
         "service.locking_vehicle" -> "Locking vehicle",
         "front_defrost" -> "Front defrost".
    """
    if not source:
        return "Remote command"
    text = str(source)
    if text.lower().startswith("error "):
        text = text[len("error "):]
    text = text.replace("service.", "").replace(".", " ").replace("_", " ").strip()
    if not text:
        return "Remote command"
    return text[:1].upper() + text[1:]


def _humanize_command_error(source: str, error: str) -> dict:
    """Build Logbook-ready attributes from a raw command failure.

    Backward-compatible: the original `source` and `error` keys are preserved
    (this event entity has existed since 1.0.5, so automations may read them),
    and the friendly `action`/`reason`/`code` keys are added alongside.
    """
    raw = str(error)
    low = raw.lower()
    # From SAIC's own return code where the error carries one (errors.py);
    # only parsed out of the text for errors that don't.
    code = return_code_of(error)

    if is_vehicle_not_locked(error):
        # Check this before the code-keyed dict below — same return code (8)
        # as the real command limit, different message, different fix (#374).
        code = 8
        reason = _VEHICLE_NOT_LOCKED_REASON
    elif code in _RETURN_CODE_REASONS:
        reason = _RETURN_CODE_REASONS[code]
    elif (
        code == 8
        or "too frequent" in low
        or "maximum number of remote commands" in low
    ):
        code = 8
        reason = _code_8_reason(saic_message_of(error) or raw)
    elif "timeout" in low or "timed out" in low:
        reason = "Timed out waiting for the SAIC servers. Please try again."
    elif low.startswith("battery heating declined:"):
        # The car's own reason, from its reply (#487).
        reason = raw.split(":", 1)[1].strip()
    elif "front defrost blocked" in low:
        reason = (
            "Front defrost was blocked because the air conditioning is already "
            "running."
        )
    elif code is not None:
        reason = f"The command failed (SAIC code {code}). Please try again."
    else:
        reason = "The command could not be completed. Please try again."

    # Original keys kept for backward compatibility; friendly keys added.
    attrs = {
        "source": source,
        "error": raw,
        "action": _humanize_source(source),
        "reason": reason,
    }
    if code is not None:
        attrs["code"] = code
    return attrs


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the MG SAIC command error event entity."""
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]
    client = hass.data[DOMAIN][entry.entry_id]

    if not coordinator.data.get("info"):
        LOGGER.error("Vehicle info is not available. Event entity cannot be set up.")
        return

    vin_info = coordinator.vin_info
    vin = vin_info.vin

    async_add_entities(
        [SAICMGCommandErrorEvent(coordinator, client, entry, vin_info, vin)]
    )


class SAICMGCommandErrorEvent(CoordinatorEntity, EventEntity):
    """Event entity that surfaces remote command failures in the HA Logbook.

    This is a passive, fire-and-forget complement to the persistent
    notifications raised for CommandsLimitReachedException and
    VehicleNotLockedException: the notification is for "needs user action
    now", while this event entity gives a queryable history of every command
    failure (including, but not limited to, command-limit-reached and
    vehicle-not-locked events) for later review in the Logbook or in
    automations.

    The coordinator calls record_command_error()/record_command_limit_reached()/
    record_vehicle_not_locked() on this entity directly; entities themselves
    don't need to know about this platform.
    """

    _attr_should_poll = False

    def __init__(self, coordinator, client, entry, vin_info, vin):
        """Initialize the command error event entity."""
        super().__init__(coordinator)
        self._client = client
        self._vin = vin
        self._vin_info = vin_info
        # The "command_errors" key names the entity (#535) and translates
        # its event attributes.
        use_translated_name(self, "Command Errors", key="command_errors")
        self._attr_unique_id = f"{entry.entry_id}_{vin}_command_errors_event"
        self._attr_icon = "mdi:alert-circle-outline"
        self._attr_event_types = EVENT_TYPES
        self._device_info = create_device_info(coordinator, entry.entry_id)

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """This entity is always available — it has no dependency on the
        latest coordinator poll succeeding, since it only reflects command
        outcomes, not vehicle telemetry."""
        return True

    async def async_added_to_hass(self):
        """Register this entity with the coordinator once added to HA."""
        await super().async_added_to_hass()
        self.coordinator.register_command_error_event_entity(self)

    async def async_will_remove_from_hass(self):
        """Deregister from the coordinator when removed."""
        self.coordinator.register_command_error_event_entity(None)
        await super().async_will_remove_from_hass()

    def record_command_error(self, source: str, error: str) -> None:
        """Fire a generic command_error event.

        Args:
            source: short identifier of what failed, e.g. "climate.set_hvac_mode"
            error: the error message/exception string
        """
        self._trigger_event(
            EVENT_TYPE_COMMAND_ERROR,
            _humanize_command_error(source, error),
        )
        self.async_write_ha_state()

    def record_command_limit_reached(self, source: str, saic_message=None) -> None:
        """Fire a command_limit_reached event.

        Args:
            source: short identifier of which command triggered the limit,
                e.g. "climate.set_hvac_mode"
            saic_message: SAIC's own words, if known -- included like
                command_rejected does (#470).
        """
        limit_message = (
            "Vehicle reached the maximum number of remote commands. "
            "Start the vehicle with the physical key to reset."
        )
        attrs = {
            # Original keys kept for backward compatibility.
            "source": source,
            "message": limit_message,
            # Friendly keys, consistent with command_error.
            "action": _humanize_source(source),
            "reason": limit_message,
            "code": 8,
        }
        if saic_message:
            attrs["saic_message"] = saic_message
        self._trigger_event(EVENT_TYPE_COMMAND_LIMIT_REACHED, attrs)
        self.async_write_ha_state()

    def record_command_rejected(self, source: str, saic_message=None) -> None:
        """Fire a command_rejected event.

        For a code 8 refusal where SAIC did not say a limit was reached (and
        it isn't the vehicle-not-locked case). Until this existed every such
        refusal fired command_limit_reached and told the user to start the
        car with the key -- on 2026-10-02 for "Request failed. Please check
        the vehicle status and try again.(8)", when the very next command
        was accepted 15 seconds later.

        Args:
            source: short identifier of which command was rejected.
            saic_message: SAIC's own words for the rejection, if known.
        """
        reason = _code_8_reason(saic_message)
        attrs = {
            "source": source,
            "message": reason,
            "action": _humanize_source(source),
            "reason": reason,
            "code": 8,
        }
        if saic_message:
            attrs["saic_message"] = saic_message
        self._trigger_event(EVENT_TYPE_COMMAND_REJECTED, attrs)
        self.async_write_ha_state()

    def record_vehicle_not_locked(self, source: str) -> None:
        """Fire a vehicle_not_locked event.

        SAIC returns the same code (8) as the remote-command limit for this,
        but with a different message ("Vehicle not locked...") and a
        different fix — see notify_vehicle_not_locked on the coordinator and
        VehicleNotLockedException in api.py (#374).

        Args:
            source: short identifier of which command was rejected, e.g.
                "climate.set_hvac_mode".
        """
        self._trigger_event(
            EVENT_TYPE_VEHICLE_NOT_LOCKED,
            {
                "source": source,
                "message": _VEHICLE_NOT_LOCKED_REASON,
                "action": _humanize_source(source),
                "reason": _VEHICLE_NOT_LOCKED_REASON,
                "code": 8,
            },
        )
        self.async_write_ha_state()
