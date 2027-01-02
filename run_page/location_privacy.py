"""Keep detailed start-point addresses out of the public site data.

Reverse-geocoding a run's start point returns an address from the street up,
for example ``"Sample-ro 70-gil, Sample-eup, Sample-gun, Sample City, 12345,
South Korea"``.  Stored in the public repository (``run_page/data.db`` and
``src/static/activities.json``) that string tells anyone where the runner
starts, which is usually home.

``sanitize_location_country`` keeps only the two coarsest safe components
(city/province and country) and drops road names, neighbourhoods, buildings
and postal codes.
"""

from __future__ import annotations

import ast
import re

# Separators used between address components by geocoders and sync sources.
_COMPONENT_SPLIT = re.compile(r"\s*(?:,|/|;|\||:)\s*")

# Endings that mark a component as more specific than a city or province:
# roads, neighbourhoods, buildings and counties/districts.
_SUB_CITY_SUFFIXES = (
    "길",
    "로",
    "대로",
    "번길",
    "읍",
    "면",
    "리",
    "군",
    "동",
    "호",
    "층",
    "번지",
    "邑",
    "郡",
    "洞",
    "里",
    "村",
    "路",
    "街",
    "巷",
    "弄",
    "號",
    "樓",
    "室",
)


def _is_detailed_component(part: str) -> bool:
    # Postal codes, house numbers and numbered roads all carry digits.
    if any(ch.isdigit() for ch in part):
        return True
    return part.endswith(_SUB_CITY_SUFFIXES)


def sanitize_location_country(location: str | None) -> str:
    """Return a coarse, privacy-safe location string ("" if nothing is left).

    Only the last two safe components (city/province and country) are kept.
    """
    if not location:
        return ""
    text = str(location).strip()
    if not text or text.lower() in {"none", "nan", "null"}:
        return ""

    # Legacy dict-style values such as "{'country': '中国', 'province': '河南省'}".
    if text.startswith("{"):
        try:
            data = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            return ""
        if not isinstance(data, dict):
            return ""
        parts = [str(data[key]) for key in ("province", "country") if data.get(key)]
        return ", ".join(parts)

    parts = [part.strip() for part in _COMPONENT_SPLIT.split(text) if part.strip()]
    safe = [part for part in parts if not _is_detailed_component(part)]
    if not safe:
        return ""
    return ", ".join(safe[-2:])
