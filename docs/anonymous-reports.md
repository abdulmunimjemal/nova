---
title: Anonymous reports
description: What Nova reports about what breaks, every event and field, what is never sent, and how to turn it off.
---

# Anonymous reports

So that what breaks gets fixed, Nova can tell its makers what failed, where and how long things took. It is **off** until
you turn it on, and without a project key it does nothing at all: nothing is queued and nothing touches the network.

## Turning it on or off

- The switch on the last page of setup.
- **Settings**, under Anonymous reports.
- By voice: **"Hey Nova, stop sending reports."**

The setting is `telemetry.enabled`. Turning it off also throws away whatever had not been sent yet.

## Every event and field

Each report has these:

| Field | What it is |
|---|---|
| `distinct_id` | a random id made on first use and kept in `telemetry_id` in Nova's data folder. Nothing about the Mac goes into it; delete the file for a new one |
| `nova_version`, `macos_version` | version numbers |
| `timestamp` | when it happened, to the second, UTC |
| `$process_person_profile` | always false: PostHog keeps no profile of a person |
| `$geoip_disable` | always true: PostHog is told not to work out a place from the address |

Then, by event:

| Event | Field | Values |
|---|---|---|
| `nova_started` | (none) | |
| `nova_turn` | `outcome` | done, failed, handed (to the model), shown, refused, asked (waits for your yes), stopped |
| `nova_turn` | `path` | local_step, light_chat, model, guide |
| `nova_first_sound` | `first_sound_ms`, `model_ms`, `voice_ms` | milliseconds |
| `nova_error` | `where` | speech, model |
| `nova_error` | `error_type` | the error's class name, like `TimeoutError`, never its message |
| `nova_crash` | `where` | main, thread |
| `nova_crash` | `error_type` | the error's class name |
| `nova_memory_guard` | `action` | freed, restart |
| `nova_memory_guard` | `memory_mb`, `limit_mb` | megabytes |
| `nova_audio_restart` | `reason` | stopped, silent |
| `nova_audio_restart` | `echo_cancel` | true or false |

## What is never sent

Your words and Nova's, transcripts, sound, screen contents, app and window titles, file names and paths, contacts,
messages, web addresses, email addresses, keys, error messages and stack traces, and hardware ids.

The code holds to this: a report is built from the fixed list above, where each field is a choice from a list, a number,
a yes or no, or an error's class name. Anything else is dropped, so no field can carry free text.

## Where it goes

To [PostHog](https://posthog.com), in the US (`https://us.i.posthog.com`), over HTTPS, in small batches in the background.
As with any web request, the server it reaches sees your internet address. When the network is away, up to 200 reports
wait in memory, the oldest dropped first, and they are gone when Nova quits.

## For a build of your own

`telemetry.posthog_key` and `telemetry.host`, or the environment variables `NOVA_POSTHOG_KEY` and `NOVA_POSTHOG_HOST`,
send the reports to your own PostHog project. Settings win over the environment. Only you can change these two: Nova
cannot change them by voice.
