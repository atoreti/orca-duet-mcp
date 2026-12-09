# Security policy

orca-duet MCP opens a path from the internet to a program on your own computer, so reports about weak
points are welcome.

## Supported versions

Only the newest release gets fixes. `python server.py --version` prints the version you have;
[CHANGELOG.md](CHANGELOG.md) lists what changed in each version.

## Reporting a vulnerability

**Please do not describe a suspected vulnerability in a public issue, pull request or discussion.**

Report it privately on GitHub: open the **Security** tab of this repository
(<https://github.com/atoreti/orca-duet-mcp/security>) and press **Report a vulnerability**. The form asks you
to log in to GitHub. What you write there is not public: it goes to the maintainer.

A useful report says:

- the version (`python server.py --version`), your operating system and Python version;
- the version of the MCP package in the virtual environment the server runs from (the `Version:` line of
  `python -m pip show mcp`, typed with the Python of that environment). The server up to 0.1.1 was written
  for `mcp` 1.x and the code after it for `mcp` 2.x, and the two packages behave differently;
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
