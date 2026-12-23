---
status: approved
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
  - src/ai_mirror/a11y.py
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
- **Dropped windows count too.** The walk leaves out a node whose state cannot be read. `Missed` remembers it with its application, and its process joins the set.
- **Unchanged:** the window matching, the depth check of #178, the replies of `a11y_find` and `a11y_tree`, and the user documentation.
- **Known limits that stay:** when the application's own name or role cannot be read, or it cannot hand over its list of windows or one of them, only its own process is
  known. A readable window whose own process id cannot be read is still matched by its application's id. libatspi keeps one id per application, so
  no real application is known to have a window of another process.

No worker: the change is about fifteen lines in two functions, so the manager does it in this session.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a failed read in a window that may be under the capture gives `not_checked`, whatever the process ids are | step 1 tests | pre-merge |
| O2 a stalled application whose windows are all elsewhere does not change the answer | step 1 tests | pre-merge |
| O3 a capture with no failed read keeps its status | step 1 tests, the full suite, the libatspi check, step 2 | pre-merge |

## Steps

1. `src/ai_mirror/a11y.py`:
   - 166-168, `Missed`: a list `dropped` of `(application, node)`.
   - 442-445, `_showing`: when the state cannot be read and a `Missed` is active, append `(missed.app, acc)`.
   `src/ai_mirror/mask.py`, `password_boxes`:
   - 181: `pids` maps an application to a set of process ids.
   - 207: start the set with the root's id; `app_pid` stays a single value.
   - 210-215: read the window's own id before the `withheld` test and add it to the set as it is, `None` included. The key is the part of `node_id` before the first
     dot. The matching below keeps using the window's id or else `app_pid`.
   - 192-195, `elsewhere`: the set of the application, plus the process ids of its `dropped` nodes. True only when the set is known, holds no `None`, each id
     has a row in `all_windows`, and no such row is in `covered_keys`.
   Tests in `tests/test_unreadable.py`, class `Mask`, with a second Hyprland window of process 300 outside the capture:
   - application 300, its window process 100 under the capture, and a failed role, state, child count and child inside the window, and a failed title, role and state of the
     window itself: each `not_checked`; the last three also with a readable second window of process 300. With nothing failing: `hidden`.
   - the same application, a failed title of a window with an unknown process: `not_checked`.
   - an application 300 with two windows, 300 and 400, both elsewhere, and a failed title or state of the second window: `none`, and the test asserts that the
     failing read was made.
   - `test_o5_the_same_failure_elsewhere_is_still_none` stays unchanged.
   → verify by `python3 -m unittest test_unreadable` in `tests/`; red first: every failing-read case under the capture gives `none`.
   Deps: none
   Traps: `missed.app` and the keys of `pids` are strings. Private windows are also yielded as `withheld`: only their process id may be read, which the bus
   answers and not the application. `dropped` also gets nodes inside windows; their process is the application's own.
   Skills: none
2. Time `mask.password_boxes` before and after on a private D-Bus with `tests/atspi_fake.py`: 20 applications of 10 controls each, and a password field as the very last
   control. The script takes the window rows and the accessibility stub from `look` in `tests/check_atspi_failures.py`, with `MAX_SECONDS` raised to 4 as there. Both versions look at the
   same fake by turns, 200 times each, and the medians are compared.
   Every sample must end with the same status, and the fake's call log must show the role of the last control read once per sample: so no sample was cut short.
   The script stays in the scratch directory.
   → verify by its output: at most 5 % slower.
   Deps: 1
   Traps: never the desktop's bus: `AI_MIRROR_PRIVATE_BUS` as in `tests/check_atspi_failures.sh`. The toolkit must not be GTK4, or the box is the window's.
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

- Step 1: `dropped` holds `(application, process id)` instead of `(application, node)`, so the id is read once and within the time limit of the walk, and each
  application is judged once. This came out of the diff review.
- Step 2: 125 samples per version instead of 200, because the script stops after 75 seconds. libatspi asks for the role again only sometimes, so each version also
  counted that it reached the last control: once in every sample. It was timed before the fix from the diff review, which only changes
  what happens after a failed read.

## Evidence

- 1: `python3 -m unittest` over all `tests/test_*.py`, in four parts → 1318 passed
- 1 red: `python3 -m unittest test_unreadable` (new tests, code before the fix) → 16 failures, each `'none' != 'not_checked'`
- 2: `time.py` on a private D-Bus, 20 applications, 125 samples per version → median 291.8 ms before, 288.7 ms after (-1.1 %), every sample reached the last control
- O1: `python3 -m unittest test_unreadable` → eight kinds of failed read give `not_checked`, with one and with two windows
- O2: `python3 -m unittest test_unreadable` → a failed title or state of a second window elsewhere, and the older cases, stay `none`
- O3: `bash tests/check_atspi_failures.sh` → exit 0, 0 failed in all four parts

## Review triage

- codex r1: 3 findings
- codex r1 F1 [blocker] a covered window whose state cannot be read is dropped by the walk, so its process is never counted => fixed (spec/2026-12-23-179-failed-read-other-process.md)
- codex r1 F2 the timing could compare two runs that were both cut short => fixed (plan/2026-12-23-179-failed-read-other-process.md)
- codex r1 F3 the test for a window elsewhere could pass without the failing read => fixed (plan/2026-12-23-179-failed-read-other-process.md)
- codex-diff r1: 1 finding
- codex-diff r1 F1 many unreadable windows of one application cause quadratic process lookups after the time limit => fixed (e905bee)
