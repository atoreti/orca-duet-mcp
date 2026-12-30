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

- Getting past the key (`Authorization: Bearer`), or past the lockout without the right key.
- Making the server run an orca command that is neither one of its fixed shapes nor let through by the
  command gate (`gate.py`, `policy.toml`), or run anything else. A command the table lets through although it
  should not counts too.
- Making `ask_orchestrator` send to a bot other than the configured orchestrator and the bots of
  `send_bots`, making `answer_item` send to a bot other than the one the item belongs to (a bot of `bots`,
  or the orchestrator), or making the server send or write more than the hourly limits. The table below
  says for each tool which bots it reaches.
- Making the server send a message that starts with the mark of a carried answer
  (`[Carried answer via answer_item]` or `[Carried answer via answer_ticket]`) through any tool other than
  `answer_item` and `answer_ticket`, or without the first line the code writes.
- Making a tool that is turned off answer a call, or making `list_needs_you` read a chat while
  `enable_cards` is off. From 0.3.0 on, the tools that came with it and the question cards are off by default.
- Making `answer_item` carry words to a question other than the one named by `question_key`, or carry a
  second answer to a question that already got one.
- Making the keeper or the Windows task script start, register or remove anything other than what the
  README says (the server of the configured port; the task `\orca-duet-mcp\keep-running-<port>`).
- Tool results that carry more than the README and the table below say (items that are not open, unrelated
  inbox messages, the key; the home folder or the account name in a sentence the server wrote itself).
  A path or a link inside a text that a bot or a person wrote is passed on as it was written: that is in
  the table, and not a finding.
- The key or message text ending up in the logs. That includes `errors.log`: the arguments of a call
  (a subject, a body, carried words, a command line) must not be written there on any failure, a time-out
  included. An error code is written there only when it is one of the codes this server knows; of any
  other code, and of what orca or a command printed, for a call that reads as for one that sends, only
  lengths are kept (a title or a letter that orca repeats in an error is a text like the caller's own).
- Making the command gate run a write after the Orca that runs was seen to be another version than the one
  the server started with, or while its version cannot be read.

Problems in Orca, Tailscale or claude.ai themselves belong to those projects; please report them there.

- Getting more out of `progress`, `catch_up`, `health` or `my_answers` than the table below says they
  return: from `progress`, `health` or `my_answers` a description, the text of a question or of an event,
  or a reply's body; from any of them a key, or an item of a bot that is not in `bots` now. (What they
  return from the record about a bot that was taken out of the settings is in the table.)
- Making `snooze` change anything outside `snoozed.json`, or making an item that was put aside vanish from
  the result of `list_needs_you` without being counted in `snoozedCount`.
- Making `ask_orchestrator` send a preset without the AI line, send a held request without
  `confirm_new`, or let `confirm_new` pass a request other than the one that was held.
- Making `read_replies`, `wait_reply` or `catch_up` mark a reply as returned that was not in a result.

### Which bots a tool reaches, what it returns and what it keeps

The same table is in the README, in both languages. "Now" is what the settings allow at this
moment. "From the record" is what a tool returns from files this server wrote earlier, also about a bot
you have taken out of the settings since.

| Tool | Bots it reaches now | What it returns from the record | Text it returns that a bot or a person wrote | What it keeps |
|---|---|---|---|---|
| `list_needs_you`, `show_item` | The bots of `bots` and the orchestrator; only items that need you or wait. **With `enable_cards`: the chats of every agent on this Orca that stopped at a question card or wait for a person, also outside the bots of the settings.** With `ticket_list_command`: your ticket tool | Nothing | Titles, questions, choices, descriptions, what "done" means, events (`show_item`). With `enable_cards`: the title of each such chat, the name of its workspace, and the text of the card. With `ticket_list_command`: the id, the title and the question of each ticket, as your tool prints them | `seen.json`: the ids of the last list (item numbers, and with those settings the ids of chats and tickets) |
| `ask_orchestrator` | Sends to the orchestrator and the bots of `send_bots`. A bot that is only in `bots` gets no request | Nothing, except with `check_pending_before_ask`: **a request that is held returns the id, the time and the subject of one request this server sent to that bot in the last 24 hours (one without a reply before one with a reply), whether it has a reply, and how many there are.** Only for a bot a request can still go to: after a bot was taken out of `send_bots`, the call is refused before the record is looked at, and nothing of the record comes back | Only in a held result: the subject of that earlier request, as it was sent then (a path or a link in it is passed on as it stands) | `sent.jsonl`: id, inbox, time, tool, name of the bot. **The subject only with `check_pending_before_ask`.** Never the body |
| `answer_item` | Sends to the bot an item belongs to: a bot of `bots`, or the orchestrator. A bot that is only in `send_bots` gets no carried answer | Nothing | Nothing | `answered.jsonl`: question key, name of the bot, item number, what became of the send. `sent.jsonl`: as above, with item number and question key. Never the words |
| `read_replies`, `wait_reply` | Reads the inboxes this server sent from | Replies to the last 50 letters of `sent.jsonl` (with `check_pending_before_ask` also to every request of the last 24 hours that is older than those 50), **also to a bot that is no longer in the settings** | The subject and the body of a reply, and the name of its sender | `heard.json`: the ids of the replies that were returned |
| `progress` | With a bot and a number: the bots of `bots` and the orchestrator, **items in every state** | With a question id: when it was sent, with which tool, the **name of the bot it went to (also one no longer in the settings)**, how many replies (a question id is looked up in the same range as `read_replies`). The item and the work of that bot only while it is in `bots` | Titles of items, and the titles of the work of the bot the question went to or the bot you named: all the work of that bot, not only what you asked for (a link inside a title is passed on as it stands). Never a description, a question text or an event text | Nothing |
| `catch_up` | The bots of `bots` and the orchestrator | The replies not yet returned, as for `read_replies` (sender, subject, time; no body). The place you stopped at: bot and number, **also when that bot is no longer in the settings** ("could not be read") | For new and changed items what `list_needs_you` returns: **titles, questions, choices, what "done" means**. For items that left: the title | `caught.json`: bot, number, event number, status of what waited, and the place you stopped at. No text |
| `my_answers` | None (it reads the record, and the inbox for the count of replies) | Every question that was taken for a carried answer, 50 in one result (the older ones with `skip`): time, **name of the bot (also one no longer in the settings)**, item number, question key, what became of the send | Nothing | Nothing |
| `health` | None | The time of the newest line of `errors.log` | Nothing | Nothing |
| `snooze` | The bots of `bots` and the orchestrator; only items that wait | Nothing | Nothing | `snoozed.json`: bot, number, event number, times |
| `orca_help`, `orca_read`, `orca_write`, `orca_write_confirm` | **Not limited to the bots of the settings**: what the command gate lets through, on the whole Orca | Nothing | What the command prints (`orca_read` also the records of chats) | `writes.log`, `placed.jsonl`: command, names of flags, outcome, ids. No values |
| `answer_ticket` | No bot: your ticket tool | Nothing | Nothing | `writes.log`: the outcome. `placed.jsonl`: the id of the ticket. Never the words |

