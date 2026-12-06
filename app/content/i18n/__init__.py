"""Localization loader for site chrome (nav/footer/etc.) and the landing page.

Design: plain namespaced JSON files per locale under this directory (en.json,
kn.json, te.json). To add a new language: drop in a new `<code>.json` file with
the same namespace structure and add the code + its feature flag to
LOCALE_FEATURE_FLAGS in app/routes.py — no other template or Python changes
required for the site chrome and homepage strings.

Kannada and Telugu strings are a first machine-assisted translation pass, not a
native-speaker review. Both stay behind their own feature flag (off by default)
until the business confirms them — see Admin > Settings > Feature flags.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

I18N_DIR = Path(__file__).resolve().parent
DEFAULT_LOCALE = "en"


@cache
def _load_locale_file(locale: str) -> dict[str, Any]:
    path = I18N_DIR / f"{locale}.json"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _deep_merge_fallback(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge `override` onto `base`, so any key missing in a translated
    locale silently falls back to English rather than rendering blank."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_fallback(merged[key], value)
        else:
            merged[key] = value
    return merged


@cache
def get_translations(locale: str) -> dict[str, Any]:
    """Return the full namespaced translation tree for a locale (nav/footer/theme/
    search/guide/mobile_dock/home), English-complete even for a partial locale file."""
    base = _load_locale_file(DEFAULT_LOCALE)
    if locale == DEFAULT_LOCALE:
        return base
    override = _load_locale_file(locale)
    if not override:
        return base
    return _deep_merge_fallback(base, override)
