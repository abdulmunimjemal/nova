---
title: How a conversation works
description: How Nova listens, works and talks at the same time, with the time each part takes, measured on one Mac.
hide: [toc]
---

# How a conversation works

Nova listens, works and talks at the same time. Several small parts share the work.

| Part | Where | Time |
|---|---|---|
| Hears eight seconds of speech | your Mac | 86 ms |
| Knows that you said stop | your Mac | 110 ms |
| Picks one simple step | your Mac | 326 ms |
| Starts a sentence | your Mac | under 10 ms |
| First words of the bigger model | cloud | 1.23 s |
| **Your last word to Nova's answer** | | **2.3 s** |

Medians on one M4 Pro, December 2026.

- Work starts before your sentence ends. What cannot be undone waits until you have finished, and is dropped when you say stop, whatever your settings.
- Change your mind, and Nova puts back what it began.
- Lookups run side by side. The screen is one thing at a time.
- Long jobs go to a coding agent, up to four at once.

The idea comes from [A Cascaded Approach to Duplex Problems](https://avartha.ai/blog/cascaded-approach-to-duplex/).
