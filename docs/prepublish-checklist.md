# Pre-publish checklist

Run this before every push to a public place. The result of the last run is at the bottom; above it, the runs
for the versions before are kept as they were written.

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

## Run for version 0.1.1 (2026-12-09)

**This table is the run for 0.1.1, kept as it was written then. None of its results is counted for 0.2.0**,
which moved the server to the MCP package 2; the run for 0.2.0 is the table under "Run for version 0.2.0" below. The
last row was written before 0.2.0 had its number: "the code after 0.1.1" in it is the code that became
0.2.0.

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

## Run for version 0.2.0 (2026-12-11)

**This table is the run for 0.2.0**, the version that moved the server to the MCP package 2. It is kept as
it was written then, and none of its results is counted for 0.3.0. A step that was
not run for this version says "not run". No result of the run for 0.1.1 above is counted here. Most rows
were run on 2026-12-10; the last four rows were run on 2026-12-11, for four commits after the rest, and
the result of the workflow on GitHub was looked at on 2026-12-11.

| Check | Result |
|---|---|
| Private words, counted with `grep` over every file git would publish (17 files): 10 patterns (user name, e-mail address, real bot names, absolute user paths) | 0 personal hits. What matched is generic: the example lines in this checklist and `/home/you/` in the sample start screen. Not run: the longer private list (32 words) of the run for 0.1.1, which was not at hand, and the count with a second program |
| Same 10 patterns over the whole history (`git log -p --all`: 28 commits before this one, messages included) | 0 personal hits (the same generic lines) |
| Names in the history | only `Claude <noreply@anthropic.com>` |
| Internal notes (task ids, decision numbers, private document names), ids that look real, e-mail addresses, `ts.net` names, in every file git would publish | 0 hits. Every id, address and machine name is made up (`msg_aaaaaa111`, `my-pc.example-tailnet`, `host.test`). Not run: the same search over the history |
| Real key string in any file | not run: this run was not allowed to read the key file; left to the person who publishes. A search for key-shaped strings (43 or more URL-safe characters) in the files and the history found test names, ruled lines and two made-up ids |
| `.gitignore` covers key / logs / sent list / local config / `.env` / `.venv` (`git check-ignore`) | yes; `git status --ignored` lists only `.venv/` and `__pycache__/` |
| Unit and end-to-end tests (Windows 11, Python 3.12, mcp 2.3.0) | 365 passed (258 unit, 107 end-to-end), none skipped, in two virtual environments: one made from `requirements.txt` and `constraints.txt` alone, and one that held the packages of 0.1.1 with the pinned packages installed again |
| The checks of this version's documents broken on purpose (the version number and its date, the one trial on the real path and what is kept out of its entry, the lists of what is open, this table) | 76 variants: every one made the tests fail |
| Safeguards broken on purpose | not run again for this version: `server.py` is the same as when the variants listed under "What has been tested" in the README were run, but for the line with the version number |
| `pip-audit` 2.10.1 over `constraints.txt` (29 pinned packages), 2026-12-10 | no known vulnerabilities |
| Live read-only check against a real Orca (`check_live.py`) | not run for this version |
| The real path with this version (claude.ai → Tailscale Funnel → Windows → Orca) | one trial on 2026-12-10, before this run and not repeated by it: `list_needs_you`, `show_item`, `ask_orchestrator` and `wait_reply` worked. It is written here and in the README as it was reported by those who did it; this run saw no record of it (`calls.log` was not read). The server of the trial ran the code as it was before the version number was set: `git diff` of `server.py` between that commit and this one shows the line with the version number and no other. Not tried: `read_replies` through claude.ai, a real macOS or Linux computer |
| Clean clone with no Git/GitHub login, fresh virtual environment from `requirements.txt` + `constraints.txt` (Python 3.12), in Git Bash | installs and tests pass (365, none skipped; cloned from the local repository at this commit, before publishing). Not run: the same in PowerShell |
| Clone from GitHub without login, install as in the README, run the tests | not run: this version was not on GitHub at the time of this run |
| The workflow on GitHub (`.github/workflows/tests.yml`) | run for the commit `dac4d61` (the commit of the row below that leaves out the block of asyncio): the 12 jobs of tests (`ubuntu-latest`, `windows-latest` and `macos-latest`, each with Python 3.11, 3.12, 3.13 and 3.14) and the job of `pip-audit` all passed. The job on `macos-latest` with Python 3.11 did not start the first time (no machine of GitHub took it); it was run again on its own and passed. The number of tests in each job, and whether any was skipped, was not noted. The tests use the fake orca, so a real Orca, Tailscale and claude.ai on macOS and Linux are still open. The run for the commit of the last row is not counted here |
| README claims | the statements written for this version (the status line, the list "Checked for version 0.2.0", the first two entries of "Not checked yet", the note for those who come from 0.1.1) were held against what was run here and against the report of the trial. The lists for 0.1.1 and 0.1.0 were left as they were and not checked again |
| `CHANGELOG.md` | entry `0.2.0 (2026-12-11)`; it says to install the pinned packages again |
| Private way to report in `SECURITY.md` | not run: the page was not opened again. The text names the same way as for 0.1.1 ("Report a vulnerability" on the Security tab) |
| Copyright holder in `LICENSE` | atoreti (MIT) |
| Run again for the commit after this table, 2026-12-11: the fake orca of the tests notes its trouble in a file for each note. (Two fakes that added their note to one file at the same moment could lose one of the notes on Windows. The workflow on GitHub, run once for the commit of this table, failed in that one test on Windows with Python 3.11 and 3.13; that run is not counted as a result here.) | unit and end-to-end tests: 366 passed (258 unit, 108 end-to-end), none skipped, in the two virtual environments named above (Python 3.12) and in three new ones made from `requirements.txt` and `constraints.txt` with Python 3.11, 3.13 and 3.14 on the same Windows computer; the two tests of the notes run again and again, 80 times each (Python 3.11 to 3.14; 15 of the 80 with 16 other processes keeping the processors busy): no failure; the way the notes are kept broken on purpose, 12 variants: every one made the tests fail; the 10 patterns of private words: 0 hits in the added lines. Not run again: the clean clone, `pip-audit`, the other rows of this table |
| Run again for the commit after that one, 2026-12-11: three end-to-end tests that looked at the screen of the server one second after the last answer now wait, at most 60 seconds, for the line the server prints for one more request (a call of `wait_reply` without its argument, which the MCP package refuses). A line can reach the screen after the answer to its request, so a fixed pause could miss a value on a slow computer, or fail for a line that was not there yet | unit and end-to-end tests: 369 passed (258 unit, 111 end-to-end), none skipped, in the five virtual environments named above; the tests that read the screen run again and again, 397 times (Python 3.11 to 3.14; 92 of them with 16 other processes keeping the processors busy): none of the 8 failures came from the new wait. They came from limits that were there before: now and then Python's asyncio on Windows prints a traceback (`ConnectionResetError`) when the check that the server is up closes its connection, and one test counts the tracebacks on the screen; with the processors busy, a server that did not start within 60 seconds and a request not answered within 15 seconds. The tests of the commit before, run the same way, failed 3 times in 124 runs, in two of these ways; with a copy of the server that prints everything 3 seconds late, these tests pass, and with a safeguard taken out of that copy they fail (the tests of the commit before failed on the late screen with nothing broken, and missed headers printed after the answer); the way the tests wait broken on purpose, 11 variants: every one made the tests fail; the 10 patterns of private words: 0 hits in the added lines. Not run again: the clean clone, `pip-audit`, the other rows of this table |
| Run again for the commit after that one, 2026-12-11: the two tests that count the lines the server prints about requests with values of a caller leave out, when they count, the block Python's asyncio on Windows prints now and then about a connection the client has closed (`ConnectionResetError`). It follows a request without a key, as the check that the server is up sends one, about 1 to 3 times in 100. Only that block, whole, is left out; whether a value of a caller is on the screen is still looked for on the whole screen | unit and end-to-end tests: 371 passed (258 unit, 113 end-to-end), none skipped, in the five virtual environments named above; the two tests run again and again, 100 times each: no failure (the tests before this commit, run the same way: 4 failures in 200 runs); requests without a key to a real server, 500 at a time, 10 times with each of Python 3.11 to 3.14: blocks came every time (75 to 169 for each version), and every one was left out with nothing of a traceback left; copies of the server changed on purpose: with the block printed by the server (in the forms of Python 3.12 and 3.13, once or for every request) these tests pass, where the tests before this commit fail, and with a block that ends with another error, one traceback more or one less from the server, or the filter of the values of a caller taken out, they fail; the way the block is left out broken on purpose, 12 variants: 11 made the tests fail, and the twelfth (counting with the blocks again) is the form the copies of the server showed to fail; the 10 patterns of private words: 0 hits in the added lines. Not run again: the clean clone, `pip-audit`, the other rows of this table |
| Run again for the commit after that one, 2026-12-11: the documents give the result of the workflow on GitHub for the commit of the row before (`dac4d61`) in place of the words that said it had not run. Only the documents and the checks of their wording changed | unit tests: 258 passed, none skipped, in the five virtual environments named above; end-to-end tests: 113 passed, none skipped, in one of them (Python 3.12); the checks of the documents broken on purpose, 50 variants (the old words back, or numbers of tests, "none skipped", a real Orca, another date or commit, or the run of this commit added to what was seen): every one made the tests fail, and so did the four documents as they were before this commit; the 10 patterns of private words: 0 hits in the added lines. Not run again: the clean clone, `pip-audit`, the other rows of this table |

