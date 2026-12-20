"""Pocket TTS's network on MLX: the speaking half only (text and a ready-made voice in, 24 kHz audio out).

Adapted from mlx-audio's pocket_tts model and its Mimi decoder modules (MIT, Copyright (c) 2024 Prince Canuma;
the Mimi modules Copyright (c) Kyutai, MIT; see THIRD_PARTY_NOTICES.md). Left out: the audio encoder, so this
code cannot copy a voice from a recording.

Two parts: FlowLM, a small transformer that writes one 80 ms sound latent at a time, and Mimi, which turns each
latent into 1920 samples. Parameter names match mlx-community/pocket-tts-8bit. All running state lives in the
objects made by FlowLM.cache() and Mimi.state(), never in the network, so two sentences can be made at once."""
from __future__ import annotations

import mlx.core as mx
import mlx.nn as nn

LATENT, DIM, HEADS, LAYERS = 32, 1024, 16, 6
FLOW_DIM, FLOW_DEPTH = 512, 6
VOCAB = 4000
M_DIM, M_HEADS, M_LAYERS, M_CONTEXT = 512, 8, 2, 250
RATIOS, FILTERS = (6, 5, 4), 64
UPSAMPLE = 16                      # 12.5 latents a second to the decoder's 200 steps a second
SAMPLE_RATE, FRAME = 24000, 1920
EOS_THRESHOLD = -4.0


class KV:
    """Keys and values of the steps so far. context: only that many are kept (the decoder looks back 250)."""
    STEP = 256

    def __init__(self, context: int = 0):
        self.keys = self.values = None
        self.offset, self.context = 0, context

    def copy(self) -> "KV":
        c = KV(self.context)
        c.offset = self.offset
        if self.keys is not None:              # new arrays: writing to the copy leaves this one alone
            c.keys, c.values = mx.array(self.keys), mx.array(self.values)
        return c

    def add(self, k, v):
        if self.context:
            if self.keys is not None:
                k = mx.concatenate([self.keys[..., -(self.context - 1):, :], k], axis=2)
                v = mx.concatenate([self.values[..., -(self.context - 1):, :], v], axis=2)
            self.keys, self.values = k, v
            return k, v
        a, b = self.offset, self.offset + k.shape[2]
        if self.keys is None or b > self.keys.shape[2]:
            room = (b - a + self.STEP - 1) // self.STEP * self.STEP
            shape = (k.shape[0], k.shape[1], room, k.shape[3])
            if self.keys is None:
                self.keys, self.values = mx.zeros(shape, k.dtype), mx.zeros(shape, v.dtype)
            else:
                self.keys = mx.concatenate([self.keys[..., :a, :], mx.zeros(shape, k.dtype)], axis=2)
                self.values = mx.concatenate([self.values[..., :a, :], mx.zeros(shape, v.dtype)], axis=2)
        self.keys[..., a:b, :], self.values[..., a:b, :] = k, v
        return self.keys[..., :b, :], self.values[..., :b, :]


class Attention(nn.Module):
    def __init__(self, dim: int, heads: int):
        super().__init__()
        self.heads, self.head_dim = heads, dim // heads
        self.in_proj = nn.Linear(dim, 3 * dim, bias=False)
        self.out_proj = nn.Linear(dim, dim, bias=False)

    def __call__(self, x, cache: KV):
        b, t, d = x.shape
        q, k, v = (a.transpose(0, 2, 1, 3) for a in
                   mx.split(self.in_proj(x).reshape(b, t, 3 * self.heads, self.head_dim), 3, axis=2))
        offset = cache.offset
        q = mx.fast.rope(q, self.head_dim, traditional=True, base=10000.0, scale=1.0, offset=offset)
        k = mx.fast.rope(k, self.head_dim, traditional=True, base=10000.0, scale=1.0, offset=offset)
        k, v = cache.add(k, v)
        cache.offset = offset + t
        n = k.shape[2]
        mask = None
        if t > 1 or cache.context:
            back = mx.arange(offset, offset + t)[:, None] - mx.arange(offset + t - n, offset + t)[None]
            mask = back >= 0
            if cache.context:
                mask = mask & (back < cache.context)
        x = mx.fast.scaled_dot_product_attention(q, k, v, scale=self.head_dim ** -0.5, mask=mask)
        return self.out_proj(x.transpose(0, 2, 1, 3).reshape(b, t, d))


