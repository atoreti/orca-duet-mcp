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

## 7. License

`LICENSE` is MIT. Copyright holder: atoreti.

## Last run (2026-12-06, version 0.1.0, the commit that was published)

| Check | Result |
|---|---|
| Private word list (36 words: user name, computer name, tailnet, e-mail, account names, real bot names, real message ids and terminal handles, private project names, absolute user paths) over every file git would publish | 0 hits (only the generic example path in this checklist) |
| Same word list over the whole history (`git log -p --all`; the history is one commit) | 0 hits (only the same example line) |
| Names in the history | only `Claude <noreply@anthropic.com>` |
| Internal notes (task ids, decision numbers, private document names) | 0 hits |
| Real key strings (the key of the private setup and the key made for the live trial) in any file | 0 hits |
| `.gitignore` covers key / logs / sent list / local config / `.venv` | yes |
| Unit tests | 50 passed |
| Each safeguard broken on purpose: 16 variants (lockout, counting rules, send cap, config loading, gate) and 10 for error text reaching Claude | every variant made the tests fail (run again on this version). The 2 variants for test isolation were run on an earlier commit with the same `server.py` and `test_server.py` |
| Error text shown to Claude | fixed message and error id only; full text only in the local `errors.log` |
| Live read-only check against a real Orca (`check_live.py`, temporary key, port 8792, nothing sent) | 401 for no key / wrong key / key in URL, 200 for the right key, read tools returned items |
| Live trial over the real path (claude.ai → Tailscale Funnel → Windows → Orca), set up from this README only | see "What has been tested" in the README |
| Clean clone with no Git/GitHub login, fresh virtual environment from `requirements.txt` + `constraints.txt` (Python 3.12), in Git Bash and in PowerShell | installs and tests pass (from the local repository, before publishing) |
| Clone from GitHub without login, install as in the README, run the tests | done right after publishing; not part of this commit |
| Copyright holder in `LICENSE` | atoreti |