## Last run (2026-12-14, version 0.3.0)

**This table is the run for 0.3.0, and it was made after 0.3.0 was published, not before.** The checklist was
not run before the push. Every row was run on 2026-12-14 against what was published (the tag `v0.3.0`, commit
`a7067fe`), unless the row says otherwise. A step that was not run says "not run". No result of the runs for
0.1.1 and 0.2.0 above is counted here.

| Check | Result |
|---|---|
| Private words, counted by a program over every file of the tag (30 files): 11 patterns (user name, computer name, the local part of an e-mail address, three names of private folders, two session ids, absolute user paths of Windows, macOS and Linux) | 0 personal hits. What matched is generic: the example lines of this checklist and `/home/you/` in the sample start screen. Not run: the longer private lists of the runs before, which were not at hand; real bot names |
| Same 11 patterns over the history of the tag (`git log -p`: 47 commits, messages included) | no hit in a file or in a message but generic lines (the same example lines, and the user folders of the machines of GitHub in one commit message). The lines that name who made a commit are the next row |
| Names in the history | `Claude <noreply@anthropic.com>` for every commit but two. The two merge commits of the pull requests (`bd99486`, `a7067fe`) were made on GitHub by the account that merged them, and they carry the name and an e-mail address of that account. They are public with the tag. Nothing was changed: what to do about it is for the owner to decide |
| Internal notes (task ids, decision numbers, private document names), ids that look real, `ts.net` names | not run |
| Real key string in any file | not run: this run was not allowed to read the key file; left to the person who publishes. A search for key-shaped strings (43 or more URL-safe characters) in the files of the tag found test names, ruled lines, two links to headings and one made-up id. Not run: the same search over the history |
| `.gitignore` covers key / logs / sent list / local config / `.env` / `.venv` (`git check-ignore`) | yes, for the eight names that were asked. `git status --ignored` in the folder of this run lists `.venv/`, `__pycache__/` and `.state/`, a folder of notes of this run that `.gitignore` names |
| Unit and end-to-end tests (Windows 11, mcp 2.3.0), run from a working copy whose files are those of the tag (`git diff` shows none) | 856 passed (720 unit, 136 end-to-end), none skipped, with Python 3.12, 3.11, 3.13 and 3.14 in four virtual environments on one computer |
| The checks of the documents of the commit that wrote this table, broken on purpose | 31 variants (the words of before publishing put back, another date or form of the heading, a Mac or more trials claimed, a step that was not run called clean, the run that failed left out, an address written out): every one made the tests fail |
| Safeguards broken on purpose | not run again for this run: `server.py` is the one the variants listed under "What has been tested" in the README were run against |
| `pip-audit` over `constraints.txt` | not run here. The job of the workflow on GitHub that runs it passed on 2026-12-14 (the row of the workflow) |
| Live read-only check against a real Orca (`check_live.py`) | not run for this run. What was tried with a real Orca 1.4.305 before publishing is in the README |
| The real path with this version (claude.ai, the server on one Windows computer, Orca) | two voice conversations in the claude.ai desktop app, on 2026-12-13 and 2026-12-14, before this run and not repeated by it. They are written in the README and in `docs/voice-trial.md` as they were reported by those who held them; this run read no record of them. How the app reached the server was not noted. Not tried: a typed conversation, a phone app, a browser, a real macOS or Linux computer |
| Clean clone from the local repository with no Git/GitHub login | not run: the next row was run in its place |
| Clone from GitHub without login, install as in the README, run the tests | cloned on 2026-12-14 from the address of the repository on GitHub, at the tag `v0.3.0` (commit `a7067fe`), with no Git or GitHub login (an empty Git config, no credential helper, no token); a new virtual environment with Python 3.12 on Windows 11, `requirements.txt` with `constraints.txt`: the packages installed and `python -m unittest` ran 856 tests, all passed, none skipped. Not run: the same on macOS or Linux, and in PowerShell |
| The repository and its release open without logging in | asked for by a program without a login on 2026-12-14: the page of the repository and the page of the release `v0.3.0` both answered 200. Not looked at in a browser |
| The workflow on GitHub (`.github/workflows/tests.yml`) | run for the commit `a7067fe` on 2026-12-14: the 12 jobs of tests (`ubuntu-latest`, `windows-latest` and `macos-latest`, each with Python 3.11, 3.12, 3.13 and 3.14) and the job of `pip-audit` all passed. The run before it, for the commit `bd99486` that first held 0.3.0 on the main branch, failed: tests of `test_autostart.py` on the four jobs of Windows and the four of macOS, which held the text of a temp folder's path against what a program gave back. The tests were corrected in the commit `39c3fcf`; no code of the server, the keeper or the task script was changed. The number of tests in each job, and whether any was skipped, was not noted. The tests use the fake orca, so a real Orca, Tailscale and claude.ai on macOS and Linux are still open |
| README claims | the statements written in the commit of this table (the status line, the first sentence of "What has been tested", the second voice conversation, the entries about a Mac, Linux and the workflow under "Not checked for version 0.3.0") were held against the record of the workflow, the tag as GitHub lists it, and the report of the second voice conversation by those who held it. The other statements were not checked again |
| `CHANGELOG.md` | entry `0.3.0 (2026-12-14)`; "Changed (look at these when you update)" stands first in it |
| Private way to report in `SECURITY.md` | the Security page of the repository was asked for by a program without a login on 2026-12-14: it answered 200 and holds the words "Report a vulnerability"; the form behind them sends to the login page. Not looked at in a browser. No report was sent as a trial |
| Copyright holder in `LICENSE` | atoreti (MIT) |
