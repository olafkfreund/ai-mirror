---
status: approved
issue: 158
tiers:
  1: "light — one test file, about 20 lines, with the existing test as its check"
reviewers:
  - codex-diff # diff review (agent-team default); every step is light with a check, so no plan review
files:
  - plan/2026-12-19-158-watchdog-cleanup-race.md
  - tests/test_grant_ownership.py
dependencies: []
---

# Plan: wait for the grant watchdog before a test's temp directory goes

## Why

`test_grant_ownership.WatchdogProcess.test_human_stop_releases_an_mcp_hold` failed once in CI (#158, PR #157, commit 585dd66) with `OSError: Directory not empty: '/build/tmp.../ai-mirror'`. A rerun passed, and 6 local runs pass.

The grant watchdog is started detached (`control._start_watchdog`, `start_new_session=True`) and nothing waits for it. After the human stop it can still take the control lock, creating `ai-mirror/*.lock`, while `Base`'s cleanup removes the temporary `XDG_RUNTIME_DIR`. That timing is the likely cause; it has not been reproduced.

## Proposed outcome

- **O1.** No `WatchdogProcess` test leaves a watchdog running when its temporary directory is removed.

## Design

- In `WatchdogProcess`, a cleanup registered after `Base.setUp` waits up to 5 s for every `_watchdog` process whose environment carries this test's `XDG_RUNTIME_DIR` to exit.
  - Cleanups run last-in first-out, so this one runs before the temp directory is removed.
  - It reads `/proc/<pid>/cmdline` and `/proc/<pid>/environ`, and only for the test's own user.
- A watchdog still alive after 5 s fails the test with its pid, instead of racing the removal.
- It kills nothing: the watchdog must exit on its own when control is off, and a test that hides a stuck watchdog would hide a real bug.
- No product code changes.
- Rejected:
  - Polling `time.sleep` before cleanup: it hides the race instead of naming it.
  - Recording the watchdog pid in the state file: that changes product code for a test.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no WatchdogProcess test leaves a watchdog running when its temporary directory is removed | `for i in $(seq 20); do PYTHONPATH=tests python3 -B -m unittest test_grant_ownership.WatchdogProcess; done` all OK, and the full suite and `nix flake check` pass | pre-merge |

## Steps

1. `tests/test_grant_ownership.py`, `WatchdogProcess.setUp`: add the cleanup that waits for this test's watchdogs, as above → verify by 20 runs of `PYTHONPATH=tests python3 -B -m unittest test_grant_ownership.WatchdogProcess`, then `python3 -B -m unittest discover -s tests` and `nix flake check`.
   Deps: none
   Traps: tests cannot reach the desktop; read `/proc` only, never signal a process the test did not start.
   Skills: none

## Post-merge

1. None.

## Tests

- `python3 -B -m unittest discover -s tests` → OK
- `nix flake check` → exit 0

## Rollback

Revert the commit; only a test changes.

## Deviations

None yet.

## Evidence

- 1: `for i in $(seq 20); do PYTHONPATH=tests:src python3 -B -m unittest test_grant_ownership.WatchdogProcess; done` → 20/20 OK
- 1: `python3 -B -m unittest discover -s tests` → Ran 1070 tests, OK; `nix flake check` → exit 0
- 1: a fake `_watchdog` process with the test's XDG_RUNTIME_DIR fails `wait_for_watchdogs` (list has 1 extra element); after it is killed the check passes
- O1: `for i in $(seq 20); do PYTHONPATH=tests:src python3 -B -m unittest test_grant_ownership.WatchdogProcess; done` → 20/20 OK

## Review triage
- codex-diff r1: 1 finding
- codex-diff r1 F1 tests unverified in the reviewer sandbox (no writable temp directory); code confirmed against step 1 => rejected: sandbox limit, the runs are in Evidence (20/20 focused, 1070 tests OK, flake exit 0)