Text that a bot or a person wrote is passed on as it was written, cut to a length: **a path or a link
inside a title, a question or a reply reaches claude.ai as it stands.** The home folder and the account
name are replaced only in what the server writes itself (error sentences) and in what the commands of the
gate print. Taking a bot out of `bots` stops new reads of it, and taking it out of `send_bots` stops new
requests to it (`ask_orchestrator` is then refused for it, whatever the record holds). What the record
holds about it is still returned by the tools that read the record (`read_replies`, `wait_reply`,
`progress` with a question id, `catch_up`, `my_answers`), as the table says, until you delete the files (the README says how, under "Removing it").

`bots`, `send_bots` and the orchestrator are three separate permissions. `bots` is what is read (lists,
items, `progress`, `catch_up`, `snooze`) and where `answer_item` may carry an answer. `send_bots` is where
`ask_orchestrator` may send a request; nothing of such a bot is read unless it is in `bots` as well. The
orchestrator is in both. Taking a bot out of one list leaves it in the other: a bot that is still in
`send_bots` still gets requests, and a bot that is still in `bots` is still read and can still get a
carried answer.


## Known limits (not vulnerabilities of this server)

- **By voice, a misheard word can become a carried answer.** The server does not hear you and cannot check
  that Claude said the answer back before it called `answer_item`; that is asked in the instructions only.
  `careful` in `spoken` is a list of words and misses approvals worded differently. **Do not count on the
  permission prompt of claude.ai by voice:** in the two voice conversations that were tried (the claude.ai
  desktop app on Windows; `answer_item` was seen set to "ask every time" before the first), `answer_item` was
  called three times in each and no prompt was shown. Whether the app took the spoken "yes" for the approval is not known; the phone apps,
  a browser and a Mac were not tried. What is left by voice: Claude asking before it sends, where the
  instructions say so (asked of Claude, checked by no machine: an answer that starts nothing and was heard
  clearly is carried without a question, and of an approval the first answer is carried as Claude heard it
  and the second after a confirmation that names the operation), the mark and the key of the question (written by the server),
  one carried answer per question (the server refuses a second), and the receiving bot asking once more
  with a new question before it acts (the bot compares the keys). An approval by voice to send something
  out, to delete or to publish stands on that last rule; a bot without it acts on one answer.
- **The door lock does not limit guessing.** While the door is locked, a request with the right key still
  passes, so that someone who sends wrong keys cannot keep the owner out. A right guess would pass too. What
  protects is the length of the key: `--new-key` makes 64 random characters, and the server does not start
  with a key shorter than 32. It looks at the length only: a long key that is easy to guess is not noticed.
- **`progress` widens what can be read** (items in every state, titles of workers). It is off by default
  for that reason, and turning it on is your decision.

- The mark of a carried answer is the claim of the AI that carried the words; no machine verifies that the
  owner said them. With "Always allow" chosen in claude.ai, a tool is called without the owner seeing it.
- The mark means something only to a bot that has a rule about it. This server cannot give a bot that rule.
- With `enable_orca_read` or `enable_cards` turned on (both are off by default), a caller with the key can
  read what the reading commands of orca return, also the chat records of every agent on that Orca. What
  those records hold was written by others and can try to instruct the AI that reads it.
- The command gate knows the commands of one Orca version. With another version it runs no writes; the
  reads of its table still run. The version is read when the server starts and again right before every
  write; an Orca that is updated between that look and the command itself is not seen.
- A send whose binding to the Run changed while it ran and was back right after it is not noticed
  (the reply then arrives somewhere else, and the tools say "no reply yet").
- `check_pending_before_ask` only knows whether a reply came. It does not look at the state of the work.
  That is why it holds a request also when the earlier ones have a reply, and says that a reply is not the
  end of the work.

The README says the same under "Who wrote a message: the marks".

## If your own key may have leaked

That is not a vulnerability report: replace the key as described in the README
("If the key may have leaked, replace it at once").
