---
title: Choosing a model
description: Which model companies Nova works with, where to get a key, what a task costs and how to use a model on your own Mac.
hide: [toc]
---

# Choosing a model

What your Mac cannot do alone, a bigger model does. You choose whose, and pay that company directly. No account yet? OpenRouter has
models of many companies behind one key.

| Provider | You need |
|---|---|
| OpenRouter | [a key](https://openrouter.ai/keys) |
| Anthropic | [a key](https://console.anthropic.com/settings/keys) |
| OpenAI | [a key](https://platform.openai.com/api-keys) |
| Google Gemini | [a key](https://aistudio.google.com/apikey) |
| ChatGPT plan | the Codex command line tool, signed in with `codex login` |
| Another server | its address, for example `http://localhost:8000/v1` on your own Mac |

Change the key with `nova key openrouter`. Keys are kept in your Keychain.

## What it costs

A step on the screen sends about 30,000 tokens. At $0.10 for a million, ten steps cost about three cents at most. What your Mac does
alone is free. Set a monthly limit at your provider.

## Other choices

- **On your own Mac:** the model must use tools, read pictures and take long instructions. Most are slow at it.
- **A stronger model for hard things:** say so, or set `smart_model.model`.
- **Live mode**, speech to speech: off, because your voice then leaves the Mac. Set `live.provider`.
