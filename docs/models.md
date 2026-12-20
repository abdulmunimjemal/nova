---
title: Choosing a model
description: Which model companies Nova works with, where to get a key, what a task costs and how to use a model on your own Mac.
---

# Choosing a model

Three small models run on your Mac: one hears, one speaks, one makes quick decisions. For everything else Nova needs a bigger
model, and you choose whose. You pay that company directly, with your own key. Nova adds nothing to the price.

## Which one to pick

Take the company where you already have an account. If you have none, OpenRouter gives you models of many companies with one key.

| Provider | What you need | Where to get it |
|---|---|---|
| OpenRouter | a key with credit | [openrouter.ai/keys](https://openrouter.ai/keys) |
| Anthropic | a key with credit | [console.anthropic.com](https://console.anthropic.com/settings/keys) |
| OpenAI | a key with credit | [platform.openai.com](https://platform.openai.com/api-keys) |
| Google Gemini | a key | [aistudio.google.com](https://aistudio.google.com/apikey) |
| ChatGPT plan | the Codex command line tool, signed in with `codex login` | no key |
| Another server | the address of any server that speaks the OpenAI API, also one on your own Mac | a key only if the server wants one |
| Demo | nothing: fixed answers, for a look around. It never acts | |

Setup picks a fast model for you. Before Nova uses any model it sends one small request, to see that the model can use tools and
read a picture. Many cannot.

## What it costs

Nova asks a model once for an answer, and once for every step of a task on the screen.

- A normal step sends about 30,000 tokens and gets about 40 back. That is the middle of 2,100 real requests in December 2026.
  Most of it repeats from step to step, and most companies charge much less for the repeated part.
- With a small model at $0.10 for a million tokens, that is at most a third of a US cent a step. Filling in a form
  of ten steps costs about three cents at most. With a model that costs 40 times as much, it costs 40 times as much.
- Simple steps that your Mac does alone cost nothing.

Set a monthly limit at your provider before you start. All of them offer one.

## A stronger model for hard things

Nova can move a hard request, or a task that gets stuck, to a second model. Say "use a stronger model for hard things", or set
`smart_model.model`.

## A model on your own Mac

Choose "Another server" and give its address, for example `http://localhost:8000/v1`. The model has to use tools, read pictures
and take long instructions (tens of thousands of tokens). Few models that fit on a laptop do this well, and they are slow at it.

## Live mode

Live mode is speech to speech: your voice goes to the provider, and its voice comes back. It is off by default, because then your
voice leaves the Mac and it costs more. It works with OpenAI Realtime, Gemini Live, xAI, Azure Voice Live, or a server that speaks
the OpenAI Realtime API. Say "turn on live mode", or set `live.provider`.

## Where your keys are

In your Mac's Keychain, under the service `Nova`. Nova never prints or logs them. To change one:

```bash
nova key openrouter       # paste it, hidden; Nova tests it and saves it
nova keys                 # which providers have a key, never the key itself
```