# ------------------------------------------------------------------------------ text and voice to latents
class LMLayer(nn.Module):
    def __init__(self):
        super().__init__()
        self.self_attn = Attention(DIM, HEADS)
        self.norm1, self.norm2 = nn.LayerNorm(DIM, eps=1e-5), nn.LayerNorm(DIM, eps=1e-5)
        self.linear1 = nn.Linear(DIM, 4 * DIM, bias=False)
        self.linear2 = nn.Linear(4 * DIM, DIM, bias=False)

    def __call__(self, x, cache):
        x = x + self.self_attn(self.norm1(x), cache)
        return x + self.linear2(nn.gelu(self.linear1(self.norm2(x))))


class LMTransformer(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = [LMLayer() for _ in range(LAYERS)]


class VarNorm(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.alpha = mx.ones((dim,))

    def __call__(self, x):
        y = x.astype(mx.float32)
        return (y * (self.alpha.astype(mx.float32) * mx.rsqrt(1e-5 + mx.var(y, axis=-1, keepdims=True, ddof=1)))
                ).astype(x.dtype)


class TimeEmbed(nn.Module):
    def __init__(self):
        super().__init__()
        self.freqs = mx.zeros((128,))
        self.mlp = [nn.Linear(256, FLOW_DIM), nn.SiLU(), nn.Linear(FLOW_DIM, FLOW_DIM), VarNorm(FLOW_DIM)]

    def __call__(self, t):
        a = t * self.freqs[None]
        x = mx.concatenate([mx.cos(a), mx.sin(a)], axis=-1)
        for layer in self.mlp:
            x = layer(x)
        return x


class FlowBlock(nn.Module):
    def __init__(self):
        super().__init__()
        self.in_ln = nn.LayerNorm(FLOW_DIM, eps=1e-6)
        self.mlp = [nn.Linear(FLOW_DIM, FLOW_DIM), nn.SiLU(), nn.Linear(FLOW_DIM, FLOW_DIM)]
        self.adaLN_modulation = [nn.SiLU(), nn.Linear(FLOW_DIM, 3 * FLOW_DIM)]

    def __call__(self, x, y):
        shift, scale, gate = mx.split(self.adaLN_modulation[1](nn.silu(y)), 3, axis=-1)
        h = self.in_ln(x) * (1 + scale) + shift
        return x + gate * self.mlp[2](nn.silu(self.mlp[0](h)))


class FlowOut(nn.Module):
    def __init__(self):
        super().__init__()
        self.linear = nn.Linear(FLOW_DIM, LATENT)
        self.adaLN_modulation = [nn.SiLU(), nn.Linear(FLOW_DIM, 2 * FLOW_DIM)]

    def __call__(self, x, y):
        shift, scale = mx.split(self.adaLN_modulation[1](nn.silu(y)), 2, axis=-1)
        return self.linear(mx.fast.layer_norm(x, None, None, eps=1e-6) * (1 + scale) + shift)


class FlowNet(nn.Module):
    """One step from noise to the next latent, guided by the transformer's output."""

    def __init__(self):
        super().__init__()
        self.time_embed = [TimeEmbed(), TimeEmbed()]
        self.cond_embed, self.input_proj = nn.Linear(DIM, FLOW_DIM), nn.Linear(LATENT, FLOW_DIM)
        self.res_blocks = [FlowBlock() for _ in range(FLOW_DEPTH)]
        self.final_layer = FlowOut()

    def __call__(self, cond, noise):
        start, end = mx.zeros((1, 1)), mx.ones((1, 1))
        y = self.cond_embed(cond) + (self.time_embed[0](start) + self.time_embed[1](end)) / 2
        x = self.input_proj(noise)
        for block in self.res_blocks:
            x = block(x, y)
        return noise + self.final_layer(x, y)


class Text(nn.Module):
    def __init__(self):
        super().__init__()
        self.embed = nn.Embedding(VOCAB + 1, DIM)


class FlowLM(nn.Module):
    def __init__(self):
        super().__init__()
        self.conditioner, self.transformer, self.flow_net = Text(), LMTransformer(), FlowNet()
        self.emb_std, self.emb_mean = mx.ones((LATENT,)), mx.zeros((LATENT,))
        self.bos_emb = mx.zeros((LATENT,))
        self.input_linear = nn.Linear(LATENT, DIM, bias=False)
        self.out_norm, self.out_eos = nn.LayerNorm(DIM, eps=1e-5), nn.Linear(DIM, 1)

    def cache(self) -> list[KV]:
        return [KV() for _ in self.transformer.layers]

    def run(self, x, cache):
        for layer, c in zip(self.transformer.layers, cache):
            x = layer(x, c)
        return x

    def step(self, latent, cache, temp: float):
        """The next latent, and whether the sentence has ended. latent None: the first step."""
        x = self.bos_emb[None, None].astype(mx.float32) if latent is None else latent[:, None]
        h = self.out_norm(self.run(self.input_linear(x), cache))[:, -1].astype(mx.float32)
        noise = mx.random.normal((1, LATENT)) * temp ** 0.5
        return self.flow_net(h, noise), self.out_eos(h) > EOS_THRESHOLD


# ------------------------------------------------------------------------------------- latents to sound
class Weights(nn.Module):
    """A convolution's weight and bias under the checkpoint's names."""

    def __init__(self, shape, bias: int = 0):
        super().__init__()
        self.weight = mx.zeros(shape)
        if bias:
            self.bias = mx.zeros((bias,))


class Conv(nn.Module):
    """Causal 1-D convolution, stride 1, fed piece by piece. Sound is (batch, time, channels) here."""

    def __init__(self, cin: int, cout: int, k: int):
        super().__init__()
        self.conv = nn.Module()
        self.conv.conv = Weights((cout, k, cin), cout)
        self.k, self.cin = k, cin

    def __call__(self, x, st: dict):
        if self.k > 1:
            past = st.get(id(self))
            if past is None:
                past = mx.zeros((1, self.k - 1, self.cin), x.dtype)
            x = mx.concatenate([past, x], axis=1)
            st[id(self)] = x[:, -(self.k - 1):]
        w = self.conv.conv
        return mx.conv1d(x, w.weight) + w.bias


class Up(nn.Module):
    """Causal transposed convolution (k = 2 * stride): the second half of each output waits for the next piece."""

    def __init__(self, cin: int, cout: int, stride: int, groups: int = 1, bias: bool = True):
        super().__init__()
        self.convtr = nn.Module()
        self.convtr.convtr = Weights((cout, 2 * stride, cin // groups), cout if bias else 0)
        self.stride, self.groups, self.has_bias = stride, groups, bias

    def __call__(self, x, st: dict):
        w = self.convtr.convtr
        y = mx.conv_transpose1d(x, w.weight, stride=self.stride, groups=self.groups)
        past = st.get(id(self))
        if past is not None:
            y = mx.concatenate([y[:, :self.stride] + past, y[:, self.stride:]], axis=1)
        y, st[id(self)] = y[:, :-self.stride], y[:, -self.stride:]
        return y + w.bias if self.has_bias else y


class Residual(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.block = [Conv(dim, dim // 2, 3), Conv(dim // 2, dim, 1)]

    def __call__(self, x, st):
        y = x
        for c in self.block:
            y = c(nn.elu(y), st)
        return x + y


class DecoderLayer(nn.Module):
    def __init__(self, dim: int, ratio: int):
        super().__init__()
        self.upsample = Up(dim, dim // 2, ratio)
        self.residuals = [Residual(dim // 2)]

    def __call__(self, x, st):
        return self.residuals[0](self.upsample(nn.elu(x), st), st)


class Decoder(nn.Module):
    def __init__(self):
        super().__init__()
        top = FILTERS << len(RATIOS)
        self.init_conv1d = Conv(M_DIM, top, 7)
        self.layers = [DecoderLayer(top >> i, r) for i, r in enumerate(RATIOS)]
        self.final_conv1d = Conv(FILTERS, 1, 3)

    def __call__(self, x, st):
        x = self.init_conv1d(x, st)
        for layer in self.layers:
            x = layer(x, st)
        return self.final_conv1d(nn.elu(x), st)


class Scale(nn.Module):
    def __init__(self):
        super().__init__()
        self.scale = mx.ones((M_DIM,))


class Gating(nn.Module):
    def __init__(self):
        super().__init__()
        self.linear1 = nn.Linear(M_DIM, 4 * M_DIM, bias=False)
        self.linear2 = nn.Linear(4 * M_DIM, M_DIM, bias=False)


class MimiLayer(nn.Module):
    def __init__(self):
        super().__init__()
        self.self_attn, self.gating = Attention(M_DIM, M_HEADS), Gating()
        self.norm1, self.norm2 = nn.LayerNorm(M_DIM, eps=1e-5), nn.LayerNorm(M_DIM, eps=1e-5)
        self.layer_scale_1, self.layer_scale_2 = Scale(), Scale()

    def __call__(self, x, cache):
        x = x + self.self_attn(self.norm1(x), cache) * self.layer_scale_1.scale
        y = self.gating.linear2(nn.gelu_approx(self.gating.linear1(self.norm2(x))))
        return x + y * self.layer_scale_2.scale


class MimiTransformer(nn.Module):
    def __init__(self):
        super().__init__()
        self.transformer = nn.Module()
        self.transformer.layers = [MimiLayer() for _ in range(M_LAYERS)]


class Mimi(nn.Module):
    def __init__(self):
        super().__init__()
        self.quantizer = nn.Module()
        self.quantizer.output_proj = Weights((M_DIM, 1, LATENT))
        self.upsample = nn.Module()
        self.upsample.convtr = Up(M_DIM, M_DIM, UPSAMPLE, groups=M_DIM, bias=False)
        self.decoder_transformer, self.decoder = MimiTransformer(), Decoder()

    def state(self) -> dict:
        return {"kv": [KV(M_CONTEXT) for _ in range(M_LAYERS)]}

    def step(self, latent, st: dict):
        """One latent (1, 32) to 1920 samples."""
        x = mx.conv1d(latent[:, None], self.quantizer.output_proj.weight)
        x = self.upsample.convtr(x, st)
        for layer, kv in zip(self.decoder_transformer.transformer.layers, st["kv"]):
            x = layer(x, kv)
        return self.decoder(x, st)[0, :, 0]


class PocketNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.flow_lm, self.mimi = FlowLM(), Mimi()

    @classmethod
    def load(cls, weights_file) -> "PocketNet":
        """The published 8-bit weights. The encoder's weights in the file are never read into memory."""
        unused = ("mimi.encoder", "mimi.downsample", "speaker_proj_weight")
        w = {k: v for k, v in mx.load(str(weights_file)).items() if not k.startswith(unused)}
        net = cls()
        nn.quantize(net, group_size=64, bits=8, class_predicate=lambda p, m: f"{p}.scales" in w)
        net.load_weights(list(w.items()))          # strict: every name and shape must match
        net.eval()
        mx.eval(net.parameters())
        return net

    def prime(self, voice):
        """The transformer's state after hearing the voice (1, T, 1024): made once per voice, copied per sentence."""
        cache = self.flow_lm.cache()
        self.flow_lm.run(voice.astype(mx.float32), cache)
        mx.eval([a for c in cache for a in (c.keys, c.values)])
        return cache

    def frames(self, tokens: list[int], primed: list[KV], max_frames: int, tail: int, temp: float = 0.7):
        """The sentence as 80 ms pieces of 1920 samples, each ready (evaluated) when it is yielded."""
        lm = self.flow_lm
        cache, st = [c.copy() for c in primed], self.mimi.state()
        lm.run(lm.conditioner.embed(mx.array([tokens])).astype(mx.float32), cache)
        latent, ended = None, None
        for i in range(max_frames):
            latent, eos = lm.step(latent, cache, temp)
            audio = self.mimi.step(latent * lm.emb_std + lm.emb_mean, st).astype(mx.float32)
            mx.eval(latent, eos, audio)
            if ended is None and eos.item():
                ended = i
            if ended is not None and i >= ended + tail:
                return
            yield audio
