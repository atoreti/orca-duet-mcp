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
  for `mcp` 1.x and from 0.2.0 on for `mcp` 2.x, and the two packages behave differently;
- what an attacker can do, and what they need for it (the key? only the Funnel URL? a bot that writes item text?);
- the steps to see it, with made-up data.

Please leave out real keys, real Funnel URLs, real bot names and real item text.
This is a small project without a team behind it: there is no promised response time.

## What counts

- Getting past the key (`Authorization: Bearer`) or the lockout.
- Making the server run an orca command that is neither one of its fixed shapes nor let through by the
  command gate (`gate.py`, `policy.toml`), or run anything else. A command the table lets through although it
  should not counts too.
- Making the server send to a bot other than the configured orchestrator and the bots of `send_bots`, or send
  or write more than the hourly limits.
- Making the server send a message that starts with the mark of a carried answer
  (`[Carried answer via answer_item]` or `[Carried answer via answer_ticket]`) through any tool other than
  `answer_item` and `answer_ticket`, or without the first line the code writes.
- Making a tool that is turned off answer a call, or making `list_needs_you` read a chat while
  `enable_cards` is off. From 0.3.0 on, the tools that came with it and the question cards are off by default.
- Making `answer_item` carry words to a question other than the one named by `question_key`, or carry a
  second answer to a question that already got one.
- Making the keeper or the Windows task script start, register or remove anything other than what the
  README says (the server of the configured port; the task `\orca-duet-mcp\keep-running-<port>`).
- Tool results that carry more than the README promises (items that are not open, unrelated inbox messages,
  local paths, the account name, the key).
- The key or message text ending up in the logs.

Problems in Orca, Tailscale or claude.ai themselves belong to those projects; please report them there.

- Getting more out of `progress`, `catch_up`, `health` or `my_answers` than the README says they return:
  a description, the text of a question or of an event, a reply's body, a path, a key, or anything of a
  bot that is not in `bots`.
- Making `snooze` change anything outside `snoozed.json`, or making an item that was put aside vanish from
  the result of `list_needs_you` without being counted in `snoozedCount`.
- Making `ask_orchestrator` send a preset without the AI line, or send a held request without
  `confirm_new`.

## Known limits (not vulnerabilities of this server)

- **By voice, a misheard word can become a carried answer.** The server does not hear you and cannot check
  that Claude said the answer back before it called `answer_item`; that is asked in the instructions only.
  `careful` in `spoken` is a list of words and misses approvals worded differently. What limits the damage
  is what limits it for typed answers: "ask every time" in claude.ai, one carried answer per question, and
  the receiving bot asking once more before it acts.
- **`progress` widens what can be read** (items in every state, titles of workers). It is off by default
  for that reason, and turning it on is your decision.

- The mark of a carried answer is the claim of the AI that carried the words; no machine verifies that the
  owner said them. With "Always allow" chosen in claude.ai, a tool is called without the owner seeing it.
- The mark means something only to a bot that has a rule about it. This server cannot give a bot that rule.
- With `enable_orca_read` or `enable_cards` turned on (both are off by default), a caller with the key can
  read what the reading commands of orca return, also the chat records of every agent on that Orca. What
  those records hold was written by others and can try to instruct the AI that reads it.
- The command gate knows the commands of one Orca version. With another version it runs no writes; the
  reads of its table still run.

The README says the same under "Who wrote a message: the marks".

## If your own key may have leaked

That is not a vulnerability report: replace the key as described in the README
("If the key may have leaked, replace it at once").
