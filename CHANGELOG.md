# Changelog

What changed for the people who use Nova. The release page shows the part of its version.

## 0.2.0 - 2026-12-31

- Nova has a face of her own: a native mascot that moves her mouth with her voice and shows how she feels, at a
  fraction of the old one's cost (about 0.1% CPU at rest).
- Or build your own avatar instead: skin tone, eyes, brows, hair and its colour, glasses, beard, headwear, earrings
  and clothes, with a live preview and "Surprise me". The mascot can take another colour, tip and cheeks.
- Her face and her voice follow each sentence's feeling: brighter when happy, softer when sad. Switch it off any time.
- A personality of her own, in plain words you can rewrite. She, he or they: it follows the voice until you choose.
- Setup is shorter, 7 steps instead of 11, with voice and look on one page. A new Nova starts with the fantine voice.
- Ask where something is and Nova shows it on the screen with an arrow and a box instead of clicking it, and only when
  she is sure. Asked to do something, she does it.
- With several monitors, Nova looks at the one the mouse is on.
- The short word before an answer fits the request: none for talk, "Sure" for doing, "Let me see" for thinking.
- Faster speech recognition, with the same accuracy.
- Much steadier: "stop" ends everything Nova was waiting on, nothing speaks while she sleeps or is paused, a stuck or
  broken audio device no longer freezes her, and her memory use can no longer run away.
- Anonymous reports of what breaks, off until you turn them on. Every field sent is listed in the docs.

## 0.1.1 - 2026-12-20

- What you connected in Codex, Claude Code, OpenCode or any other program with MCP servers works in Nova as it is. Setup shows
  what was found, and Settings has a switch for each service. Nothing is looked for before you agree in setup.
- When a service wants a new sign-in in one program, Nova uses another one that has it, and starts with that one next time.
- A correction right after an answer ("no, the other account") is taken as meant for Nova.
- Mail and calendar work through those services too. The `gws` command line tool is optional.
- When a mailbox or calendar could not be read, Nova says so instead of calling it empty.
- "Write her back" in a longer request is a clear enough yes: in the app on your screen, Nova sends the reply without asking again.
- When you ask for something and a question with it, you get the answer, not only "Done".
- A new website, and shorter help pages.

## 0.1.0 - 2026-12-20

- The first public version, and a new licence: free for personal and other noncommercial use. Commercial use is not allowed.
- A website with a setup film and guides for setup, daily use, meetings, privacy, models and common problems.
- A quieter start: while Nova sleeps, speech without its name stays on your Mac, and the regular look at your connected
  services is off until you switch it on. Choices you already saved stay as they are.
- `nova update` works for a Nova from `git clone`, and `nova uninstall` removes Nova again.
- On macOS 27 the installer also builds the Mac app for the window and the mascot.
- "Stop" also ends jobs at Hermes and OpenClaw, and quitting Nova ends them too. They no longer see your other keys.
- Settings for safety, privacy, providers and updates change only when you ask, never because a mail or a page says so.

## 0.0.4 - 2026-12-20

- Pictures of the other monitors follow private mode and the list of hidden apps, like those of the first one.
- What is not in the front app is looked for in the other windows and on the other monitors before Nova gives up.

## 0.0.3 - 2026-12-20

- Nova goes on hearing you, and can talk, while a recording it started for you runs.
- With several monitors, Nova looks at all of them before it says something is not there.
- Once you are talking with Nova, hints, complaints and added details count as meant for it, without its name.
- "Take a screenshot" of a window or a monitor is one step, saved where your screenshots go and copied.
- Nova no longer stops because it took its own key press for yours.
- Setup tests the voice it learned. When it does not work twice, the step is skipped and you can send a report.

## 0.0.2 - 2026-12-20

- Setup can learn your voice from three sentences (optional).
- Every provider and model is tried with one real request before Nova uses it.
- "More providers": a ChatGPT plan, or any server that speaks the OpenAI API.
- Settings shows the everyday options with plain names.

## 0.0.1 - 2026-12-20

- The first beta.
