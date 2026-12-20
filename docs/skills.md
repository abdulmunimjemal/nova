---
title: Skills
description: What a Nova skill is, how Nova writes its own, and how to teach it an app or a website with a short Markdown file.
hide: [toc]
---

# Skills

A skill is a short text that tells Nova how to do something. Nova writes its own when a task worked. You can write one for an app or
a site, in the [agentskills.io](https://agentskills.io) format.

## Write one

Save it as `~/Library/Application Support/Nova/skills/bear-notes/SKILL.md`. No restart needed.

````markdown
---
name: bear-notes
description: Write and find notes fast in Bear
metadata:
  apps: [bear]
---
- New note: key cmd+n. The first line becomes the title.
- Never delete a note unless the user asked.

```actions
- {name: new-note, when: start a new note, steps: [{do: key, keys: cmd+n}]}
```
````

Put the most useful lines first: 3,500 characters of an app or site skill are read. Never put a secret in it.

??? note "Every field"
    | Field | Meaning |
    |---|---|
    | `name` | Lowercase letters, digits, `.`, `_`, `-`; at most 64. |
    | `description` | One line, at most 300 characters. |
    | `metadata.apps` | App names in lowercase. `"*"` is every app. |
    | `metadata.sites` | Part of the address, like `example.com/app`. |
    | `actions` | Optional. Run without a model when the request matches `when`. |
    | `text: true` | The action takes words from the request, as `{text}`. |
    | `steps` | `{do: key, keys: cmd+n}`, `{do: type, text: "..."}`, `{do: wait, ms: 500}`, `{do: menu_pick, path: "Edit > Find"}` |

    An app or site skill needs `apps` or `sites`. Every step passes the same safety check as any other.

## Install a pack

"Hey Nova, install the skills from https://github.com/you/your-skills." Nova checks every file, refuses the pack if one looks unsafe,
and runs nothing in it. "Remove the your-skills skill pack" takes it off.

??? note "When a pack or skill is refused or not used"
    A pack is a folder or an https git repository. It is refused when a file in it is a link or larger than 60 KB. Your own skill wins
    over one of a pack with the same name. The version before a change is kept as `SKILL.prev.md`, a deleted skill in `skills/.archive/`.
