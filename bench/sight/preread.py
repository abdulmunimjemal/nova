"""Read the screen while the user talks, their words after: the time left once they stop, and whether the answer is the
one a single pass gives. Nothing touches the screen.

    PYTHON bench/sight/preread.py MODEL WIDTH DATA      DATA holds cases.json (id, ask, file, box 0..1) and the pictures

Holo puts the target last in its prompt, so the picture and the instructions are read first into the cache, and the
words follow with the picture's position offset (rope_deltas) carried over."""
import json, re, sys, time
from pathlib import Path
import mlx.core as mx
from PIL import Image
from mlx_vlm import load, generate
from mlx_vlm.generate.ar import generate_step
from mlx_vlm.models import cache as cache_mod
from mlx_vlm.prompt_utils import apply_chat_template
from mlx_vlm.utils import prepare_inputs
sys.path.insert(0, str(Path(__file__).parent))
from point import Holo, hit

NAME, WIDE, DATA = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
mx.set_memory_limit(6 * 1024**3)
model, proc = load(NAME)
lm = model.language_model
tok = proc.tokenizer if hasattr(proc, "tokenizer") else proc
MARK = "\u0001TARGET\u0001"

def picture(f):
    im = Image.open(f).convert("RGB")
    return im.resize((WIDE, round(im.height * WIDE / im.width))) if im.width > WIDE else im

def answer(text):
    n = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text)]
    return (n[0] / 1000, n[1] / 1000) if len(n) >= 2 else None

def first_tokens(gen, limit=24):
    out = []
    for t, _ in gen:
        t = t.item() if hasattr(t, "item") else int(t)
        if t == tok.eos_token_id or len(out) >= limit:
            break
        out.append(t)
        if "}" in tok.decode(out):
            break
    return tok.decode(out)

rows = []
for c in json.loads((DATA / "cases.json").read_text()):
    im = picture(DATA / c["file"])
    full = apply_chat_template(proc, model.config, [{"role": "user", "content": Holo.ASK.replace("<target>", MARK)}],
                               num_images=1, enable_thinking=False)
    head, tail = full.split(MARK)
    # normal one pass
    t = time.perf_counter()
    one = generate(model, proc, full.replace(MARK, c["ask"]), image=[im], max_tokens=24, temperature=0.0, verbose=False).text
    t_one = time.perf_counter() - t
    # 1) while they talk: the picture and the instructions
    lm._rope_deltas = lm._position_ids = None
    t = time.perf_counter()
    inp = prepare_inputs(proc, images=[im], prompts=[head])
    pc = cache_mod.make_prompt_cache(lm)
    extra = {k: v for k, v in inp.items() if k not in ("input_ids", "pixel_values", "attention_mask")}
    g = generate_step(inp["input_ids"], model, inp["pixel_values"], inp.get("attention_mask"), prompt_cache=pc,
                      max_tokens=1, temperature=0.0, **extra)
    next(g); g.close()
    mx.eval([x.state for x in pc if hasattr(x, "state")])
    deltas = lm._rope_deltas
    t_pre = time.perf_counter() - t
    # 2) after they stop: only their words
    t = time.perf_counter()
    ids = mx.array([tok.encode(c["ask"] + tail, add_special_tokens=False)])
    g = generate_step(ids, model, None, None, prompt_cache=pc, max_tokens=24, temperature=0.0, rope_deltas=deltas)
    two = first_tokens(g)
    t_after = time.perf_counter() - t
    a1, a2 = answer(one), answer(two)
    rows.append((hit(a1, c["box"]), hit(a2, c["box"]), t_one, t_pre, t_after, one.strip()[:30], two.strip()[:30]))
    print(c["id"], c["ask"][:28].ljust(28), "normal", rows[-1][0], f"{t_one*1000:.0f}ms", "| preread", rows[-1][1],
          f"{t_pre*1000:.0f}+{t_after*1000:.0f}ms", "| same" if one.strip()[:20] == two.strip()[:20] else f"| DIFF {one.strip()[:25]} vs {two.strip()[:25]}", flush=True)
n = len(rows); med = lambda i: sorted(r[i] for r in rows)[n // 2] * 1000
print(f"normal {sum(r[0] for r in rows)}/{n} median {med(2):.0f} ms | preread {sum(r[1] for r in rows)}/{n} "
      f"screen {med(3):.0f} ms while talking, then {med(4):.0f} ms after | peak GB {mx.get_peak_memory()/1e9:.2f}")
