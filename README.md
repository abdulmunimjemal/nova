<p align="center"><img src="docs/pictures/mascot.svg" alt="Nova's mascot" width="132"></p>

<h1 align="center">Nova</h1>

<p align="center">Say it, and your Mac does it.</p>

[![CI](https://github.com/abdulmunimjemal/nova/actions/workflows/ci.yml/badge.svg)](https://github.com/abdulmunimjemal/nova/actions/workflows/ci.yml)

Nova is a voice assistant for the Mac that works your computer for you. Say "Hey Nova" and ask: it reads the app in front,
clicks and types, and answers out loud. It hears, speaks and does simple steps on your own Mac. For everything else it asks a
model from the provider you choose, with your own key.

**[Documentation](https://abdulmunimjemal.github.io/nova/)** |
[Install](https://abdulmunimjemal.github.io/nova/getting-started/) |
[What you can say](https://abdulmunimjemal.github.io/nova/using-nova/) |
[Privacy](https://abdulmunimjemal.github.io/nova/privacy/) |
[Roadmap](#roadmap)

> Free for personal and other noncommercial use. Commercial use is not allowed ([what that means](docs/license.md)).
> This is an early version, for Macs with Apple silicon. Expect rough edges.

<a href="https://abdulmunimjemal.github.io/nova/#demo"><img src="docs/media/walk.webp" alt="Nova at work: asked for the walk from the Louvre to the Eiffel Tower, it fills in the directions on a map and says how long it takes"></a>

Nova on a real website, in real time. [Watch the film with sound](https://abdulmunimjemal.github.io/nova/#demo): a budget, then a
meeting moved and a reply sent.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/pictures/app/thread-dark.webp">
  <img src="docs/pictures/app/thread-light.webp" alt="Nova's window: the conversation, with what Nova did for each request">
</picture>

## What it does today

- **Voice first.** Wake word "Hey Nova", a push-to-talk key (right Option: hold to talk, tap to switch the listening
  mode). Say stop, or "be quiet for an hour", in any words or language. Press Esc twice to stop a running task.
- **Local speech.** Speech recognition (Fluid Speech Pro, 25 languages; Parakeet v2 for English only is an option)
  and the Pocket TTS voice run on the Mac with MLX. A cloud voice and a
  real-time "live" mode (speech to speech) are optional.
- **No phrases to learn.** Nova has no list of commands. A small decision model on the Mac understands what you want:
  it stops at once when you say so, does single steps itself (scroll, open an app, press a button, a menu command, a
  task it has learned) with no cloud call, and passes everything else to the bigger model.
- **Computer use.** Nova reads the front app as elements (buttons, fields, page text), acts on them by name, and
  takes screenshots when it needs to see. Every action passes a safety gate. By default what you asked for runs,
  while a risky step you did not ask for (send, delete, pay, sign in) asks first, and passwords are never typed
  without asking. A stricter level asks before every such step.
- **App and site skills.** Nova works an app out from what it sees, with no built-in rules for single apps. You can
  add your own know-how for an app or a site ([docs/skills.md](docs/skills.md)).
- **Memory and learning.** Small, bounded memory sections (about you, people, projects) and skills that Nova writes
  from experience. Conversations are searchable. Every memory edit is logged and can be undone.
- **Day helpers.** To-dos, reminders and timers, a morning brief, background checks with quiet hours, and a short
  "while you were away" summary after the Mac sleeps. Schedule anything by
  saying it: a reminder, a routine or a whole request, at fixed times or times Nova looks up.
- **The services you already connected.** Gmail, Calendar, Slack, Notion, Jira, GitHub: what you connected in Codex, Claude
  Code, OpenCode or any other program that keeps MCP servers on your Mac, Nova finds in setup and uses as it is. Looking something up changes nothing; sending or changing happens when you
  ask for it. Faster for Google: the optional `gws` command line tool. Slack and Notion also work with your own tokens.
- **Hand off to a coding agent.** If you have Claude Code or Codex installed and signed in, Nova can hand them a
  question about your code, which they answer read-only unless you allow edits. When you ask for something to be made (a deck, a
  script, a document), the agent makes it in a new folder of its own under `Documents/Nova Work`, where it may write files and run
  commands.
- **Meetings.** A few minutes before, a short brief: who comes, where it was left, what is open, each point with its source.
  In a call, one press gives you words to say, what you missed or a recap, and a card comes by itself when you are asked
  something. Afterwards: notes where every point quotes what was said, your actions as proposed tasks, and linked pages about
  meetings, people and projects. Ask for minutes, a comparison or a follow-up at any time. Nova asks before each call and never
  speaks or types into it.
- **Web search** through the provider's built-in search, when the provider has one.
- **A window and a menu bar item** for the conversation, today, tasks, history, memory, skills, rules and settings.
- **An MCP server** (off by default) so other agents can use Nova's screen tools, in dry-run mode unless you allow
  more.
- **Tools for you:** `nova doctor` checks permissions, keys and models; `nova history` replays past tasks.

## Roadmap

- **More of what you connected.** Nova uses the services you connected in other programs. Next: the sign-ins some of those
  programs keep for themselves, and older kinds of MCP servers.
- **More done on your Mac.** Training the small decision model for everyday clicks and keystrokes, so that fewer simple steps
  need a cloud model.
- **Sooner.** Starting work on less of your sentence, and taking it back cleanly when you change your mind.
- **Away from your Mac.** Reaching Nova, and Nova reaching you, through a chat app on your phone.
- **Older macOS.** Testing on 14, 15 and 26. Nova is built and tested on macOS 27.

## Requirements

- A Mac with Apple silicon (M1 or newer). Nova's speech models need it.
- macOS 14 Sonoma or newer. It is built and tested on macOS 27; on older versions tell us what breaks.
- Xcode Command Line Tools (`xcode-select --install`) for `swiftc` and `codesign`.
- [uv](https://docs.astral.sh/uv/), which installs Python 3.12 and Nova's packages into `.venv`.
- An API key from one of the supported model providers (or a local model server).
- Disk space for the local models, about 2.3 GB, downloaded during setup: 810 MB for speech recognition, 141 MB for the
  voice and 1.4 GB for the decision model.
- Permissions, asked for during setup: **Microphone**, **Accessibility** (read apps, click and type), **Screen
  Recording** (screenshots). Optional: **Location** (time zone, "near me" questions, looked-up times) and
  **Automation** for Google Chrome (reading the front tab).

## Install

```bash
git clone https://github.com/abdulmunimjemal/nova nova
cd nova
./install.sh --check   # see what would happen, changes nothing
./install.sh
```

The installer checks the Mac, gets Python 3.12 and the packages into `.venv`, builds `Nova.app` into `~/Applications`, adds a
login item, and links the `nova` command into `~/.local/bin`. Nova runs from the folder you cloned. It never uses `sudo`.

There is also a disk image under [Releases](https://github.com/abdulmunimjemal/nova/releases). It holds the same code and the
same installer, so it needs the Command Line Tools and uv too.

Nova then opens a setup window: your name, the model downloads, a model provider and key, a model, the
services you already connected, the permissions and, if you like, your voice. Then Nova starts a short talk about what it can do for you. After that, say "Hey Nova".

More detail, including how to uninstall: [docs/getting-started.md](docs/getting-started.md).

The `nova` command:

```
nova start | stop | restart | status | log
nova key VENDOR          paste and test a key, saved in the Keychain
nova keys                which providers have a key (never the value)
nova models [VENDOR]     list models that work with Nova
nova doctor [--ping]     check permissions, keys, models and Nova's own parts
nova history             list and replay past tasks
nova update check|install  get the newest version (restart Nova after it)
nova uninstall           take Nova off this Mac; your data stays unless you add --data
```

## Model providers (bring your own key)

Pick a provider in setup, in the window's Settings, or by voice. Supported:

| Provider | Setting `provider.name` | Key |
|---|---|---|
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` |
| ChatGPT plan, through your Codex CLI | `chatgpt` | none (uses `codex login`) |
| Any other server that speaks the OpenAI API | `openai-compatible`, with `provider.base_url` | `OPENAI_COMPATIBLE_API_KEY` (optional) |
| Demo (scripted, no key, never acts) | `demo` | none |

The last one covers every other company with an OpenAI-style address, and a model server on your own Mac. Whatever you
pick, Nova tries the model with one small request first: it has to use a tool and read a picture. Nova sends long
instructions (tens of thousands of tokens), so a model on your own Mac needs a large context window and will be slow.

Keys are stored in the macOS login Keychain, service `Nova`, with the environment variable name as the account.
Nova also reads the environment variable itself, or a key file, as a fallback. Keys are never printed, logged or put
on a command line. Save one with `nova key openrouter` (the key is checked with one free request).

Live mode (speech to speech) has its own providers: OpenAI Realtime, Gemini Live, xAI, Azure Voice Live, or any
OpenAI Realtime compatible server.

## Configuration

Every rule and schedule is a setting with a safe default, stored in
`~/Library/Application Support/Nova/settings.json`. Change settings by voice ("Hey Nova, move my brief to 9",
"turn off background checks", "call me Sam") or in the window's Settings view. Every change is logged with its
source. The full list is in [docs/configuration.md](docs/configuration.md).

## Privacy

- Your voice is turned into text on the Mac and the sound stays there, unless you turn on Live mode or a cloud speech engine.
- While Nova is asleep it ignores, and sends nothing of, what is said without its name.
- Your words (as text) go to the model provider you chose. When you ask for something on the screen, the text of
  the front app and, when needed, screenshots go there too.
- Memory, skills, history, settings, voice ID and location stay on the Mac. Keys stay in the Keychain.
- There is no telemetry and no Nova server.
- Ask "Hey Nova, what leaves my Mac?" for the current answer based on your settings.

Details: [docs/privacy.md](docs/privacy.md).

## How it is built

Nova is a Python package (`novakit`) with a few small Swift programs: the launcher, two audio helpers, and on macOS 27 the app
in `macapp/` that shows the window and the mascot (older versions of macOS get the same pages in a plain window). The voice loop, the model ("the brain"), the hands (Accessibility, Chrome, input), the safety gate,
memory and the UI are separate parts. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Development

```bash
scripts/make_venv.sh
.venv/bin/python -m pytest tests -q -p no:randomly
```

The tests are offline: no real model calls, no real input events, no real accounts. More in
[CONTRIBUTING.md](CONTRIBUTING.md). What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Report security problems privately, as described in
[SECURITY.md](SECURITY.md).

## License

[PolyForm Noncommercial 1.0.0](LICENSE): read it, use it, change it and share it for anything that is not commercial. Schools,
charities and public research organizations may use it too. Commercial use is not allowed. So Nova is source available, and not
"open source" in the sense of the Open Source Initiative. In plain words: [docs/license.md](docs/license.md). Third-party code and models keep their own licences; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Acknowledgements

- [Freefall](https://github.com/walidboulanouar/freefall) (MIT). Much of Nova's computer use, safety gate,
  instant-command grammar, provider adapters, doctor and signed updates is ported from Freefall.
- [Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research (MIT). Nova's memory format, skill
  store, injection scan and context compaction are adapted from it.
- [Pocket TTS](https://huggingface.co/kyutai/pocket-tts) by Kyutai (CC-BY-4.0), the local voice, run with code adapted
  from [mlx-audio](https://github.com/Blaizzy/mlx-audio) (MIT). The default voice is by Alba MacKenna (CC BY 4.0).
- [Fluid Speech Pro](https://huggingface.co/FluidVoice-Labs/fluid-speech-pro-mlx) by FluidVoice (CC-BY-4.0), the
  default speech recognition: "Fluid Speech Pro by FluidVoice. Built on NVIDIA Parakeet TDT 0.6B v3 and Moondream
  Parakeet Ultra."
- [Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) by NVIDIA (CC-BY-4.0), run with
  [parakeet-mlx](https://github.com/senstella/parakeet-mlx), for speech recognition.
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache 2.0) and the CAM++ model from
  [3D-Speaker](https://github.com/modelscope/3D-Speaker) (Apache 2.0) for voice ID.
- [MLX](https://github.com/ml-explore/mlx) and [mlx-lm](https://github.com/ml-explore/mlx-lm) (MIT), and
  [d1-2B](https://huggingface.co/LiquidAI/d1-2B) by Liquid AI, run with code from
  [mlx-vlm](https://github.com/Blaizzy/mlx-vlm) (MIT), for the local decision model.
- [Simple Icons](https://simpleicons.org) (CC0) for the Anthropic, Google Gemini and OpenRouter marks in setup. The
  marks belong to their owners.
