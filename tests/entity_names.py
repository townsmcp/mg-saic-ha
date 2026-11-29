"""Entity names as Home Assistant shows them (#535).

Entities are named from the translation files: ``has_entity_name`` with a
translation key, and Home Assistant puts the device name ("MG MGS6 EV", brand
and model) in front. These helpers do the same from translations/en.json, so
tests can check the full name an entity shows, as they did when the name was
hard-coded.
"""

import json
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "mg_saic"
TRANSLATIONS = PKG_DIR / "translations"
PLATFORMS = (
    "binary_sensor", "button", "climate", "datetime", "device_tracker", "event",
    "lock", "number", "select", "sensor", "switch", "time",
)


def load(lang="en"):
    return json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))


def _platform(entity):
    module = type(entity).__module__.rsplit(".", 1)[-1]
    return module if module in PLATFORMS else None


def translation_key(entity):
    key = getattr(entity, "_attr_translation_key", None)
    if key is None:
        key = getattr(type(entity), "_attr_translation_key", None)
    return key


def english_name(entity, lang="en"):
    """The entity's own name, without the device, from the translations."""
    assert getattr(entity, "_attr_has_entity_name", False) is True, (
        f"{type(entity).__name__} doesn't use has_entity_name"
    )
    key = translation_key(entity)
    assert key, f"{type(entity).__name__} has no translation key"
    entities = load(lang)["entity"]
    platform = _platform(entity)
    candidates = [platform] if platform else list(PLATFORMS)
    for plat in candidates:
        name = entities.get(plat, {}).get(key, {}).get("name")
        if name:
            return name
    raise AssertionError(f"no name for {key!r} in {lang}.json ({candidates})")


def full_name(entity, lang="en", vin_info=None):
    """Device name + entity name, as Home Assistant shows it.

    The device name is the car's brand and model (create_device_info), from
    ``vin_info`` when given, else the entity's coordinator or its own.
    """
    if vin_info is None:
        vin_info = getattr(getattr(entity, "coordinator", None), "vin_info", None)
    if vin_info is None:
        vin_info = getattr(entity, "_vin_info", None)
    return f"{vin_info.brandName} {vin_info.modelName} {english_name(entity, lang)}"
