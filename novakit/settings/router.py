"""Settings for the road a request takes (merged into settings.DEFAULTS; read by novakit/brain/decide/road.py).

router.enabled  on or off
router.mode     live (the answer picks the model), compare (it is only logged) or off
router.by       which decider answers; its rule is registered by road.py, which knows the deciders
"""
from __future__ import annotations

from novakit.settings import schema, values
from novakit.settings.schema import S, External, section

MODES = ("live", "compare", "off")
SETTINGS = section(
    "The model",
    S("router.enabled", True, values.on_off, "Choose the model by how hard the request is."),
    S("router.mode", "compare", values.choice(*MODES), "live: the answer picks the model; compare: it is only logged; off."),
    S("router.by", "local", External("novakit.brain.decide.road"), "Which decider answers (local)."),
)
DEFAULTS = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
