# File: old_state_values.py
"""The Repair item listing automations and scripts that still use old state words.

From 2.0.0 the text sensors and selects report keys ("charging_ac") rather than
English words ("Charging (AC)"), see state_keys.py. An automation written
before still has the old word saved, and Home Assistant's editor shows the old
word and the new key's label exactly the same way, so it looks right and never
matches. @richjohnson1978-cmyk's MG4 (#544): his "slowest charge" automation
had `to: Charging (AC)` and stopped firing; only Edit in YAML showed why.

So once Home Assistant has started, and again whenever automations or scripts
are reloaded (saving one in the editor reloads them), every automation and
script is checked for an old word compared with one of this integration's
sensors or selects: a state trigger or condition's to/from/state, a
select_option's option, or a quoted old word in a template that names the
entity. Any found are listed in one Repair item, which goes once none are
left.

Which old words to look for comes from each entity's own options: the old
words in state_keys.LEGACY_VALUES whose keys it can report. So a capital "On"
is only looked for against an entity that reports "on".
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .const import DOMAIN, LOGGER
from .state_keys import LEGACY_VALUES

ISSUE_ID = "old_state_values_in_use"
DOCS_URL = (
    "https://github.com/townsmcp/mg-saic-ha/blob/main/docs/sensors.md"
    "#state-values-from-200"
)
# After Home Assistant has started (automations and scripts are loaded by
# then), and after a reload, before checking.
STARTUP_DELAY_S = 30
RELOAD_DELAY_S = 5
# The most listed by name; any more are counted.
MAX_LISTED = 15

_SCAN_HANDLE = "old_state_values_scan"
_VALUE_KEYS = ("to", "from", "state", "option")
_TEMPLATE_MARKS = ("{{", "{%")


def old_words_for(options: Iterable[Any] | None) -> frozenset[str]:
    """The old words an entity reporting ``options`` used to report."""
    keys = {o for o in (options or []) if isinstance(o, str)}
    return frozenset(old for old, key in LEGACY_VALUES.items() if key in keys and old != key)


def find_old_values(config: Any, watched: dict[str, frozenset[str]]) -> list[tuple[str, str]]:
    """Each (entity, old word) that ``config`` compares, in order found.

    ``watched`` maps an entity id (or entity registry id, which device actions
    use) to the old words to look for with it.
    """
    found: list[tuple[str, str]] = []
    if watched:
        _walk(config, watched, found)
    return list(dict.fromkeys(found))


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str)]
    return []


def _walk(node: Any, watched: dict[str, frozenset[str]], found: list) -> None:
    if isinstance(node, dict):
        ids = _strings(node.get("entity_id"))
        target = node.get("target")
        if isinstance(target, dict):
            ids += _strings(target.get("entity_id"))
        ours = [i for i in ids if i in watched]
        # With "attribute", to/from/state are an attribute's value, not the state.
        if ours and "attribute" not in node:
            values = [v for key in _VALUE_KEYS for v in _strings(node.get(key))]
            for key in ("data", "service_data"):
                data = node.get(key)
                if isinstance(data, dict):
                    values += _strings(data.get("option"))
            for entity in ours:
                found.extend((entity, v) for v in values if v in watched[entity])
        for value in node.values():
            _walk(value, watched, found)
    elif isinstance(node, (list, tuple)):
        for item in node:
            _walk(item, watched, found)
    elif isinstance(node, str) and any(mark in node for mark in _TEMPLATE_MARKS):
        for entity, words in watched.items():
            if not re.search(re.escape(entity) + r"(?![a-z0-9_])", node):
                continue
            found.extend(
                (entity, w) for w in sorted(words) if f"'{w}'" in node or f'"{w}"' in node
            )


def items_text(items: list[tuple[str, str]]) -> str:
    """The Repair item's list: one line per automation or script."""
    lines = [f"- {name} (`{entity_id}`)" for entity_id, name in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lines.append(f"- … (+{len(items) - MAX_LISTED})")
    return "\n".join(lines)


def _watched_entities(hass) -> dict[str, frozenset[str]]:
    """This integration's sensors and selects that report keys, by entity id
    and by registry id, with the old words for each."""
    from homeassistant.helpers import entity_registry as er

    watched: dict[str, frozenset[str]] = {}
    for reg in list(er.async_get(hass).entities.values()):
        if reg.platform != DOMAIN or reg.domain not in ("sensor", "select"):
            continue
        state = hass.states.get(reg.entity_id)
        options = (state.attributes.get("options") if state is not None else None) or (
            (reg.capabilities or {}).get("options")
        )
        words = old_words_for(options)
        if words:
            watched[reg.entity_id] = words
            watched[reg.id] = words
    return watched


def _automations_and_scripts(hass):
    """(entity id, name, stored config) of every loaded automation and script."""
    for domain in ("automation", "script"):
        component = hass.data.get(domain)
        for entity in list(getattr(component, "entities", None) or []):
            config = getattr(entity, "raw_config", None)
            entity_id = getattr(entity, "entity_id", None)
            if not config or not entity_id:
                continue
            state = hass.states.get(entity_id)
            name = (state.attributes.get("friendly_name") if state is not None else None) or entity_id
            yield entity_id, name, config


def async_check_old_state_values(hass) -> list[tuple[str, str]]:
    """Check now, and show or clear the Repair item. Returns what was found."""
    from homeassistant.helpers import issue_registry as ir

    watched = _watched_entities(hass)
    items = []
    for entity_id, name, config in _automations_and_scripts(hass):
        hits = find_old_values(config, watched)
        if hits:
            LOGGER.info(
                "%s still compares with old state words (from before 2.0.0): %s",
                entity_id,
                ", ".join(f"{word!r} for {entity}" for entity, word in hits),
            )
            items.append((entity_id, name))
    if items:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_ID,
            translation_placeholders={"items": items_text(items), "docs_url": DOCS_URL},
            learn_more_url=DOCS_URL,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)
    return items


