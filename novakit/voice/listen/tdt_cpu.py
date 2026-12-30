"""Fluid Speech Pro's greedy TDT decoding with the small predictor and joint networks run in numpy on the CPU.

The encoder stays on MLX. In MLX the decoding loop waits for the GPU several times per step, for networks so
small that the waiting is nearly all of the time. The rule is parakeet-mlx's decode_greedy, with two shortcuts
that do not change it: the encoder output is projected once for all frames, and the predictor runs again only
after a new token. tests/test_tdt_cpu.py holds the two to the same tokens."""
from __future__ import annotations

import numpy as np

ACTIVATIONS = {"ReLU": lambda x: np.maximum(x, 0), "Tanh": np.tanh, "Sigmoid": lambda x: 1 / (1 + np.exp(-x))}


class CpuDecoder:
    """Takes the place of `model.decode` for greedy decoding. It holds its own float32 copy of the weights."""

    def __init__(self, model):
        import mlx.core as mx
        import mlx.nn as nn

        def f32(a):
            return np.array(a.astype(mx.float32))

        def weight(layer):
            if isinstance(layer, nn.QuantizedLinear):
                return f32(mx.dequantize(layer.weight, layer.scales, layer.biases, layer.group_size, layer.bits))
            return f32(layer.weight)

        net, joint = model.decoder.prediction, model.joint
        self.mx, self.f32 = mx, f32
        self.vocabulary, self.durations = model.vocabulary, model.durations
        self.max_symbols, self.time_ratio = model.max_symbols, model.time_ratio
        self.encoder_projection = joint.enc
        self.embed = f32(net["embed"].weight)
        self.lstm = [(f32(c.Wx), f32(c.Wh), f32(c.bias)) for c in net["dec_rnn"].lstm]
        self.pred_w, self.pred_b = weight(joint.pred), f32(joint.pred.bias)
        out = joint.joint_net[-1]
        self.out_w, self.out_b = weight(out), f32(out.bias)
        self.activation = ACTIVATIONS[type(joint.joint_net[0]).__name__]

    def predict(self, token, state):
        """The predictor after `token` (None: the start) and its projection, with the new LSTM state."""
        x = np.zeros(self.embed.shape[1], np.float32) if token is None else self.embed[token]
        new = []
        for i, (wx, wh, bias) in enumerate(self.lstm):
            gates = wx @ x + bias
            if state is not None:
                gates = gates + wh @ state[i][0]
            keep_in, forget, cand, keep_out = np.split(gates, 4)
            keep_in, forget, keep_out = (1 / (1 + np.exp(-v)) for v in (keep_in, forget, keep_out))
            cell = keep_in * np.tanh(cand)
            if state is not None:
                cell = cell + forget * state[i][1]
            x = keep_out * np.tanh(cell)
            new.append((x, cell))
        return self.pred_w @ x + self.pred_b, new

    def greedy(self, frames: np.ndarray) -> list[tuple[int, int, int, float]]:
        """(token, frame, frames it lasts, confidence) for one clip's projected encoder frames."""
        blank = len(self.vocabulary)
        classes = blank + 1                                  # the tokens and blank; the durations follow them
        found, step, stuck, state = [], 0, 0, None
        pred, after = self.predict(None, None)
        while step < len(frames):
            z = self.out_w @ self.activation(frames[step] + pred) + self.out_b
            logits = z[:classes]
            token = int(logits.argmax())
            length = self.durations[int(z[classes:].argmax())]
            if token != blank:
                p = np.exp(logits - logits.max())
                p /= p.sum()
                entropy = -np.sum(p * np.log(p + 1e-10))
                found.append((token, step, length, float(1 - entropy / np.log(classes))))
                state = after
                pred, after = self.predict(token, state)
            step += length
            stuck = 0 if length else stuck + 1
            if self.max_symbols is not None and stuck >= self.max_symbols:
                step, stuck = step + 1, 0
        return found

    def __call__(self, features, lengths, *, config=None):
        """As ParakeetTDT.decode for a greedy config: (the tokens of each clip, no state to carry over)."""
        from parakeet_mlx import tokenizer
        from parakeet_mlx.alignment import AlignedToken
        frames = self.encoder_projection(features)
        self.mx.eval(frames, lengths)
        frames = self.f32(frames)
        results = []
        for row, n in zip(frames, lengths.tolist()):
            with np.errstate(all="ignore"):                  # Accelerate sets false floating-point flags on macOS
                found = self.greedy(row[:n])
            results.append([AlignedToken(t, start=step * self.time_ratio, duration=length * self.time_ratio,
                                         confidence=conf, text=tokenizer.decode([t], self.vocabulary))
                            for t, step, length, conf in found])
        return results, [None] * len(results)


def decode_on_cpu(model):
    """Point a loaded TDT model's `decode` at the CPU and let go of the GPU weights only the old loop used."""
    model.decode = CpuDecoder(model)
    model.decoder = model.joint.pred = None
    model.joint.joint_net = []
    model.decode.mx.clear_cache()
    return model
