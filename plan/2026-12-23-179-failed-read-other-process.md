---
status: draft
issue: 179
spec: spec/2026-12-23-179-failed-read-other-process.md
tiers:
  1: "heavy — security: decides when a failed password check may be ignored"
  2: "standard — measurement only, changes no file of the repository"
reviewers:
  - codex         # plan review (agent-team default: step 1 is heavy)
  - codex (diff)  # diff review; the manager, Claude, implements step 1
files:
  - intent/2026-12-23-179-failed-read-other-process.md
  - spec/2026-12-23-179-failed-read-other-process.md
  - plan/2026-12-23-179-failed-read-other-process.md
  - src/ai_mirror/mask.py
  - tests/test_unreadable.py
dependencies: []
---

# Plan: a failed read under the capture is never dropped because of a process id

The password check of a capture answers `not_checked` when a read fails, except in an application whose windows are all elsewhere. It
decides "elsewhere" from the process of the application, while windows are matched by their own process first. When the two differ, a
failed read under the capture is dropped and the answer is `none`.

Approved decisions carried from the spec:

- **Every window's process counts.** For each application the check keeps a set of process ids: the root's, and each listed window's own. A
  window is added before anything else about it is decided, so also when its title or role cannot be read.
- **All must be elsewhere.** A failed read is ignored only when every id in the set has a window known to Hyprland and none of these is under the
  capture. An id that is unknown (`None`) counts as perhaps under the capture.
- **Unchanged:** the window matching, `a11y.py`, the depth check of #178, and the user documentation.
- **Known limits that stay:** an application that cannot list its windows is judged by its own process only. A readable window whose own process id cannot be read is
  still matched by its application's id. libatspi keeps one id per application, so no real application is known to do either.

No worker: the change is one function of about ten lines, so the manager does it in this session.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a failed read in a window that may be under the capture gives `not_checked`, whatever the process ids are | step 1 tests | pre-merge |
| O2 a stalled application whose windows are all elsewhere does not change the answer | step 1 tests | pre-merge |
| O3 a capture with no failed read keeps its status | step 1 tests, the full suite, the libatspi check, step 2 | pre-merge |

## Steps

1. `src/ai_mirror/mask.py`, `password_boxes`:
   - 181: `pids` maps an application to a set of process ids.
   - 192-195, `elsewhere`: true only when the application is in `pids` and each of its ids is not `None`, has a row in `all_windows`, and has no row in `covered_keys`.
   - 207: start the set with the root's id; `app_pid` stays a single value.
   - 210-215: read the window's own id before the `withheld` test and add it to the set as it is, `None` included. The key is the part of `node_id` before the first
     dot. The matching below keeps using the window's id or else `app_pid`.
   Tests in `tests/test_unreadable.py`, class `Mask`, with a second Hyprland window of process 300 outside the capture:
   - application 300, its window process 100 under the capture, and a failed role, state, child count, child, window title and window role: each `not_checked`;
     with nothing failing: `hidden`.
   - the same application, a failed window title and an unknown window process: `not_checked`.
   - an application 300 with two windows, 300 and 400, both elsewhere, and a failed read: `none`.
   - the existing `test_o5_the_same_failure_elsewhere_is_still_none` stays unchanged.
   → verify by `python3 -m unittest test_unreadable` in `tests/`; red first: the seven failing-read cases give `none`.
   Deps: none
   Traps: `missed.app` and the keys of `pids` are strings. Private windows are also yielded as `withheld`: only their process id may be read, which the bus
   answers and not the application.
   Skills: none
2. Time `mask.password_boxes` before and after on a private D-Bus with `tests/atspi_fake.py` and 20 applications of 10 controls each: both versions look at the same fake
   by turns, 200 times each, and the medians are compared. The script stays in the scratch directory.
   → verify by its output: at most 5 % slower.
   Deps: 1
   Traps: never the desktop's bus: `AI_MIRROR_PRIVATE_BUS` as in `tests/check_atspi_failures.sh`.
   Skills: none

## Post-merge

1. Bump the `ai-mirror` input in `nixos_config`, together with #178, and deploy the hosts the owner names. p510 needs its own OK.
2. Tell the owner to reconnect `ai-mirror` in open sessions.

## Tests

- `python3 -m unittest discover -s tests`: all pass (1315 before this change), run in four parts at once.
- `bash tests/check_atspi_failures.sh`: exit 0.
- `nix flake check`: passes.

## Rollback

Revert the merge commit and bump the input again. No state or configuration changes.

## Deviations

None yet.

## Evidence

None yet.

## Review triage

Plan review pending.
