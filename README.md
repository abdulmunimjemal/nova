<p align="center"><img src="docs/pictures/mascot.svg" alt="Nova's mascot" width="132"></p>

<h1 align="center">Nova</h1>

<p align="center">Say it, and your Mac does it.</p>

[![CI](https://github.com/abdulmunimjemal/nova/actions/workflows/ci.yml/badge.svg)](https://github.com/abdulmunimjemal/nova/actions/workflows/ci.yml)

Nova is a voice assistant that works in the app you have open. Say "Hey Nova" and ask: it reads the screen, clicks, types and
answers out loud. It hears, speaks and does simple steps on your Mac. For the rest it asks a model you choose, with your own key.

**[Website](https://abdulmunimjemal.github.io/nova/)** | [Documentation](https://abdulmunimjemal.github.io/nova/getting-started/) | [Privacy](https://abdulmunimjemal.github.io/nova/privacy/) | [Roadmap](#roadmap)

> Free for personal and other noncommercial use ([what that means](docs/license.md)). This is an early version. Expect rough edges.

<img src="docs/media/walk.webp" alt="Nova at work: asked for the walk from the Louvre to the Eiffel Tower, it fills in the directions on a map and says how long it takes">

Nova on a real website, in real time.

## What it does

- **Works your Mac.** Press, type, scroll, open: in any words. A risky step you did not ask for, such as sending, paying or deleting,
  waits for your yes.
- **Uses what you connected.** Mail, calendar, Slack, Jira and other services from Codex, Claude Code or any program that keeps MCP
  servers on your Mac.
- **Helps in meetings.** A brief before, words to say during, notes after. It asks first and never speaks in the call.
- **Remembers and schedules.** Reminders, routines and a morning brief, at fixed times or times it looks up.
- **Hands off work.** Claude Code or Codex can answer about your code, or make something in a folder of its own.

[What you can say](docs/using-nova.md)

## Requirements

- A Mac with Apple silicon and macOS 14 or newer. Built and tested on macOS 27.
- Xcode Command Line Tools (`xcode-select --install`) and [uv](https://docs.astral.sh/uv/).
- About 5 GB of free space, 2.3 GB of it for models.
- A key from OpenRouter, Anthropic, OpenAI or Google Gemini, a ChatGPT plan through the Codex CLI, or
  [another model server](docs/models.md).

## Install

```bash
git clone https://github.com/abdulmunimjemal/nova nova
cd nova
./install.sh --check   # only says what it would do
./install.sh
```

A setup window then asks for the model, your services and the permissions: Microphone, Accessibility and Screen Recording. Nova runs
from this folder and never uses `sudo`.

```
nova doctor              check permissions, keys and models
nova update install      get the newest version, then: nova restart
nova uninstall           remove Nova; --data removes your data too
```

More: [getting started](docs/getting-started.md), [settings](docs/configuration.md).

## Privacy

The sound of your voice stays on the Mac unless you turn on Live mode or a cloud speech engine. Your words, and the screen when a task
needs it, go to the model provider you chose. Nova has no server and no telemetry. [Everything that leaves, and when](docs/privacy.md).

## Roadmap

- More of what you connected: sign-ins other programs keep for themselves, and older kinds of MCP servers.
- More done on your Mac, by training the small decision model for everyday steps.
- Starting work on less of your sentence, and taking it back when you change your mind.
- Reaching Nova through a chat app on your phone.
- Testing on macOS 14, 15 and 26.

## Development

```bash
scripts/make_venv.sh
.venv/bin/python -m pytest tests -q -p no:randomly
```

[Architecture](ARCHITECTURE.md), [contributing](CONTRIBUTING.md), [code of conduct](CODE_OF_CONDUCT.md),
[security](SECURITY.md), [changelog](CHANGELOG.md).

## License

[PolyForm Noncommercial 1.0.0](LICENSE). The source is available to read, use, change and share for anything that is not commercial.

Nova's memory format, skill store, injection scan and context compaction come from [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT). The speech and decision models are by Kyutai, FluidVoice, NVIDIA
and Liquid AI. All credits and licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
