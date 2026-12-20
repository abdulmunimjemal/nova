"""d1 (Liquid AI): the decision model on this Mac. It writes no text: it reads a situation and gives a probability for
every option of one or more questions, in one pass.

Only its text part is loaded, with the mlx-vlm package's d1 code and none of that package's other parts (pictures, audio,
servers): 1.0 GB and half a second, where the whole package takes 1.7 GB and newer libraries than Nova's voice models use.
Checked 19 Dec 2026: the same probabilities as the package's own loader on 32 of 32 moments."""
from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path

from novakit.brain.decide import intent, road, turn
from novakit.core import paths

REPO, REVISION = "LiquidAI/d1-2B-MLX-4bit", "afeb4a3141bf4040cbc312d0ccc14eac719024c5"
DIR = paths.DATA / "models" / "d1-2b"          # where setup puts it
FILES = {   # name: (bytes, sha256)
    "model.safetensors": (1351860276, "0b638f4d347f14411e4b2e66b10d0c8ec952156840844d0260bbd2f33bcc2a26"),
    "tokenizer.json": (17908258, "a39eed58008cbcbc09e5b629b81338a654269c64cd13348aaa6090f4db75c7e7"),
    "config.json": (3651, "43539f950179c6b6fd40e3c06c44772073b80dca0a36e49645c7151442211774"),
    "tokenizer_config.json": (623, "594a96e4caedd07536a595b48f5dc84655bd672b715b6ac891ca3d503d439f76"),
    "chat_template.jinja": (12762, "17f33d44f7bd01aa94623dd8bf8e4e0ef80580a725ef8b71dc6b78f6bcc11700"),
    "calibration.json": (4924, "e534464458f485d800fe6cc896ac241590bbc8cd54f5af08f7b3064b0d884d69"),
    "processor_config.json": (1254, "37396ef3370083a04381ef25f9e1b50dec184b8cdcf08cf718feb8944ad8f3bc"),
    "LICENSE": (10574, "4d28ca14dedc0b3d0fcc2b3339f0e79931faa33874f3d24f522183a8fc70068c"),
}

# Nova's questions in d1's form: the wording that did best on the tuning sets (bench/), 19 Dec 2026. Each list of options
# is in the order of the answers it stands for.
ENDED = ("What is this?", ["A whole request, question, answer or remark", "The beginning of a longer sentence"])
WORK = ("How much work is it?", ["One small step", "A few ordinary steps, or a short answer", "Real work that needs careful thinking"])
INTENT = {
    "meant": ("What does the person mean?", [
        "Stop talking, or stop the work going on", "Yes to what Nova just asked", "No to what Nova just asked",
        "Nova should go to sleep or stop listening", "Something to do on the computer or a thing to be reminded of",
        "A question to answer", "Not meant for Nova: other people talking, a TV, or words that make no sense"]),
    "kind": ("What is this to Nova, a voice assistant?",
             ["Stop", "Yes", "No", "Go to sleep", "A command", "A question", "Not meant for Nova"]),
    "who": ("Who are the words for?", ["Nova, the voice assistant", "Somebody else or nobody"]),
}
CACHE_BYTES = 256 * 1024**2                 # what MLX may keep between questions


def installed(folder: Path | None = None) -> bool:
    """Setup's copy is whole."""
    d = Path(folder or DIR)
    return all((d / n).is_file() and (d / n).stat().st_size == size for n, (size, _) in FILES.items())


def is_d1(folder: str) -> bool:
    try:
        return "D1Model" in (json.loads((Path(folder) / "config.json").read_text()).get("architectures") or [])
    except (OSError, ValueError):
        return False


