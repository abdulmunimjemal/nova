---
title: Getting started
description: Install Nova on a Mac, set it up, connect your services, update it and remove it.
---

# Getting started

![Nova, a round purple figure with a small star on its antenna](pictures/mascot.svg){ .hello width=200 height=200 }

## Before you start

- A Mac with Apple silicon, macOS 14 or newer. Nova is tested on macOS 27.
- About 5 GB of free space, 2.3 GB of it for models.
- A [key from one model company](models.md), or a ChatGPT plan.
- Apple's command line tools and [uv](https://docs.astral.sh/uv/):

```bash
xcode-select --install
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Install

```bash
git clone https://github.com/abdulmunimjemal/nova nova
cd nova                  # Nova runs from here: put it where it can stay
./install.sh --check     # only says what it would do
./install.sh
```

??? note "What the installer does"
    It never uses `sudo`. It puts Python 3.12 and the packages in `.venv`, builds `~/Applications/Nova.app` with a signing
    identity for this Mac (so that permissions survive updates), adds a login item, starts Nova, and links the `nova` command into
    `~/.local/bin`. Add that folder to your `PATH` if it is not there.

??? note "From a disk image instead"
    Each [release](https://github.com/abdulmunimjemal/nova/releases) has one. It copies Nova to `~/Nova` and runs the same
    installer, so it needs the same tools. Apple has not signed it yet, and macOS may refuse to open it.

## Set up

A window leads you through your name and the one download, your key, the model, the permissions and, if you like, your voice
and how Nova sounds and looks.

<video controls preload="none" playsinline width="1040" height="720" poster="../media/setup.jpg" aria-label="Film of the setup, one minute and nine seconds, with captions">
  <source src="../media/setup.mp4" type="video/mp4">
  <track kind="captions" src="../media/setup.vtt" srclang="en" label="English" default>
</video>

Then say **"Hey Nova, what can you do?"** or pick something from [what you can say](using-nova.md).

## Mail, calendar and other services

What you connected in Codex, Claude Code or any other program that keeps MCP servers on your Mac works in Nova once you agree in
setup. Connected one later? Settings, Connected services, **Look again**.

??? note "Other ways, all optional"
    - **Google, faster:** install [gws](https://github.com/googleworkspace/cli) and run `gws auth login`. Each config folder is an
      account: `GOOGLE_WORKSPACE_CLI_CONFIG_DIR=~/.config/gws-school gws auth login` adds "school". Names and a quota project go in
      `~/.config/voice-assistant/connectors.json`.
    - **Slack or Notion with your own token:** put it in `~/.config/voice-assistant/keys/slack` or `.../notion` and turn on
      `accounts.slack.enabled` or `accounts.notion.enabled`.

## Update

```bash
nova update install
nova restart
```

With the disk image: `nova stop`, then install the new one the same way. Your data stays.

## Remove

```bash
nova uninstall           # the app, the login item, the command, the permissions
nova uninstall --data    # also your data, the models and your keys; it asks first
```

Then delete the Nova folder. What Nova made in `Documents/Nova Work` is never touched.

??? note "All `nova` commands"
    ```
    nova status | start | stop | restart | log
    nova doctor              check everything; --ping also tests the key
    nova key openrouter      paste a key, test it, save it
    nova keys                which providers have a key
    nova models openrouter --vision --tools
    nova history             past tasks; nova history replay ID
    nova box                 open the menu bar box
    nova update check        is there a newer version?
    ```
