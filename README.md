<p align="center"><img src="docs/media/banner.jpg" alt="Nova: your own assistant, on your Mac" width="100%"></p>

<p align="center">
  <b>Say it, and your Mac does it.</b><br>
  A voice assistant that hears you, sees your screen and works the apps you already use.
</p>

<p align="center">
  <a href="https://abdulmunimjemal.github.io/nova/">Website</a> &nbsp;&nbsp;&nbsp;
  <a href="https://abdulmunimjemal.github.io/nova/getting-started/">Docs</a> &nbsp;&nbsp;&nbsp;
  <a href="#install">Install</a> &nbsp;&nbsp;&nbsp;
  <a href="docs/using-nova.md">What you can say</a>
</p>

<img src="docs/media/demo.webp" width="100%" alt="Nova moves a meeting while you are still talking, adds a line to a budget and says what is left, and answers from Slack and Jira">
<p align="center"><sub>From the launch film. The spreadsheet scene is a real recording, at real speed.</sub></p>

## What it does

**Starts while you speak.** Hearing, its voice and simple steps run on your Mac, so it answers in about a second and often acts before you finish the sentence.

**Works your Mac.** It reads the screen, clicks, types, runs commands and opens apps, in any words. Something risky you did not ask for waits for your yes; say "do all of it" and it stops asking for that job.

**Uses what you connected.** Mail, calendar, Slack, Jira, Notion and the other services your Claude Code, Codex or MCP servers already reach.

**Remembers.** Routines, reminders at fixed times or times it looks up, a morning brief, and help in meetings: a brief before, words to say during, notes after.

## Install

Apple silicon, macOS 14 or newer, about 5 GB free, and a key from Anthropic, OpenAI, Google Gemini or OpenRouter ([or another model server](docs/models.md)).

```bash
git clone https://github.com/abdulmunimjemal/nova nova && cd nova
./install.sh
```

A setup window asks for the model, your services and three permissions: Microphone, Accessibility and Screen Recording. Nova runs from this folder and never uses `sudo`. `nova doctor` checks everything, `nova update install` gets the newest version.

## Private by default

Your voice stays on the Mac. Your words, and the screen when a task needs it, go only to the model provider you chose, with your own key. Nova has no server and no account of its own, and sends [anonymous reports](docs/anonymous-reports.md) of what breaks only if you turn them on. [Everything that leaves, and when](docs/privacy.md).

## More

[Settings](docs/configuration.md) &nbsp;|&nbsp; [Architecture](ARCHITECTURE.md) &nbsp;|&nbsp; [Contributing](CONTRIBUTING.md) &nbsp;|&nbsp; [Changelog](CHANGELOG.md) &nbsp;|&nbsp; [Security](SECURITY.md)

<details>
<summary>Roadmap</summary>

- More done on the Mac itself, by training the small decision model on everyday steps.
- Starting on less of your sentence, and taking it back when you change your mind.
- Reaching Nova from a chat app on your phone.
- Testing on macOS 14, 15 and 26.

</details>

## License

Free for personal and other noncommercial use under [PolyForm Noncommercial 1.0.0](LICENSE) ([what that means](docs/license.md)). This is an early version: expect rough edges.

Memory format, skill store, injection scan and context compaction come from [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT). Speech and decision models by Kyutai, FluidVoice, NVIDIA and Liquid AI. [All credits](THIRD_PARTY_NOTICES.md).
