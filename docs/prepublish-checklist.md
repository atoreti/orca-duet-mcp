# Pre-publish checklist

Run this before every push to a public place. Result of the last run is at the bottom.

## 1. No personal information

Keep a private list of words outside this repository (your user name, computer name, tailnet name,
e-mail address, account names, real bot names, real message ids and terminal handles, names of private projects),
then search every file git would publish:

```sh
git ls-files --cached --others --exclude-standard | xargs grep -niF -f /path/outside/the/repo/private-words.txt
```

Expected: no output. Also search for absolute user paths (`C:\Users\`, `/Users/`, `/home/`).

Search **every earlier version too**, with the same word list. A name can survive in an old commit even when
the current files are clean:

```sh
git log -p --all | grep -niF -f /path/outside/the/repo/private-words.txt
git log --all --format='%an <%ae> | %cn <%ce>' | sort -u     # who is named in the history
```

Also look for internal notes readers cannot follow (task ids, decision numbers, private document names).

## 2. No keys

- The real key lives in `state_dir` (default `~/.config/orca-duet-mcp/key`), outside the repository.
- Check that the real key string does not appear in any file:
  read it into a variable and search for it without printing it.
- `.gitignore` covers `key`, `*.key`, `config.toml`, `.env`.

## 3. No logs or private state

- `calls.log`, `sent.jsonl` and `*.log` are in `.gitignore` and live in `state_dir` by default.
- `git status --ignored` should list only `.venv/` and `__pycache__/` as ignored, nothing else.

## 4. Tests and a clean install

```sh
python -m unittest -v         # unit tests and end-to-end tests (fake orca)
python check_live.py          # optional, needs Orca running; exit code 0 = all checks passed
```

After pushing, look at the result of `.github/workflows/tests.yml` (three operating systems, every supported
Python version, `pip-audit`).

Install the committed state the way a stranger would: clone into an empty folder with no Git or GitHub login
(for example `GIT_CONFIG_GLOBAL` pointing to an empty file, `GIT_CONFIG_NOSYSTEM=1`, `GIT_TERMINAL_PROMPT=0`,
no `GH_TOKEN` / `GITHUB_TOKEN`), make a new virtual environment, install `requirements.txt` with `constraints.txt`, run the tests.
After publishing, repeat this against the GitHub URL and check that the page opens without logging in.

## 5. README claims

Every "tested" statement in the README must match something that was actually run.
Steps nobody has run are listed under "Not checked yet".

## 6. Changelog and security contact

- `CHANGELOG.md` has an entry for the version being published, with its date, and every change in behaviour
  is listed under "Changed".
- `SECURITY.md` names a private way to report a vulnerability that really works (open it while logged out).
  The line "not set up yet" must be gone.
- When `requirements.txt` or `constraints.txt` changed: the changelog says what a user has to do (install the
  pinned packages again), and "What has been tested" in the README says what was run with the new packages
  and what was not. What was seen with the packages before is not carried over.

## 7. License

`LICENSE` is MIT. Copyright holder: atoreti.

## Last run (2026-12-09, version 0.1.1)

**This table is the run for 0.1.1. The checklist has not been run again for the code after 0.1.1**, which
moved the server to the MCP package 2 (`server.py`, the tests, `requirements.txt`, `constraints.txt` and the
documents changed). Run every step again before that code is published, and write the new table under a new
heading. What was run for that code so far is in the last row; everything else in the table is about 0.1.1.

The rows were run on the commit that first wrote this table for 0.1.1; "this commit" in them means that one.
Later commits added to the documents and to their tests the second run on the real path, then the result of the
workflow (`server.py` is the same). What was run again for them is in the last rows.

| Check | Result |
|---|---|
| Private word list (32 words: user name, computer name, tailnet, e-mail, real bot names and bot ids, private project names, absolute user paths), counted with `grep` and again with a second program over every file git would publish (17 files) | 0 personal hits. What matched is generic: the example path in this checklist, `/home/you/` in the sample start screen, and `%LOCALAPPDATA%` / `"AppData"` in the place where orca is looked for |
| Same word list over the whole history (`git log -p --all`: 18 commits, messages included) | 0 personal hits (the same generic lines) |
| Names in the history | only `Claude <noreply@anthropic.com>` |
| Internal notes (task ids, decision numbers, private document names), ids that look real, e-mail addresses, `ts.net` names | 0 hits. Every id, address and machine name is made up (`11111111-2222-...`, `msg_aaaaaa111`, `my-pc.example-tailnet`) |
| Real key string in any file | left to the person who publishes: this run was not allowed to read the key file. A search for key-shaped strings (43 or more URL-safe characters) in the files and the history found only test names |
| `.gitignore` covers key / logs / sent list / local config / `.env` / `.venv` (`git check-ignore`) | yes; `git status --ignored` lists only `.venv/` and `__pycache__/` |
| Unit and end-to-end tests (Windows 11, Python 3.12) | 289 passed |
| Each new check of this commit broken on purpose (the security policy, the date in the changelog, the PowerShell note, the wording of the trial on the real path) | 67 variants: every one made the tests fail |
| Safeguards broken on purpose | not run again: `server.py` is the same as when the variants listed under "What has been tested" in the README were run |
| Live read-only check against a real Orca (`check_live.py`) | 16 checks passed with Orca 1.4.299 (temporary key and config, port 8795, six bots, nothing sent): 401 for no key / wrong key / key in URL, 200 for the right key, the lists were read (five open items, at least one of them needing an answer), one waiting item was opened |
| Live trials over the real path with this version (claude.ai → Tailscale Funnel → Windows → Orca) | first run: the phone app, one `list_needs_you` call, reading only. Second run: this version in place of an earlier trial build, `list_needs_you`, `show_item`, `ask_orchestrator` and `wait_reply` once each; see "What has been tested" in the README, also for what was not tried or not noted |
| Clean clone with no Git/GitHub login, fresh virtual environment from `requirements.txt` + `constraints.txt` (Python 3.12), in Git Bash and in PowerShell | installs and tests pass (289 in each; cloned from the local repository, before publishing) |
| Clone from GitHub without login, install as in the README, run the tests | not done yet |
| The workflow on GitHub (`.github/workflows/tests.yml`), one run on a draft pull request, 2026-12-09, on the commit before the one that added this row | 13 jobs, all passed: Ubuntu, Windows and macOS with Python 3.11 to 3.14 (228 unit and 61 end-to-end tests each, none skipped), and `pip-audit` over `constraints.txt` |
| README claims | the statements changed in this commit were held against the record of the trial (one line of `calls.log`) and against what was run here; the older statements were not checked again |
| `CHANGELOG.md` | entry `0.1.1 (2026-12-09)` |
| Private way to report in `SECURITY.md` | "Report a vulnerability" on the Security tab. Opened without logging in on 2026-12-09: the Security page of the repository opens and shows that button; the form behind it asks for a GitHub login. No report was sent as a trial |
| Copyright holder in `LICENSE` | atoreti (MIT) |
| Run again for the later commit (the second run on the real path), 2026-12-09 | unit and end-to-end tests: 289 passed (Windows 11, Python 3.12, from the working copy); a shorter private word list (21 words): 0 hits in the added lines, only made-up examples in the files and the history; the rewritten check of the two runs broken on purpose, 30 variants: every one made it fail. Not run again: clean clone, `check_live.py`, the rows above |
| Run again for the commit that wrote the result of the workflow, 2026-12-09 | unit and end-to-end tests: 289 passed (Windows 11, Python 3.12, from the working copy); the same 21 words: 0 hits in the added lines; the new checks of the workflow result broken on purpose, 21 variants: every one made them fail. The workflow has not been looked at for this commit |
| For the code after 0.1.1 (the move to the MCP package 2), 2026-12-09. Only what this row names was run | unit and end-to-end tests: 342 passed, none skipped (Windows 11, Python 3.12; in a virtual environment made from `requirements.txt` and `constraints.txt` alone, and in one that held the packages of 0.1.1 with the pinned packages installed again); `pip-audit` over `constraints.txt`: no known vulnerabilities; a short private word list (10 patterns): 0 hits in the lines added since 0.1.1; the changes broken on purpose, 63 variants: every one made the tests fail. Not run: every other row of this table (the full word list over all files and the history, the search for key-shaped strings, the clean clone, `check_live.py`, the real path from claude.ai, the workflow on GitHub) |
