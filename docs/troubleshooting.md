---
title: When something is wrong
description: What to check when Nova does not hear you, does nothing on the screen or stays silent, and how to report a problem.
---

# When something is wrong

Start with this. It checks the permissions, your key, the models and Nova's own parts, and says what to do:

```bash
nova doctor
```

If the Terminal does not know `nova`, use `~/.local/bin/nova doctor`.

| What you see | What to do |
|---|---|
| Nova does not hear you | Look at the menu bar: while another app uses the microphone, Nova closes its own. Hold right Option to talk anyway. Then check the input in System Settings, under Sound. |
| It hears you but does nothing on the screen | It needs Accessibility and Screen Recording, in System Settings under Privacy & Security. Restart Nova after switching them on: `nova restart`. |
| The permission is on, and Nova says it is off | Remove Nova from that list with the minus button, add it again, and restart it. This can happen after a rebuild. |
| It answers in writing only | Another app is recording, or it is quiet time. Ask "why are you quiet?". The voice may also still be downloading. |
| It answers people or videos in the room | Teach it your voice: "learn my voice". Then set `speech.voice_id` to `gate`, so that it listens to you only. |
| "No credit or billing" | The key is right, and the account behind it has no credit. |
| It is slow | Choose a faster model in Settings. `nova log` shows how long each answer took. |
| Two Novas, or none | `nova stop`, then `nova start`. |
| macOS will not open the installer | It is not signed by Apple yet. Install from the code instead: [Getting started](getting-started.md). |

## Reading the log

`nova log` shows it live. The file is `~/Library/Logs/voice-assistant/nova.log`. It holds what you said and what Nova answered, so
look through it before you show it to anyone.

## Reporting a problem

[Open an issue](https://github.com/abdulmunimjemal/nova/issues/new/choose) with what you asked, what happened, and what `nova
doctor` says. For a security problem use the
[private way](https://github.com/abdulmunimjemal/nova/security/policy).
