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

- `check_live.py` now prints one PASS / FAIL / SKIP line per check and ends with exit code 0 (all passed),
  1 (a check failed) or 2 (could not be set up). It no longer prints item titles, item text or replies:
  only counts, item numbers and status words. New option `--port` (default 8792).
  `show_item` is checked with the first open item it finds instead of always item 1.

## 0.1.0 (2026-12-06)

First public release: five tools (`list_needs_you`, `show_item`, `ask_orchestrator`, `wait_reply`,
`read_replies`), one Bearer key with a lockout after wrong keys, an hourly send limit, and only four exact
orca command shapes.
