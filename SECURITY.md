# Security policy

orca-duet MCP opens a path from the internet to a program on your own computer, so reports about weak
points are welcome.

## Supported versions

Only the newest release gets fixes. `python server.py --version` prints the version you have;
[CHANGELOG.md](CHANGELOG.md) lists what changed in each version.

## Reporting a vulnerability

**Please do not describe a suspected vulnerability in a public issue, pull request or discussion.**

Private way to report: **not set up yet.**
<!-- MAINTAINER: decide the private channel before publishing this file, then replace the line above.
     For example, turn on "Private vulnerability reporting" in this repository's settings and write:
     "Use the 'Report a vulnerability' button on the Security tab of this repository." -->

Until a private way is listed here, open a public issue that says only "I would like to report a security
problem privately" (no details), and wait for the maintainer to answer with a way to send the details.

A useful report says:

- the version (`python server.py --version`), your operating system and Python version;
- what an attacker can do, and what they need for it (the key? only the Funnel URL? a bot that writes item text?);
- the steps to see it, with made-up data.

Please leave out real keys, real Funnel URLs, real bot names and real item text.
This is a small project without a team behind it: there is no promised response time.

## What counts

- Getting past the key (`Authorization: Bearer`) or the lockout.
- Making the server run any orca command other than the four allowed shapes, or run anything else.
- Making the server send to a bot other than the configured orchestrator, or send more than the hourly limit.
- Tool results that carry more than the README promises (items that are not open, unrelated inbox messages,
  local paths, the account name, the key).
- The key or message text ending up in the logs.

Problems in Orca, Tailscale or claude.ai themselves belong to those projects; please report them there.

## If your own key may have leaked

That is not a vulnerability report: replace the key as described in the README
("If the key may have leaked, replace it at once").
