# Security policy

Nova reads your screen, types and clicks for you, and holds API keys. Security problems matter, so please report
them privately.

## How to report

Use GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a
vulnerability**. Do not open a public issue, pull request or discussion for a security problem.

Please include:

- what the problem is and what an attacker could do with it;
- the steps to reproduce it, with the Nova version (`VERSION`) and your macOS version;
- any proof of concept, with keys, personal data and real account details removed.

A maintainer will reply in the advisory, work with you on a fix, and credit you in the release notes if you want.

## What is in scope

- Ways around the safety gate (`novakit/safety`): actions that should ask or be blocked but run, such as typing
  into a password field, sending, deleting or paying without the user's request.
- Prompt injection: text on a web page, in a mail, a document, a skill, a skill pack or another agent's memory that
  makes Nova act, change its settings, or send data somewhere the user did not ask for.
- Leaks of API keys, tokens or personal data into logs, history, error messages, the model's context or the
  network.
- The local window server, the control sockets and the MCP server (all meant to be reachable only from the same Mac
  and user).
- Updates (`novakit/setup/update.py`): taking an update from anywhere but the repository it was cloned from, or an unsigned,
  downgraded or tampered one from a signed feed.
- The model and file downloads: a file used without its pinned checksum.

## What to know before you install it

- Nova holds strong macOS permissions: it can read the screen, and click and type. A program that already runs as your user can
  ask Nova to act, or change Nova's files, and so use those permissions. Nova cannot protect itself from that.
- Text on a page, in a mail or in a document can try to give Nova orders. Nova is told to treat it as text, risky steps ask first,
  and settings about safety, accounts and where data goes cannot be changed by a turn that did not begin with you. That lowers the
  risk. It does not remove it.
- By default Nova only takes it into account that a voice is not yours. Set `speech.voice_id` to `gate` to shut other voices out.

## Out of scope

- Problems that need an attacker who already controls your macOS user account.
- What a model provider, a coding agent or another third-party service does with data the user chose to send it.
- Bugs in third-party projects: report those to the project, and tell us if Nova should work around them.

## Supported versions

Only the latest release and the main branch get security fixes.
