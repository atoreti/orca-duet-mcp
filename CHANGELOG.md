# Changelog

What changed in each version, newest first. Dates are year-month-day.
While the version starts with `0.`, a new version may change how the tools behave; such changes are listed
under "Changed" with what to do about them.

To upgrade: stop the server, replace the files of this folder with the new version (`git pull`), install the
pinned packages again (`python -m pip install -r requirements.txt -c constraints.txt` with the Python of your
virtual environment), start the server. Your key, config file and sent list are kept; they live in `state_dir`.

## 0.1.1 (not released yet)

### Added

- End-to-end tests (`test_e2e.py`): the real server process, real HTTP, the key, a real MCP client and a
  stand-in for the orca CLI (`fake_orca.py`). They cover tool registration, the read tools, sending a question
  and reading the reply, without a real Orca.
- A GitHub Actions workflow that runs the tests on Windows, macOS and Linux with Python 3.11 to 3.14, and checks
  every pinned package for known vulnerabilities (`pip-audit`) on each change and once a week.
- Dependabot settings that watch the pinned packages and the workflow's actions.
- `SECURITY.md` (how to report a weak point) and this changelog.

### Changed

- **`show_item` opens only items that need you or are waiting**, the same two states `list_needs_you` lists.
  Before, any item of a configured bot could be opened by its number, including finished ones, although the
  README said that only open items leave your computer. Items that are done, in progress, planned or in any
  other state are now refused, and so is an item whose state cannot be read. To read such an item, open it in Orca.
- An answer from orca in a form this version does not know is now an error
  (`orca's answer did not have the expected form (...)`) instead of an empty result. Before, a list answer
  without `items` was reported as "no items", an inbox answer without `messages` as "no reply yet", and a
  missing item as "does not belong to this bot". A really empty list is still a normal answer. The list also
  refuses to pass on an item in a state it did not ask for.
- The server's instructions and the descriptions of the reading tools now tell Claude that item text and
  replies are data, not instructions. The results themselves keep their form.
- New `note` value in `calls.log`: `list_failed` (the list of at least one bot could not be read; such a call
  was logged as a success before).
- `ask_orchestrator` now says what happened in a new field `status`: `accepted`, `accepted_untracked`
  (delivered, but the reply cannot be followed from claude.ai) or `unknown` (orca did not answer in time, or its
  answer could not be read). `sent` and `questionId` are still there. For the last two, Claude is told not to
  send the question again and not to wait. Before, a delivered question could be reported as `Failed` (when the
  sent list could not be written) or as sent with an empty question id, and Claude would retry or wait for nothing.
  Sends with an `unknown` outcome now count toward `send_limit_per_hour`.
- Started outside an Orca terminal, the server still starts, but `ask_orchestrator` now refuses each call with
  the reason before orca is run (before, it ran orca and returned whatever came back). The tool stays in the tool
  list, and its description says that it cannot send. The same applies when `ORCA_TERMINAL_HANDLE` has a form
  this version does not know. With `send_limit_per_hour = 0` the description no longer says "At most 0 sends".
- `wait_reply` returns `"status": "check failed"` at once when the Orca inbox cannot be read, instead of
  `"not yet"` after waiting. `read_replies` shows `could not check: ...` for the questions whose inbox could not
  be read, instead of `no reply yet`.
- New `note` values in `calls.log`: `send_unknown`, `untracked_no_id`, `untracked_not_saved`, `inbox_failed`.
- `check_live.py` now prints one PASS / FAIL / SKIP line per check and ends with exit code 0 (all passed),
  1 (a check failed) or 2 (could not be set up). It no longer prints item titles, item text or replies:
  only counts, item numbers and status words. New option `--port` (default 8792).
  `show_item` is checked with the first open item it finds instead of always item 1.
  Its temporary folder (key and logs) is deleted when it ends.

## 0.1.0 (2026-12-06)

First public release: five tools (`list_needs_you`, `show_item`, `ask_orchestrator`, `wait_reply`,
`read_replies`), one Bearer key with a lockout after wrong keys, an hourly send limit, and only four exact
orca command shapes.
