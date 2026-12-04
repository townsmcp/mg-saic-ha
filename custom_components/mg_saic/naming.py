"""Entity names from the translation files (#535).

Entities are named the Home Assistant way: ``has_entity_name`` with a
translation key, and Home Assistant puts the device name ("MG MGS6 EV", from
create_device_info) in front. The English names in translations/en.json are
the names the entities always had, so "MG MGS6 EV Battery Heating" stays
exactly that; other languages show their own.

Entity IDs and unique IDs are untouched: existing entities keep theirs in the
entity registry.
"""

import re


def entity_translation_key(name: str) -> str:
    """The translation key for an entity's English name.

    Lower case, with anything but letters and digits turned into single
    underscores: "Battery Heating" -> "battery_heating",
    "Battery Health (Estimated)" -> "battery_health_estimated".
    """
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def use_translated_name(entity, name: str, key: str | None = None) -> None:
    """Name ``entity`` from the translation files.

    ``name`` is the English name, without the brand and model; ``key``
    overrides the key worked out from it (for entities that already had a
    translation key for their states).
    """
    entity._attr_has_entity_name = True
    entity._attr_translation_key = key or entity_translation_key(name)