def _package():
    """mlx_vlm's d1 module, without running the package's own start-up, which imports everything it can do."""
    spec = importlib.util.find_spec("mlx_vlm")
    if spec is None:
        raise ImportError("mlx_vlm is not installed", name="mlx_vlm")
    root = Path(next(iter(spec.submodule_search_locations)))
    for name in ("mlx_vlm", "mlx_vlm.models", "mlx_vlm.models.lfm3", "mlx_vlm.models.lfm3_vl"):
        if name not in sys.modules:
            path = str(root.parent / name.replace(".", "/"))
            m = types.ModuleType(name)
            m.__path__ = [path]
            m.__spec__ = importlib.machinery.ModuleSpec(name, None, is_package=True)
            m.__spec__.submodule_search_locations = [path]
            sys.modules[name] = m
    return importlib.import_module("mlx_vlm.models.d1_lfm3_vl")


def load(folder: str):
    import mlx.core as mx
    import mlx.nn as nn
    from transformers import PreTrainedTokenizerFast
    d1, at = _package(), Path(folder)
    cfg = json.loads((at / "config.json").read_text())
    c = d1.ModelConfig.from_dict(dict(cfg))
    for key, kind in (("text_config", d1.TextConfig), ("vision_config", d1.VisionConfig)):
        if isinstance(getattr(c, key), dict):
            setattr(c, key, kind.from_dict(cfg[key]))
    m = d1.Model(c)
    m.model_path = str(at)
    weights = {}
    for f in sorted(at.glob("*.safetensors")):
        weights.update(mx.load(str(f)))
    weights = m.sanitize(weights)
    for part in ("vision_tower", "multi_modal_projector"):
        m.pop(part, None)
        weights = {k: v for k, v in weights.items() if not k.startswith(part)}
    if q := cfg.get("quantization"):
        nn.quantize(m, q["group_size"], q["bits"], class_predicate=lambda p, x: hasattr(x, "to_quantized") and f"{p}.scales" in weights)
    m.load_weights(list(weights.items()), strict=True)
    m.eval()
    mx.eval(m.parameters())
    mx.set_cache_limit(CACHE_BYTES)
    names = json.loads((at / "tokenizer_config.json").read_text())
    tok = PreTrainedTokenizerFast(tokenizer_file=str(at / "tokenizer.json"),
                                  **{k: names[k] for k in ("bos_token", "eos_token", "pad_token") if isinstance(names.get(k), str)})
    tok.chat_template = (at / "chat_template.jinja").read_text()
    m.attach_processor(types.SimpleNamespace(tokenizer=tok))
    return m


class D1:
    def __init__(self, folder: str):
        self.model = load(folder)

    def choose(self, state: str, questions: dict) -> dict[str, dict[str, float]]:
        """{name: (the question, its options)} -> {name: {option: probability}}, all read in one pass. Two options of one
        question must not be the same words."""
        asked = {n: {"type": "choice", "instructions": q, "criteria": {o: "" for o in options}} for n, (q, options) in questions.items()}
        return {n: a["probabilities"] for n, a in self.model.system_one(state, asked)["answers"].items()}

    def answer(self, question: str, text: str, context: str = "") -> dict[str, float]:
        """One of Nova's own questions (questions.py): {answer: probability}."""
        if question == "ended":
            said = turn.sentence(text)
            p = self.choose(f'The person said: "{said[:1].upper() + said[1:]}"', {"is": ENDED})["is"]
            return {"yes": p[ENDED[1][0]], "no": p[ENDED[1][1]]}
        if question == "road":
            p = self.choose(f'Program in front: {context or "none"}\nThe person said: "{text}"', {"work": WORK})["work"]
            return dict(zip(road.ROADS, (p[o] for o in WORK[1])))
        if question == "intent":
            got = self.choose(f'{context}\nSomebody said: "{text}"', INTENT)
            meant, kind, who = (list(got[n].values()) for n in INTENT)
            p = [a * b ** 0.5 for a, b in zip(meant, kind)]
            p[-1] *= (who[1] / max(who[0], 1e-6)) ** 0.5         # "other" weighs who the words are for
            return dict(zip(intent.NAMES, (x / (sum(p) or 1.0) for x in p)))
        raise ValueError(f"no question {question!r}")

    def close(self):
        import mlx.core as mx
        self.model = None
        mx.clear_cache()
