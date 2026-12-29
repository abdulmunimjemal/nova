"""The memory bench's retrieval tier as a test: about 1,800 invented memories over a year go into a fresh memory in a
temp folder, and questions with a known answer go through the recall pack. No model, a few seconds. The floor guards
against a change that makes recall worse; the bench reports the exact numbers (--retrieval)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench"))

import memory_retrieval as retrieval  # noqa: E402

from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402


def test_the_recall_pack_finds_the_answer_among_its_first_six(tmp_path):
    res = retrieval.run(Memory(tmp_path / "memory"), store_mod)
    assert res["items"] > 1500
    assert res["direct"]["pack recall@6 %"] >= 85        # asked with the words or names of the answer
    assert res["all"]["pack recall@6 %"] >= 85           # half of them share no word with the answer
    assert res["paraphrase"]["pack recall@6 %"] >= 80    # many name someone by how they are related
