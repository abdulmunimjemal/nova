---
title: Getting started
description: From nothing to your first spoken request - what you need, the installer, the setup film, accounts, updating and removing Nova.
---

# Getting started

From nothing to your first spoken request. Most of the time goes into downloads: about 2.3 GB of models, which arrive while you
go through setup.

## 1. Check the Mac

You need:

- Apple silicon (M1 or newer) and macOS 14 or newer. Nova is built and tested on macOS 27; older versions have had little testing.
- Xcode Command Line Tools: `xcode-select --install`.
- [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh | sh`.
- A key from one model provider, or a ChatGPT plan with the Codex command line tool. [Which one?](models.md)
- About 5 GB of free disk space: 2.3 GB for the models, the rest for Python packages and room to unpack.

## 2. Get the code

```bash
git clone https://github.com/abdulmunimjemal/nova nova
cd nova
```

Nova runs from this folder. Put it where you want it to live before you install.

You can also download the disk image from [Releases](https://github.com/abdulmunimjemal/nova/releases), open it, and read "Read me
first". It copies Nova to `~/Nova` and runs the same installer, so you need the tools above for it too.

## 3. Run the installer

```bash
./install.sh --check
```

This lists what the installer would do and any problem it finds (wrong macOS, Rosetta shell, missing compiler,
missing uv). It changes nothing. When it says "Ready to install":

```bash
./install.sh
```

The installer:

1. gets Python 3.12 and Nova's packages into `.venv`;
2. builds two audio helpers;
3. makes a signing identity for this Mac, so that macOS keeps Nova's permissions across updates, and builds and signs
   `~/Applications/Nova.app`. The app remembers the folder Nova is in;
4. on macOS 27 with its developer tools, builds the Mac app that shows the window and the mascot. Other Macs get the same pages in
   a plain window;
5. writes a login item (`~/Library/LaunchAgents/local.nova.assistant.plist`) and starts Nova;
6. links the `nova` command to `~/.local/bin/nova`. Add `~/.local/bin` to your `PATH` if it is not there.

## 4. First-run setup

<video controls preload="none" playsinline width="1040" height="720" poster="../media/setup.jpg" aria-label="Film of the setup, one minute and nine seconds, with captions">
  <source src="../media/setup.mp4" type="video/mp4">
  <track kind="captions" src="../media/setup.vtt" srclang="en" label="English" default>
</video>

*The real setup in sample mode, told by Nova's own voice. A little over a minute.*

Nova opens its setup window the first time. The steps:

| Step | What you do |
|---|---|
| Name | What Nova should call you. Optional. |
| Download | One button. The models that hear, speak and decide on your Mac (about 2.3 GB) arrive while you go on. Downloads resume after a drop or a sleep, and every file is checked against a pinned SHA-256. Not shown when they are there already. |
| Provider | Pick OpenRouter, Anthropic, OpenAI or Google Gemini, or open "More providers" for a ChatGPT plan or another server. |
| Key | Paste the key and press Test. A problem shows the reason and the fix. The key goes into the Keychain. |
| Model | The fastest good model is already picked. Nova tries another one with one small request when you pick it. |
| Permissions | Microphone, Accessibility and Screen Recording on one page. Each turns green once it is on. |
| Your voice | Optional. Read three sentences to teach Nova your voice, and one to test it. If it fails twice, setup skips it and keeps nothing. |
| Ready | Nova tries out hearing, speaking, quick decisions and your model, and says what to fix if one fails. |

Then Nova starts talking: what it can do for you, what it found on this Mac, and what you would like set up. Answer
out loud, or skip it. Say "let's set you up" later to go on with it.

If you skipped the voice step, Nova offers once in that talk to learn your voice from what you say, with nothing to
read out. Say "forget my voice" to delete it.
Other voices are not shut out by default; set `speech.voice_id` to `gate` if you want that.

You can run setup again from the window's Settings.

## 5. Talk to Nova

- Say **"Hey Nova"** and then your request, or hold **right Option** while you speak.
- Tap right Option to switch between passive listening (the wake word) and active listening (everything you say
  is for Nova, until you tap again or stay quiet for 10 minutes).
- Say **"stop"** to interrupt Nova. Press **Esc twice** to stop a task on the screen.
- Say **"go to sleep"** or **"that's all"** to end a conversation.
- **Shift+Command+Space** opens a box to type in.

Nova learns your voice if you let it, and [there is more you can say](using-nova.md). Try a few requests:

```
Hey Nova, set a timer for five minutes.
Hey Nova, open Safari.
Hey Nova, what's the weather in Lisbon this weekend?
Hey Nova, make a three slide Keynote deck about our team offsite.
Hey Nova, what leaves my Mac?
```

While another app uses the microphone (a call, a dictation, a recorder), Nova closes its own, so it cannot disturb that
app, and answers in writing. Hold the talk key to talk to Nova then. It takes the microphone back a few seconds after the
other app is done. If you want "Hey Nova" to work during calls too, say so (`speech.when_mic_in_use` = `listen`).

## 6. The `nova` command

```
nova status              is Nova running?
nova start | stop | restart
nova log                 follow the log
nova doctor              check permissions, the key, models and Nova's parts; says what to fix
nova doctor --ping       the same, plus one free request to prove the key works
nova key openrouter      paste a key (hidden), test it, save it in the Keychain
nova keys                which providers have a key and where it comes from
nova models openrouter --vision --tools
nova history             list past tasks; nova history replay ID replays one
nova box                 open the menu bar box
nova update install      get the newest version, then: nova restart
nova uninstall           take Nova off this Mac
```

## Mail, calendar and other services

There is nothing to set up. If you connected Gmail, a calendar, Notion, GitHub, Slack or anything else to Codex, Claude Code or
another program that keeps MCP servers on your Mac, Nova finds it after you agree in setup and uses it as it is. Your sign-ins
stay in those programs. Setup shows what was found and what still needs a sign-in there.

Ask "what's on my calendar tomorrow?" or "any mail from Sam?". When you only ask something, Nova gets only the tools that read,
so a question cannot change anything. In Settings, under Connected services, you can look again or switch a service off.

Nothing connected yet? Connect a service in one of those programs, then choose "Look again". Until then Nova works with mail and
calendars in the app on your screen. These other ways are optional:

- **Gmail and Google Calendar, faster.** Install the Google Workspace command line tool (`gws`, from
  github.com/googleworkspace/cli) and sign in with `gws auth login`. Nova then reads mail and the calendar directly. Each gws
  config folder is one account: `~/.config/gws` is "default", and a second account signed in with
  `GOOGLE_WORKSPACE_CLI_CONFIG_DIR=~/.config/gws-school gws auth login` is "school". Rename accounts or set a quota project in
  `~/.config/voice-assistant/connectors.json`.
- **Slack and Notion with your own token.** Put it in `~/.config/voice-assistant/keys/slack` or `.../notion` and turn on
  `accounts.slack.enabled` or `accounts.notion.enabled`.
- **Coding agents.** If Claude Code (`claude`) or Codex (`codex`) is installed and signed in, Nova finds it. Ask
  "ask my coding agent ..." or just ask about your code.

## Update

```bash
nova update check        # is there a newer version?
nova update install      # get it and build it
nova restart
```

This works for a copy from `git clone`. If you came from the disk image: stop Nova (`nova stop`), download the new one, and install
it the same way. The old folder is moved aside and your data stays.

## Something does not work

Run `nova doctor`, and see [When something is wrong](troubleshooting.md).

## Uninstall

```bash
nova uninstall           # the app, the login item, the command and its macOS permissions
nova uninstall --data    # also memory, history, settings, models, logs and keys; it asks first
```

Then delete the Nova folder. What Nova made for you in `Documents/Nova Work` is never touched.
