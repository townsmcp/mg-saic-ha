"""The Repair item listing automations that still use the pre-2.0.0 state words.

@richjohnson1978-cmyk's MG4 (#544): his "MG4 - Slowest charge to hit target"
automation had `to: Charging (AC)` saved from before 2.0.0. The editor shows
that the same way as the new `charging_ac`, so it looked right but never
fired; only Edit in YAML showed the old word.
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import test_setup_and_config_flow  # noqa: F401 - installs the Home Assistant stubs

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "mg_saic"
_spec = importlib.util.spec_from_file_location("mg_saic.old_state_values", PKG / "old_state_values.py")
OSV = importlib.util.module_from_spec(_spec)
sys.modules["mg_saic.old_state_values"] = OSV
_spec.loader.exec_module(OSV)
STATE_KEYS = sys.modules["mg_saic.state_keys"]

CHARGING = "sensor.outside_mg_mg4_electric_charging_status"
LIMIT = "select.outside_mg_mg4_electric_charging_current_limit"
SEAT = "select.mg_mgs6_ev_heated_seat_front_right_level"
WATCHED = {
    CHARGING: OSV.old_words_for(STATE_KEYS.CHARGING_STATUS_OPTIONS),
    LIMIT: OSV.old_words_for(STATE_KEYS.CURRENT_LIMIT_OPTIONS),
    SEAT: OSV.old_words_for(STATE_KEYS.SEAT_LEVEL_OPTIONS),
}

# Rich's automation as it was before he fixed it (trimmed).
RICH_BEFORE = {
    "alias": "MG4 - Slowest charge to hit target",
    "triggers": [{"trigger": "state", "entity_id": [CHARGING], "to": ["Charging (AC)"], "from": None}],
    "conditions": [{"condition": "state", "entity_id": "device_tracker.mg4", "state": "home"}],
    "actions": [{
        "action": "select.select_option",
        "target": {"entity_id": LIMIT},
        "data": {"option": "{{ chosen_option }}"},
    }],
}


class OldWordsTests(unittest.TestCase):
    def test_from_the_entitys_own_options(self):
        self.assertIn("Charging (AC)", WATCHED[CHARGING])
        self.assertIn("Not Charging", WATCHED[CHARGING])
        self.assertNotIn("Low", WATCHED[CHARGING])
        self.assertEqual(WATCHED[LIMIT], {"0A (Ignore)", "6A", "8A", "16A", "Max"})
        self.assertEqual(WATCHED[SEAT], {"Off", "Low", "Medium", "High"})

    def test_nothing_for_an_entity_without_options(self):
        self.assertEqual(OSV.old_words_for(None), frozenset())
        self.assertEqual(OSV.old_words_for([1, 2]), frozenset())


class FindTests(unittest.TestCase):
    def test_richs_trigger(self):
        self.assertEqual(OSV.find_old_values(RICH_BEFORE, WATCHED), [(CHARGING, "Charging (AC)")])

    def test_richs_fixed_automation_is_clean(self):
        fixed = json.loads(json.dumps(RICH_BEFORE))
        fixed["triggers"][0]["to"] = ["charging_ac", "charging"]
        self.assertEqual(OSV.find_old_values(fixed, WATCHED), [])

    def test_a_plain_string_trigger_and_from(self):
        config = {"triggers": [{"trigger": "state", "entity_id": CHARGING, "from": "Plugged In", "to": "charging_ac"}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [(CHARGING, "Plugged In")])

    def test_a_state_condition(self):
        config = {"conditions": [{"condition": "state", "entity_id": SEAT, "state": ["Low", "Medium"]}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [(SEAT, "Low"), (SEAT, "Medium")])

    def test_a_select_option_action(self):
        config = {"sequence": [{"action": "select.select_option", "target": {"entity_id": [LIMIT]},
                                "data": {"option": "16A"}}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [(LIMIT, "16A")])

    def test_an_old_service_call_style(self):
        config = {"sequence": [{"service": "select.select_option", "entity_id": SEAT,
                                "service_data": {"option": "High"}}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [(SEAT, "High")])

    def test_a_device_action_by_registry_id(self):
        watched = dict(WATCHED, **{"0c94a65e16abc38583adf5b80651ad61": WATCHED[SEAT]})
        config = {"actions": [{"type": "select_option", "device_id": "d1", "domain": "select",
                               "entity_id": "0c94a65e16abc38583adf5b80651ad61", "option": "Low"}]}
        self.assertEqual(OSV.find_old_values(config, watched),
                         [("0c94a65e16abc38583adf5b80651ad61", "Low")])

    def test_templates(self):
        config = {
            "conditions": [{"condition": "template", "value_template":
                            f"{{{{ is_state('{CHARGING}', 'Charging (AC)') }}}}"}],
            "actions": [{"if": [{"condition": "template", "value_template":
                                 f'{{{{ states("{SEAT}") == "Off" }}}}'}]}],
        }
        self.assertEqual(OSV.find_old_values(config, WATCHED),
                         [(CHARGING, "Charging (AC)"), (SEAT, "Off")])

    def test_a_template_with_new_values_is_clean(self):
        # James's precondition script after beta19.
        config = {"sequence": [{"action": "select.select_option", "target": {"entity_id": SEAT},
                                "data": {"option": "{% set opts = state_attr('" + SEAT + "', 'options') or [] %}"
                                         "{{ seat_level if seat_level in opts else seat_level | lower }}"}}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [])

    def test_other_entities_and_plain_text_are_ignored(self):
        config = {
            "alias": "Charging (AC) reminder",
            "description": f"Uses {CHARGING} being 'Charging (AC)'",
            "triggers": [{"trigger": "state", "entity_id": "input_select.mode", "to": "Low"}],
            "actions": [{"action": "notify.phone", "data": {"message": "Charging (AC)"}}],
        }
        self.assertEqual(OSV.find_old_values(config, WATCHED), [])

    def test_an_attribute_trigger_is_not_the_state(self):
        config = {"triggers": [{"trigger": "state", "entity_id": CHARGING, "attribute": "x", "to": "Charging"}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [])

    def test_a_longer_entity_id_in_a_template_isnt_ours(self):
        config = {"value_template": f"{{{{ is_state('{SEAT}_2', 'Low') }}}}"}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [])

    def test_the_new_keys_never_match(self):
        config = {"triggers": [{"entity_id": CHARGING, "to": list(STATE_KEYS.CHARGING_STATUS_OPTIONS)}]}
        self.assertEqual(OSV.find_old_values(config, WATCHED), [])


class ItemsTextTests(unittest.TestCase):
    def test_one_line_each(self):
        self.assertEqual(
            OSV.items_text([("automation.slowest_charge", "MG4 - Slowest charge to hit target")]),
            "- MG4 - Slowest charge to hit target (`automation.slowest_charge`)",
        )

    def test_long_lists_are_counted(self):
        items = [(f"automation.a{i}", f"A{i}") for i in range(OSV.MAX_LISTED + 3)]
        lines = OSV.items_text(items).splitlines()
        self.assertEqual(len(lines), OSV.MAX_LISTED + 1)
        self.assertEqual(lines[-1], "- … (+3)")


def _hass(automations, scripts=(), entities=None):
    entities = entities or [
        NS(platform="mg_saic", domain="sensor", entity_id=CHARGING, id="r1", capabilities=None),
        NS(platform="mg_saic", domain="select", entity_id=SEAT, id="r2",
           capabilities={"options": STATE_KEYS.SEAT_LEVEL_OPTIONS}),
        NS(platform="other", domain="sensor", entity_id="sensor.x", id="r3", capabilities=None),
    ]
    states = {
        CHARGING: NS(attributes={"options": STATE_KEYS.CHARGING_STATUS_OPTIONS}),
        "automation.rich": NS(attributes={"friendly_name": "MG4 - Slowest charge to hit target"}),
    }
    hass = NS(
        states=NS(get=states.get),
        data={
            "automation": NS(entities=[NS(entity_id=e, raw_config=c) for e, c in automations]),
            "script": NS(entities=[NS(entity_id=e, raw_config=c) for e, c in scripts]),
        },
    )
    registry = NS(entities={e.id: e for e in entities})
    return hass, registry


class CheckTests(unittest.TestCase):
    def _check(self, hass, registry):
        ir = MagicMock()
        ir.IssueSeverity.WARNING = "warning"
        er = NS(async_get=lambda _hass: registry)
        helpers = sys.modules["homeassistant.helpers"]
        with patch.dict(sys.modules, {"homeassistant.helpers.issue_registry": ir,
                                      "homeassistant.helpers.entity_registry": er}), \
                patch.object(helpers, "issue_registry", ir, create=True), \
                patch.object(helpers, "entity_registry", er, create=True):
            found = OSV.async_check_old_state_values(hass)
        return found, ir

    def test_richs_automation_is_listed(self):
        hass, registry = _hass([("automation.rich", RICH_BEFORE), ("automation.other", {"alias": "x"})])
        found, ir = self._check(hass, registry)
        self.assertEqual(found, [("automation.rich", "MG4 - Slowest charge to hit target")])
        args, kwargs = ir.async_create_issue.call_args
        self.assertEqual(args[1:], ("mg_saic", "old_state_values_in_use"))
        self.assertFalse(kwargs["is_fixable"])
        self.assertEqual(kwargs["translation_key"], "old_state_values_in_use")
        self.assertIn("`automation.rich`", kwargs["translation_placeholders"]["items"])
        self.assertIn("#state-values-from-200", kwargs["translation_placeholders"]["docs_url"])
        ir.async_delete_issue.assert_not_called()

    def test_a_script_too(self):
        script = {"sequence": [{"action": "select.select_option", "target": {"entity_id": SEAT},
                                "data": {"option": "Medium"}}]}
        hass, registry = _hass([], [("script.precondition", script)])
        found, _ir = self._check(hass, registry)
        # Its name falls back to the entity id; the seat select's old words
        # come from its registry entry, as it has no state here.
        self.assertEqual(found, [("script.precondition", "script.precondition")])

    def test_all_clean_clears_the_item(self):
        hass, registry = _hass([("automation.other", {"alias": "x"})])
        found, ir = self._check(hass, registry)
        self.assertEqual(found, [])
        ir.async_delete_issue.assert_called_once_with(hass, "mg_saic", "old_state_values_in_use")
        ir.async_create_issue.assert_not_called()

    def test_another_integrations_entity_isnt_checked(self):
        config = {"triggers": [{"entity_id": "sensor.x", "to": "Low"}]}
        hass, registry = _hass([("automation.rich", config)])
        found, _ir = self._check(hass, registry)
        self.assertEqual(found, [])


class SchedulingTests(unittest.TestCase):
    """When it checks: after Home Assistant has started, and after a reload."""

    def setUp(self):
        self.later = []  # (delay, job, cancel)

        def _call_later(_hass, delay, job):
            cancel = MagicMock()
            self.later.append((delay, job, cancel))
            return cancel

        self.modules = {
            "homeassistant.const": NS(EVENT_CALL_SERVICE="call_service",
                                      EVENT_HOMEASSISTANT_STARTED="homeassistant_started"),
            "homeassistant.core": NS(callback=lambda f: f),
            "homeassistant.helpers.event": NS(async_call_later=_call_later),
        }
        self.patch = patch.dict(sys.modules, self.modules)
        self.patch.start()
        self.listeners = {}
        self.hass = NS(
            data={},
            is_running=False,
            bus=NS(
                async_listen_once=lambda event, cb: self.listeners.setdefault(event, cb) and MagicMock(),
                async_listen=lambda event, cb: self.listeners.setdefault(event, cb) and MagicMock(),
            ),
        )
        self.entry = NS(async_on_unload=MagicMock())

    def tearDown(self):
        self.patch.stop()

    def test_waits_for_home_assistant_to_start(self):
        OSV.async_setup_old_state_values_check(self.hass, self.entry)
        self.assertEqual(self.later, [])
        self.listeners["homeassistant_started"](None)
        self.assertEqual([d for d, _j, _c in self.later], [OSV.STARTUP_DELAY_S])

    def test_already_running_checks_soon(self):
        self.hass.is_running = True
        OSV.async_setup_old_state_values_check(self.hass, self.entry)
        self.assertEqual([d for d, _j, _c in self.later], [OSV.STARTUP_DELAY_S])

    def test_a_reload_checks_again_once(self):
        self.hass.is_running = True
        OSV.async_setup_old_state_values_check(self.hass, self.entry)
        on_call = self.listeners["call_service"]
        on_call(NS(data={"domain": "light", "service": "turn_on"}))
        self.assertEqual(len(self.later), 1)
        on_call(NS(data={"domain": "automation", "service": "reload"}))
        on_call(NS(data={"domain": "script", "service": "reload"}))
        # Each new request replaces the one waiting.
        self.assertEqual([d for d, _j, _c in self.later],
                         [OSV.STARTUP_DELAY_S, OSV.RELOAD_DELAY_S, OSV.RELOAD_DELAY_S])
        self.later[0][2].assert_called_once()
        self.later[1][2].assert_called_once()
        self.later[2][2].assert_not_called()

    def test_a_failed_check_is_only_logged(self):
        self.hass.is_running = True
        OSV.async_setup_old_state_values_check(self.hass, self.entry)
        with patch.object(OSV, "async_check_old_state_values", side_effect=RuntimeError("boom")):
            self.later[0][1](None)  # no exception
        self.assertNotIn("old_state_values_scan", self.hass.data["mg_saic"])


class TextAndWiringTests(unittest.TestCase):
    def test_translated_with_its_placeholders(self):
        for path in sorted((PKG / "translations").glob("*.json")):
            issue = json.loads(path.read_text())["issues"]["old_state_values_in_use"]
            self.assertTrue(issue["title"], path.name)
            self.assertIn("{items}", issue["description"], path.name)
            self.assertIn("{docs_url}", issue["description"], path.name)

    def test_set_up_with_each_car(self):
        source = (PKG / "__init__.py").read_text()
        self.assertIn("async_setup_old_state_values_check(hass, entry)", source)

    def test_handlers_run_in_the_event_loop(self):
        source = (PKG / "old_state_values.py").read_text()
        for name in ("_run", "_on_started", "_on_service_call", "_forget_started"):
            self.assertIn(f"    @callback\n    def {name}(", source.replace("        @callback\n        def", "    @callback\n    def"))


if __name__ == "__main__":
    unittest.main()
