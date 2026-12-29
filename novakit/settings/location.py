"""Settings for where the user is (merged into settings.DEFAULTS; used by novakit/assistant/location.py).

location.source       device (this Mac's location), timezone (the city of the Mac's time zone) or manual
location.manual.*     the city and, when known, its latitude and longitude
location.recheck_min  how often the place is looked up again
location.share_city_with_search  web search and "near me" may use the city
location.geocoder     apple (this Mac's geocoder) or offline (a built-in city list)
"""
from __future__ import annotations

from typing import Any
from novakit.settings import schema, values
from novakit.settings.schema import S, section

SETTINGS = section(
    "Place, setup and updates",
    S("location.source", "device", values.choice("device", "timezone", "manual"),
      "device (this Mac's location), timezone (the city of the Mac's time zone) or manual."),
    S("location.manual.city", "", values.line(60, "a city name", empty=True), "The city, when the source is manual."),
    S("location.manual.lat", None, values.optional(values.number(-90, 90)), "Its latitude, when known."),
    S("location.manual.lng", None, values.optional(values.number(-180, 180)), "Its longitude, when known."),
    S("location.recheck_min", 30, values.number(5, 1440, int), "Minutes between looking the place up again."),
    S("location.share_city_with_search", True, values.on_off, "Web search and \"near me\" may use the city."),
    S("location.geocoder", "apple", values.choice("apple", "offline"), "apple (this Mac's geocoder) or offline (a built-in city list)."),
)
DEFAULTS: dict[str, Any] = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)


def owns(key: str) -> bool:
    return key.split(".", 1)[0] == "location"
