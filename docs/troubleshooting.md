---
title: When something is wrong
description: What to check when Nova does not hear you, does nothing on the screen or stays silent, and how to report a problem.
hide: [toc]
---

# When something is wrong

```bash
nova doctor     # or ~/.local/bin/nova doctor
```

It checks everything and says what to do.

| What you see | What to do |
|---|---|
| It does not hear you | Another app may have the microphone. Hold right Option, or set `speech.when_mic_in_use` to `listen`. |
| It does nothing on the screen | Allow Accessibility and Screen Recording in System Settings, then `nova restart`. |
| The permission is on, Nova says off | Remove Nova from that list, add it again, restart it. |
| It only writes | Ask "why are you quiet?" |
| It answers other people | "Learn my voice", then set `speech.voice_id` to `gate`. |
| "No credit or billing" | The account behind your key is empty. |
| It is slow | Choose a faster model. `nova log` shows the times. It also holds what you said: read it before you share it. |

Still stuck? [Open an issue](https://github.com/abdulmunimjemal/nova/issues/new/choose) with what `nova doctor` says. Security
problems go [here, privately](https://github.com/abdulmunimjemal/nova/security/policy).