def _schedule_check(hass, delay: float) -> None:
    """Check after ``delay``, once however many cars or reloads ask for it."""
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_call_later

    domain = hass.data.setdefault(DOMAIN, {})
    pending = domain.pop(_SCAN_HANDLE, None)
    if pending is not None:
        pending()

    # @callback: run in the event loop, not a worker thread.
    @callback
    def _run(_now=None) -> None:
        domain.pop(_SCAN_HANDLE, None)
        try:
            async_check_old_state_values(hass)
        except Exception:  # noqa: BLE001 - a notice must never break the integration
            LOGGER.debug("Checking automations for old state words failed", exc_info=True)

    domain[_SCAN_HANDLE] = async_call_later(hass, delay, _run)


def async_setup_old_state_values_check(hass, entry) -> None:
    """Check once Home Assistant has started, and after automations or scripts
    are reloaded, for as long as ``entry`` is loaded."""
    from homeassistant.const import EVENT_CALL_SERVICE, EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import callback

    @callback
    def _on_started(_event) -> None:
        _schedule_check(hass, STARTUP_DELAY_S)

    if getattr(hass, "is_running", False):
        _schedule_check(hass, STARTUP_DELAY_S)
    else:
        unsub_started = hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_started)

        @callback
        def _forget_started() -> None:
            # Calling it after it has fired logs an error, so only before.
            if not getattr(hass, "is_running", False):
                unsub_started()

        entry.async_on_unload(_forget_started)

    @callback
    def _on_service_call(event) -> None:
        data = getattr(event, "data", None) or {}
        if data.get("domain") in ("automation", "script") and data.get("service") == "reload":
            _schedule_check(hass, RELOAD_DELAY_S)

    entry.async_on_unload(hass.bus.async_listen(EVENT_CALL_SERVICE, _on_service_call))
