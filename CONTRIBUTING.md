# Contributing to Nova

Thank you for helping. This page covers setup, tests, the house style, and how to add a skill.

## Set up for development

You need an Apple silicon Mac with macOS 14 or newer, Xcode Command Line Tools and
[uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/abdulmunimjemal/nova nova
cd nova
scripts/make_venv.sh
```

You do not need `Nova.app`, the models or the audio helper to run the tests: the tests that would need them use fakes.
To try your change in the real app, run `./install.sh` and then `nova restart`.

Add a Python package only when it is truly needed, and only into `.venv`
(`uv pip install --python .venv/bin/python <package>`), then pin it in `requirements.txt`. Prefer the standard
library.

## Tests and checks

Run these before you open a pull request:

```bash
.venv/bin/python -m pytest tests -q -p no:randomly      # the whole suite, offline
uvx ruff@0.14.14 check                                  # undefined and unused names
.venv/bin/python scripts/smoke_start.py --seconds 10    # Nova starts with fake audio and a fake model, answers, quits
.venv/bin/python -c "import nova"                       # from the repo root
.venv/bin/python -I bench/speed_bench.py --runs 3       # optional: the offline speed bench
```

`tests/test_imports.py` imports every module in a clean interpreter and checks every import statement and every
module name written as a string. `tests/test_start_smoke.py` starts `nova.py` end to end with fakes.

Rules for tests:

- No paid API calls, no real accounts, no real email.
- No real input: no mouse moves, clicks, keystrokes, posted events, moved windows, or AppleScript that clicks or
  types. Use the fakes in `tests/conftest.py`, `scripts/smoke_start.py`, or the headless browser benches.
- Never start, stop or restart a running Nova from a test or a script.
- Write only under `tmp_path`: point `NOVA_DATA_DIR` there, or patch `novakit.core.paths` once, so nothing touches
  `~/Library/Application Support/Nova`.

## Code layout and import rules

Read [ARCHITECTURE.md](ARCHITECTURE.md) first. In short:

- All code is in the `novakit` package. `nova.py` is a short entry script and stays that way.
- Import the module and use names through it (`from novakit.hands import computer`, then `computer.click(...)`),
  so tests can patch the module.
- Import `novakit` modules at the top of the file, never inside a function (a few listed cycles are the
  exception). Heavy optional third-party libraries may be imported lazily, with a comment saying why.
- Folders come from `novakit.core.paths`; the log line from `novakit.core.log`.
- `Nova` and `Brain` are assembled from mixins in several files. Make small, local edits there; never reformat a
  shared file wholesale.
- The voice loop, the background scheduler and the window server run in different threads or processes. Keep
  shared state thread-safe.

## House style

- **No em dash characters**, anywhere: code, comments, prompts, UI text, docs, commit messages. Use a comma, a
  colon, a period or a plain hyphen.
- **Plain, friendly English** in everything a user sees or hears. Short sentences. No internal codes or jargon.
- **Say "the model" or "the agent"**, never a product or vendor name, in code, prompts and docs. The model is
  swappable. Vendor names belong only where a provider is configured or listed.
- **Everything configurable.** A new policy is a setting with a safe default in `novakit/settings` (defaults plus
  validation) and, where sensible, can be changed by voice.
- **Safety first.** Every computer action goes through the safety gate (`novakit/safety`). Never send, post,
  delete, pay, buy or sign in on the user's behalf in a way that skips it. Drafts are fine.
- **Never print, log or copy API keys or tokens.** Not in errors, not in tests.
- **Ported behaviour keeps its numbers.** Code ported from Freefall keeps Freefall's timeouts, limits and
  thresholds unless there is a measured reason to change them; say so in the pull request.
- Commit messages: a short plain sentence saying what changed and why.
- **No personal data.** Use invented names in tests and examples (Sam, Alex, Priya, Jordan, Maya; Northwind,
  Contoso, Fabrikam; sam@example.com). `tests/test_public_tree.py` checks the whole tree for personal names, home
  paths and real secrets.

## General, never per app

Nova has no code, prompt text or word list that helps only one site, app or game. Fix the general mechanism instead.
Know-how for one app or site belongs in a user's own skill or a skill pack, see [docs/skills.md](docs/skills.md).

## The website

https://abdulmunimjemal.github.io/nova/ is made from this repository by `.github/workflows/docs.yml`.

- The documentation is `docs/*.md`. Every page starts with a `title` and a `description`; a new page also goes into `nav` in
  `mkdocs.yml` and into `docs/overview.md`.
- The front page is `website/theme/home.html`, with `docs/stylesheets/home.css` and `docs/javascripts/home.js`. What it says has to
  be in the documentation too, numbers above all.
- `docs/stylesheets/nova.css` gives the documentation its look. `website/hooks.py` makes tables readable on a phone.
- The pictures in `docs/pictures/app` are the real app with its sample data (`python -m novakit.ui.server --fake`), in light and
  dark. Nobody's own data belongs in a picture.
- The pages set no cookies and load nothing from other hosts, fonts included.

See your change at http://127.0.0.1:8000/nova/ with the first line. The other two are what the pull request checks:

```bash
uvx --from mkdocs==1.6.1 --with mkdocs-material==9.7.0 mkdocs serve
uvx --from mkdocs==1.6.1 --with mkdocs-material==9.7.0 mkdocs build --strict -d site
python3 website/check.py site
```

## Branches

`main` always works: people install Nova from it. Nobody pushes to it, maintainers included. Every change comes in through a pull
request, and there is no second long-lived branch.

1. Fork the repository (maintainers make the branch here), and start a new branch from the newest `main`.
2. Name it after what it does: `fix/...` for something broken, `feature/...` for something new, `docs/...` for documentation,
   `website/...` for the website. For example `fix/timer-after-sleep`.
3. Keep it to one topic and a few days. When `main` has moved on, bring it in before you ask for a review.
4. Open the pull request to `main`. It becomes one commit there, with the title of the pull request, and its branch is deleted.

## Pull requests

- For a bug, go ahead. For a new feature or a bigger change, open an issue first, so that nobody works for nothing.
- One topic per pull request. Small is easier to review, and is merged sooner.
- The title says in plain words what changes for the user.
- A fix comes with a test that fails without it. New behaviour comes with tests, and with the docs if the user can see it.
- Describe what you tested by hand, especially for anything that hears, speaks or acts on the screen.
- **Checks** and **Tests on macOS** run on every pull request, and both have to pass. A maintainer reads it and merges it.
- Leave `VERSION` and [CHANGELOG.md](CHANGELOG.md) alone: they change only in a release.

## Releases

A release is a pull request by a maintainer, from a branch called `release/...`. It changes `VERSION` and adds that version to [CHANGELOG.md](CHANGELOG.md),
in words for the people who use Nova. When a maintainer merges it, GitHub runs the tests again on the merged code,
builds the installer, checks it and publishes it with those notes. Nobody uploads a file by hand. Versions below 1.0 are
marked as a beta.

## Reporting problems

- Bugs and ideas: open an issue. Include `nova doctor` output (it never shows key values) and the relevant part of
  `~/Library/Logs/voice-assistant/nova.log`. Remove anything personal first.
- Security problems: do not open a public issue. See [SECURITY.md](SECURITY.md).

By contributing you agree that your contribution is licensed under Nova's [licence](LICENSE), PolyForm Noncommercial 1.0.0, and
that you have the right to give it. You also agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
