---
title: Skills
description: What a Nova skill is, how Nova writes its own, and how to teach it an app or a website with a short Markdown file.
---

# Skills

A skill is a folder with a `SKILL.md` file: YAML front matter, then Markdown text for the model to read. Nova uses
the [agentskills.io](https://agentskills.io) format, the same one other agent tools use, so skills can be shared.

There are two kinds:

- **App and site skills** tell Nova how to work fast in one app or website. Their front matter names the apps or
  sites they cover. When that app is in front (or that site is open), Nova adds the skill's text to what the model
  sees, next to your own notes for that app. They can also define quick named actions that run without the model.
- **Nova's own skills** are procedures it writes after working out a multi-step task, and improves as it uses them.
  The model sees a list of them and loads one with its `use_skill` tool.

## Where skills come from

Nova ships with no app or site skills: it works an app out from what it sees on screen. They come from you. Your own
win over a pack's when two have the same name:

1. Installed packs: `~/Library/Application Support/Nova/skills/.packs/<pack>/**/SKILL.md`
2. Your own: `~/Library/Application Support/Nova/skills/<name>/SKILL.md`

## Writing an app or site skill

````markdown
---
name: bear-notes
description: Write and find notes fast in Bear
metadata:
  apps: [bear]
---
- New note: key cmd+n. The first line becomes the title.
- Search all notes: key cmd+shift+f, type the words, key return.
- Tags are words starting with #, typed anywhere in the note.
- Never delete a note unless the user asked; deleting asks first.

```actions
- {name: new-note, when: start a new note, steps: [{do: key, keys: cmd+n}]}
- {name: find, when: search all notes, text: true, steps: [{do: key, keys: cmd+shift+f}, {do: type, text: "{text}"}, {do: key, keys: return}]}
```
````

Front matter:

| Field | Required | Notes |
|---|---|---|
| `name` | yes | Lowercase letters, digits, `.`, `_`, `-`; at most 64 characters. The folder usually has the same name. |
| `description` | yes | One line, at most 300 characters. |
| `metadata.apps` | one of these two | App names as macOS shows them, lowercase (`bear`, `visual studio code`). `"*"` means every app. |
| `metadata.sites` | one of these two | Part of the address (`example.com/app`). Matched against the front tab's address. |

A skill with neither `apps` nor `sites` is not an app or site skill. `apps` and `sites` may also sit directly in the
front matter or under `metadata.nova`.

The body:

- Short bullets of know-how: which keys, which menu paths, what to check, what never to do.
- Only the first 3,500 characters are added for an app or site, so put the most useful lines first.
- Write steps the way the model acts: "key cmd+n", "click the search field", `{"do": "menu_pick", "path": "View > Outline"}`.
- Do not paste secrets. Every skill is scanned for text that looks like an injected instruction or a secret, each
  time it is read; a skill that fails the scan is ignored.

### Named actions

A fenced block with the language `actions` lists quick actions. Nova's router can run them directly, with no model
call, when your whole request matches one ("new note", "search my notes for invoices"). Each entry:

| Field | Meaning |
|---|---|
| `name` | Short name, lowercase. |
| `when` | When to use it, in plain words. The router reads this. |
| `text` | `true` if the action takes text from the request; `{text}` in a step is replaced by it. |
| `steps` | A list of steps. Common ones: `{do: key, keys: cmd+n}`, `{do: type, text: "..."}`, `{do: wait, ms: 500}`, `{do: menu_pick, path: "Edit > Find"}`. |

Every step still goes through the safety gate, like any other action.

## Adding your own skill

- **Just for you:** create `~/Library/Application Support/Nova/skills/<name>/SKILL.md`. Nova notices new and
  changed files on the next read; no restart is needed.
- **A pack:** a git repository (https only) or a folder holding skill folders. Ask "Hey Nova, install the skills from
  https://github.com/you/your-skills". Nova copies the pack, scans every `SKILL.md`, and refuses the whole pack if
  one file looks unsafe, is a link, or is larger than 60 KB. Nothing in a pack is ever run. Remove it with "remove
  the your-skills skill pack".

## Nova's own skills

Nova writes these itself after a conversation (the learning step), or when you ask ("remember how you did that as a
skill"). Each change keeps the previous version as `SKILL.prev.md`; deleted skills are moved to `skills/.archive/`.
They use the same front matter (`name`, `description`, optional `metadata`) and a body of up to 20,000 characters.
You can read them in the window's Skills view. To change or remove one, ask Nova, or edit the file.
