"""The CPU decoding loop (tdt_cpu) gives the same tokens as parakeet-mlx's MLX loop. A tiny model with random
weights: nothing is downloaded or read from this Mac."""
from types import SimpleNamespace

import pytest

mx = pytest.importorskip("mlx.core")
pytest.importorskip("parakeet_mlx")

import mlx.nn as nn
from mlx.utils import tree_map
from parakeet_mlx import rnnt
from parakeet_mlx.parakeet import DecodingConfig, ParakeetTDT

from novakit.voice.listen import tdt_cpu

VOCAB = [f"▁{c}" for c in "abcdefghijklmnopqrstuvwxyz"]
WIDTH = 64


def _model(seed: int, max_symbols):
    mx.random.seed(seed)
    durations = [0, 1, 2, 3, 4]
    prednet = rnnt.PredictNetworkArgs(pred_hidden=WIDTH, pred_rnn_layers=2)
    decoder = rnnt.PredictNetwork(rnnt.PredictArgs(blank_as_pad=True, vocab_size=len(VOCAB), prednet=prednet))
    joint = rnnt.JointNetwork(rnnt.JointArgs(
        num_classes=len(VOCAB), vocabulary=VOCAB, num_extra_outputs=len(durations),
        jointnet=rnnt.JointNetworkArgs(joint_hidden=WIDTH, activation="relu", encoder_hidden=WIDTH,
                                       pred_hidden=WIDTH)))
    for part in (decoder, joint):                      # larger weights, so tokens and blanks both happen
        part.update(tree_map(lambda a: a * 4, part.parameters()))
    nn.quantize(joint, group_size=64, bits=8)
    return SimpleNamespace(decoder=decoder, joint=joint, vocabulary=VOCAB, durations=durations,
                           max_symbols=max_symbols, time_ratio=0.08)


@pytest.mark.parametrize("seed,max_symbols", [(0, 10), (1, 2), (2, None)])
def test_same_tokens_as_the_mlx_loop(seed, max_symbols):
    model = _model(seed, max_symbols)
    if max_symbols is None:                            # nothing to unstick it: keep every duration above zero
        model.durations = [1, 1, 2, 3, 4]
    features = mx.random.normal((2, 40, WIDTH))
    lengths = mx.array([40, 23])
    want, _ = ParakeetTDT.decode_greedy(model, features, lengths, config=DecodingConfig())
    got, _ = tdt_cpu.CpuDecoder(model)(features, lengths)
    assert sum(map(len, want)) > 5
    for a, b in zip(want, got):
        assert [(t.id, t.text, t.start, t.duration) for t in b] == [(t.id, t.text, t.start, t.duration) for t in a]
        assert [t.confidence for t in b] == pytest.approx([t.confidence for t in a], abs=1e-3)


def test_decode_on_cpu_takes_over_and_drops_the_old_weights():
    model = _model(0, 10)
    features, lengths = mx.random.normal((1, 12, WIDTH)), mx.array([12])
    want, _ = ParakeetTDT.decode_greedy(model, features, lengths, config=DecodingConfig())
    tdt_cpu.decode_on_cpu(model)
    got, _ = model.decode(features, lengths, config=DecodingConfig())
    assert [t.id for t in got[0]] == [t.id for t in want[0]]
    assert model.decoder is None and model.joint.pred is None and not model.joint.joint_net
