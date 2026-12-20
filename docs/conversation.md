---
title: How a conversation works
description: How Nova listens, works and talks at the same time, with the time each part takes, measured on one Mac.
---

# How Nova holds a conversation

How Nova listens, works and talks at the same time, for readers who want to know what happens inside.
The design owes a lot to Avartha's post "A Cascaded Approach to Duplex Problems"
(https://avartha.ai/blog/cascaded-approach-to-duplex/): full duplex is a capability, not an architecture, and a
chain of separate models can have it when the work is split by responsibility.

Numbers are from one Mac (M4 Pro), December 2026. "Log" means the last 100 to 300 real turns on it.

## The parts

| Responsibility | What does it | Where it runs | Time |
|---|---|---|---|
| Reflexes: go quiet when the user speaks, stop when told | voice activity; d1-2B judges "stop", "wait", "be quiet" in any words (`novakit/brain/decide/orders.py`) | this Mac | 32 ms frames, then 110 ms |
| Perception: what was said so far | Fluid Speech Pro on the sentence so far | this Mac | 27 ms for 1 s of speech, 86 ms for 8 s, 296 ms for 30 s |
| Quick judgement: stop, sleep, not for Nova, is the sentence over, how hard is it | d1-2B, one pass | this Mac | 42 to 124 ms median (bench) |
| One simple step: open an app, scroll, a button, a menu command, a learned task | d1-2B picks it from a list of what is possible right now | this Mac | 326 ms median (bench/direct_bench.py) |
| Is this for Nova? (no wake word, unsure) | the cloud model, small question | cloud | 890 ms median, 1.2 s p90 (log) |
| Deliberation: what to say and do | the user's chosen model, with tools | cloud | first words 1.23 s median, 1.69 s p90 (log) |
| Execution: screen, lookups, voice | Accessibility, Chrome, Pocket TTS | this Mac | first sound of a sentence under 10 ms |
| Long jobs | the user's coding agents, in the background | this Mac and cloud | minutes |

From the end of the user's words to Nova's answer: 2.3 s median, 3.8 s p90 (log). A short recorded "Sure." fills the
gap after 0.5 s.

## What happens while the user talks

1. Sound arrives in 32 ms frames. In a conversation the sentence so far is transcribed every 0.5 s.
2. An order to stop acts at once, before the sentence ends, when the local model is sure of it. There are no stop words;
   only the bare word "stop" still works when that model is not there.
3. **Work begins before the sentence ends** (`novakit/app/ahead.py`). The local model is asked at which of the last
   words the sentence could have ended, the same question that ends a turn. Everything up to there starts at once, and
   later parts join the running work. There are no word lists. Without the local model nothing starts early.
4. **A changed mind is fine.** When later words change the request, the model puts back what it began and does the new
   thing. What cannot be undone (sending, deleting, buying: the safety gate says which) waits until the user has
   stopped, and does not run if they said more or said stop. This holds with confirmations off too.
5. Working and talking are separate. Tools run at once; an answer is held until the user stops, said if nothing more
   came, and dropped if more did, because the model then answers all of it together.
6. After 190 ms of quiet the transcript of the whole sentence is made. At the first quiet the local model is asked
   whether the sentence is finished (`novakit/brain/decide/turn.py`): the turn ends sooner when it is, and later when the
   user is only thinking. Without it, 500 ms of quiet ends the turn.

## Doing several things at once

- Lookups in one reply (mail, calendar, past talks, hard thinking) run at the same time, beside the screen steps, and
  start while the model still writes the rest of its reply (`novakit/brain/parallel.py`).
- Screen work is one thing at a time: one pointer, one keyboard.
- Long jobs go to a coding agent in the background, up to four at once; the result arrives as an event.
- There is no fork of the conversation yet: a lookup that needs several steps still holds the main loop.

## Known gaps

- A sentence that is never complete before its end starts the model's request only after the turn is over: 1.2 s to
  its first words, all of it on the critical path.
- Who the words are for is asked of the cloud in the unsure cases, about 0.9 s.
- The model cannot choose to stay silent or to speak up at a moment of its own; "[silent]" exists only as a reply.
- No backchannel ("mm-hm") while the user talks at length.
- What the user actually heard when they cut in is tracked per sentence, not per word.
