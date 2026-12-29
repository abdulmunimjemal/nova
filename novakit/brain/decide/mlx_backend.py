"""The small local model on MLX: loading it, the tokens it reads and the odds it gives for the next one."""
from __future__ import annotations

import copy
import os
from novakit.brain.decide import d1
from novakit.core import infer

ONE_PASS = 96                 # a suffix up to this many tokens is read in one forward pass


# ------------------------------------------------------------------------------------------------ MLX backend
class MLXBackend:
    """mlx-lm behind the few calls the decider needs. Built and used only on the decider's worker thread."""

    def __init__(self, name: str):
        import mlx.core as mx                                  # heavy and optional: loaded on the worker only
        from mlx_lm import load
        from mlx_lm.models.cache import make_prompt_cache
        self.mx, self._make_cache = mx, make_prompt_cache
        self.name = name
        self.model, self.tok = load(local_model_path(name))
        self._last = None

    def chat_parts(self, system: str) -> tuple[str, str]:
        """(text before the user's words, text after them up to where the answer starts), thinking off."""
        mark = "\x00BODY\x00"
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": mark}]
        try:
            full = self.tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False,
                                                enable_thinking=False)
        except Exception:
            full = None
        if not isinstance(full, str) or mark not in full:
            return system + "\n\n", "\n"
        head, tail = full.split(mark, 1)
        return head, tail

    def encode(self, text: str) -> list[int]:
        return list(self.tok.encode(text, add_special_tokens=False))

    def single_token(self, text: str) -> int | None:
        ids = self.encode(text)
        return ids[0] if len(ids) == 1 else None

    def new_cache(self):
        return self._make_cache(self.model)

    def copy(self, cache):
        return copy.deepcopy(cache)

    def feed(self, tokens: list[int], cache, chunk: int = 512):
        """Read tokens into the cache without computing the output layer (as mlx_lm.generate prefills)."""
        mx = self.mx
        toks = list(tokens)
        while toks:
            n = min(chunk, len(toks))
            self.model(mx.array(toks[:n])[None], cache=cache)
            mx.eval([c.state for c in cache])
            toks = toks[n:]

    def logits(self, tokens: list[int], cache, ids: list[int]) -> list[float]:
        """Read tokens; the last position's logits at `ids`, as plain floats."""
        mx = self.mx
        if len(tokens) > ONE_PASS:
            self.feed(tokens[:-1], cache)
            tokens = tokens[-1:]
        out = self.model(mx.array(tokens)[None], cache=cache)     # a short suffix in one pass (half the time)
        row = out[0, -1, :].astype(mx.float32)
        picked = row[mx.array(ids)]
        mx.eval(picked)
        return [float(x) for x in picked.tolist()]

    def end_odds(self, tokens: list[int], cache, ends) -> float:
        """Read tokens; how likely the next token is one whose text matches `ends`, 0 to 1."""
        mx = self.mx
        row = mx.softmax(self.model(mx.array(tokens)[None], cache=cache)[0, -1, :].astype(mx.float32))
        if getattr(self, "_ends", None) is None:
            n = row.shape[0]
            texts = (self.tok.decode([i]) or "" for i in range(n))
            self._ends = mx.array([bool(ends.match(t)) or t in ("<|im_end|>", "<|endoftext|>") for t in texts])
        return float(mx.sum(mx.where(self._ends, row, 0)).item())

    def close(self):
        self.model = self.tok = self._last = None
        infer.release_memory()


def open_model(name: str):
    """The one place that says which code runs a model: d1 answers Nova's questions itself (novakit/brain/decide/d1.py); any
    other MLX language model is asked with prompts."""
    folder = local_model_path(name)
    return d1.D1(folder) if d1.is_d1(folder) else MLXBackend(name)


def local_model_path(name: str) -> str:
    """A folder on this Mac, setup's copy, or the downloaded copy of a Hugging Face repo. Never downloads: a missing
    model raises FileNotFoundError."""
    if name == d1.REPO and d1.installed():
        return str(d1.DIR)
    p = os.path.expanduser(name)
    if name.startswith(("/", "~")):
        if os.path.isdir(p):
            return p
        raise FileNotFoundError(f"no folder {name}")
    from huggingface_hub import snapshot_download             # third-party, with mlx_lm
    try:
        return snapshot_download(name, local_files_only=True)
    except Exception as e:
        raise FileNotFoundError(f"{name} is not downloaded ({type(e).__name__})") from None
