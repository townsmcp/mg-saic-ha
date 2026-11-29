# File: state_values_issue.py
"""The Repair item telling owners who upgrade to 2.0.0 that state values changed.

From 2.0.0 the text sensors and selects report translation keys
("charging_ac", "low") rather than English words ("Charging (AC)", "Low"),
so they can be shown in the owner's language (state_keys.py). Dashboards read
the same in English, but an automation or template comparing against the old
words stops matching. Cars set up before 2.0.0 are migrated once (config entry
minor version 1 -> 2), and the migration raises this item; new installs never
see it. Submitting the item (repairs.py) clears it.

Kept apart from repairs.py (which Home Assistant loads for the fix flow) so the
integration's setup does not need the Repairs component to import.
"""

from __future__ import annotations

from .const import DOMAIN

ISSUE_ID = "state_values_changed"
DOCS_URL = (
    "https://github.com/townsmcp/mg-saic-ha/blob/main/docs/sensors.md"
    "#state-values-from-200"
)


def async_create_state_values_issue(hass) -> None:
    """Show the item (once for the install, however many cars)."""
    from homeassistant.helpers import issue_registry as ir

    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_ID,
        translation_placeholders={"docs_url": DOCS_URL},
        learn_more_url=DOCS_URL,
    )
