---
status: approved
issue: 176
spec: spec/2026-12-23-176-gtk4-mask-offset.md
# coders: none. The steps are sequential in the same files, so the manager does them.
tiers:
  1: "heavy — security: the toolkit answer decides what a capture hides"
  2: "heavy — security: password masking in captures"
  3: "standard — one extra field in replies, with regression tests"
  4: "standard — test code only, against the real libatspi"
  5: "light — documentation only"
  6: "heavy — security: the only check of the real applications; needs the owner's grant"
reviewers:
  - codex        # plan review (agent-team default; steps 1, 2 and 6 are heavy)
  - codex-diff   # diff review by a provider other than the implementer (Claude)
files:
  - intent/2026-12-23-176-gtk4-mask-offset.md
  - spec/2026-12-23-176-gtk4-mask-offset.md
  - plan/2026-12-23-176-gtk4-mask-offset.md
  - src/ai_mirror/a11y.py
  - src/ai_mirror/mask.py
  - src/ai_mirror/api.py
  - src/ai_mirror/gotchas.md
  - tests/*.py       # new tests; existing fakes gain a toolkit; atspi_fake.py and check_atspi_failures.py
  - docs/usage.md
  - AGENTS.md
dependencies: []
---

# Plan: the password mask covers the password field in GTK4 windows

GTK4 answers a window-relative position by adding up each parent's position and loses the padding and
border of every parent. The result is right, or too far left and up, and nothing in the answer says
which. The black box over a password field can therefore miss it while the capture reports `hidden`.

Approved decisions carried from the spec:

- **Toolkit.** `a11y.toolkit(app)`, given the application's root and never a control, answers `gtk4`, `other` or `unknown`. `gtk4`: the name is `gtk` in any
  letter case and the major version is 4 or higher. An empty or failed name is `unknown`. So is `gtk` with
  a version that is empty, failed or not a number. GTK3 and every other name is `other`.
- **Mask.** A showing password field of a `gtk4` or `unknown` application hides the part of its window
  inside the captured area, also when the reported position is outside that area. `other` is unchanged.
- **Doubt.** If the reported box of such a field is missing or reaches past the window's edge, the
  status is `not_checked` and the window is still hidden.
- **Warning.** Rows with bounds from `a11y_find` and `a11y_tree`, marks, and a `point` that used
  accessibility carry `bounds_approximate: true` for `gtk4` and `unknown`. Otherwise the field is absent.
- **Cost.** One toolkit read per application and walk. The mask reads it only after finding a password field.
- **Accepted gap.** A popover whose reported box fits inside the window while the real field reaches past
  it stays partly visible under `hidden`. Hyprland does not list popovers.

Not in this plan: correcting GTK4 positions, and a report to GTK (the owner's to write).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no pixel of the zenity password field is visible in a capture | step 2 tests, step 6 live pixel check | pre-merge |
| O2 a capture never reports `hidden` when it cannot place the password field reliably, except the accepted gap | step 1, 2 and 4 tests | pre-merge |
| O3 GTK3, Qt, Chromium and Firefox fields are covered as before, with no larger area | step 2 tests, step 6 live check of each | pre-merge |
| O4 an agent is told that a GTK4 position may be off | step 3 tests, step 6 live reply | pre-merge |

## Steps

1. `src/ai_mirror/a11y.py`, next to `_node` (line 365): add `toolkit(app)`. Read
   `app.get_toolkit_name` and `app.get_toolkit_version` through `_call`, so the walk's time limit applies.
   libatspi documents both as working on application roots only. Every caller therefore keeps the level 0
   accessible that `_walk` yields and passes that one, never the control it is looking at.
   New `tests/test_gtk4_bounds.py`: `GTK` 4.24.1, `gtk` 3.24, `Qt`, `Gecko`, `Chromium`, empty name, raising
   name, `GTK` with empty, raising and non-numeric version.
   → verify by `python3 -m unittest discover -s tests -p 'test_gtk4_bounds.py'`; red first: no such function.
   Deps: none
   Traps: libatspi hides failures as `''` or `None` (#172), so neither may become `other`. The fakes in
   `tests/` have no toolkit methods and would all read as `unknown`: give the fake application roots a GTK3
   default, and make the methods raise on every other fake, so a read from a control fails a test.
   Skills: none
2. `src/ai_mirror/mask.py:206-215`, inside `password_boxes`: when the field's application is not `other`,
   add the window's intersection with `rect` as the box, and set `unplaceable` when `_place_box` refuses or the
   reported box reaches past the window's right or bottom edge. Keep one answer per application in a dict,
   as `pids` does. Add the window's box before the toolkit is read, and replace it by the placed box only once
   the answer is `other`: a read that uses up the time limit ends the walk, and the window must stay hidden.
   Tests in `tests/test_capture_password.py`: the zenity geometry (window 1100,576 361x314,
   field reported at 100,147 168x34) hides the whole window with `hidden`; a reported box outside `rect`; one past the
   edge; no component; `unknown`; two fields in one window; a toolkit read that crosses the time limit, which
   gives the window's box and `not_checked`. The existing exact-box test runs for GTK3, Qt, Chromium and
   Firefox roots and keeps its box and status.
   → verify by `python3 -m unittest discover -s tests -p 'test_capture_password.py'`; red first: the
   zenity case returns the 168x34 box.
   Deps: 1
   Traps: `rect` can cover only part of the window. `_place_box` clips to the window, so the edge test needs the
   unclipped extents. Never lower a `not_checked` to `hidden`. Do not read the toolkit before a
   password field is found, or every capture gets slower.
   Skills: none
3. `src/ai_mirror/a11y.py`: `tree` (791) and `find` (869) add `bounds_approximate: true` to rows that have
   bounds, and `interactive_in` (830) to marks; one toolkit read per application in each walk.
   `src/ai_mirror/api.py:753`: `point` passes the field on when `source` is `a11y`. Tests in
   `tests/test_gtk4_bounds.py` and `tests/test_point.py`: present for `gtk4` and `unknown`, absent for `other`, absent
   on a row without bounds, absent on marks and points found by OCR, and one read per application.
   → verify by `python3 -m unittest discover -s tests -p 'test_gtk4_bounds.py'` and `-p 'test_point.py'`.
   Deps: 1
   Traps: a withheld application or window returns no row fields: do not read its toolkit. Marks are written
   into the image and the frame, so check that the new key passes through `_marked_capture` unchanged.
   Skills: none
4. `tests/atspi_fake.py` and `tests/check_atspi_failures.py`: the fake application answers `ToolkitName` and
   `Version`. Add one that never answers `ToolkitName` and one that answers with an error; both must read as `unknown` with the
   real libatspi, and `GTK` 4.24.1 as `gtk4`. Assert that the requests reached the application's root when a
   control is the first match in a fresh process.
   → verify by `bash tests/check_atspi_failures.sh` (about 35 s; parts run side by side already).
   Deps: 1
   Traps: private D-Bus only, never the desktop. Put the new cases in the shortest part so the total stays level.
   Skills: none
5. `docs/usage.md:222-233` and the entries for `screenshot` (191), `a11y_tree` and `a11y_find` (197-198) and `point` (385),
   `src/ai_mirror/gotchas.md`, and one line under the invariants in `AGENTS.md`: the hidden GTK4 window,
   `bounds_approximate`, and the popover gap.
   → verify by reading the diff, and the full unit suite (some tests read the docs).
   Deps: 2, 3
   Traps: `CLAUDE.md` is a symlink to `AGENTS.md`: edit `AGENTS.md`. Do not generate `gotchas.md`.
   Skills: none
6. Live on p620 with the owner's grant, using the branch's own CLI build. Throwaway windows only, no real
   passwords, a dummy value typed where a field needs one:
   a. zenity username and password dialog: `screenshot` by area and by window, and a comparison capture. Every pixel of
      the window's area is black, the status is `hidden`, `ocr` returns no text from it, and `a11y_find` carries
      `bounds_approximate`.
   b. one password field each in GTK3, Qt, Chromium and Firefox, in a test window with a plain light background:
      the field is black, and the black pixels are the same rectangle as with the deployed version. Replies do
      not contain the box, so the script measures it from the pixels.
   c. capture time with a password field on screen, 20 captures each, deployed version against branch.
      Pass: the median is at most 10 % slower.
   → verify by a script that reads the PNG pixels and prints one line per case, not by eye.
   Deps: 1, 2, 3
   Traps: accessibility is off without a grant, and then the check compares nothing (`not_checked`): assert the
   status before the pixels. The owner's `control off` ends the run at once. Take the generation from
   `status` each time. This session's MCP server runs the deployed version, so comparison captures through
   the branch need its own server and grant.
   Skills: none

## Post-merge

1. Bump the `ai-mirror` input in `nixos_config`. Deploy p620 and razer with the owner's OK. p510 needs its own OK.
2. Tell the owner to reconnect `ai-mirror` in open sessions: a running server keeps the old code.

## Tests

- `nix develop -c python3 -m unittest discover -s tests`: all pass (1282 before this change).
- `nix flake check`: passes.
- `bash tests/check_atspi_failures.sh`: exit 0.
- Diff review by Codex after step 6.

## Rollback

Revert the merge commit and bump the input again. No state or configuration changes.

## Deviations

- Step 6: the test windows were shown one at a time instead of together. With several moved to a hidden
  workspace at once, a capture by the deployed version did not return within 30 s in a trial run. One window
  alone did not show it. Not investigated further.
- Step 6: the zenity password field stayed empty; the check is that the whole window is black. The other fields held a dummy value.

## Evidence

- 1 red: `python3 -m unittest discover -s tests -p test_gtk4_bounds.py` → 13 errors, no attribute 'toolkit'
- 1: `python3 -m unittest discover -s tests -p test_gtk4_bounds.py` → OK
- 2 red: `python3 -m unittest discover -s tests -p test_capture_password.py` → 12 failures; zenity gives (1200, 723, 168, 34), not the window
- 2: `python3 -m unittest discover -s tests -p test_capture_password.py` → 20 tests, OK
- 3 red: `python3 -m unittest discover -s tests -p test_gtk4_bounds.py` → 3 failures, 1 error; `test_point.py` → 1 error
- 3: `python3 -m unittest discover -s tests -p test_gtk4_bounds.py` → OK
- 3: `python3 -m unittest discover -s tests -p test_point.py` → 24 tests, OK
- O4: `python3 -m unittest discover -s tests -p test_gtk4_bounds.py` → tree, find and marks carry `bounds_approximate` for GTK4 only
- 4: `bash tests/check_atspi_failures.sh` → 0 failed in all four parts, 12 new cases, 35 s
- O2: `bash tests/check_atspi_failures.sh` → no answer and an error hide the whole window; only the application's root is asked
- 5: `python3 -m unittest discover -s tests` → 1305 tests, OK (run in four parts)
- 6 red: `live.py`, deployed version, zenity by window → `hidden`, but 5948 of 113354 pixels black
- 6: `live.py`, branch, zenity → `hidden` and every pixel black by window, by area and in two comparison captures; `ocr` finds no lines
- 6: `live.py`, both versions, GTK3, Qt, Chromium → `hidden`, the same black rectangle, no `bounds_approximate`
- 6: `ff.py`, both versions, Firefox, 4 captures each → the same black rectangle in 7; the first one was refused (`a password field appeared during capture`), as the deployed version did in the run before
- 6: `live.py`, area capture with zenity on screen, 20 each → median 396 ms deployed, 400 ms branch (+1.1 %)
- O1: `live.py` → zenity is black in every kind of capture
- O3: `live.py` and `ff.py` → GTK3, Qt, Chromium and Firefox are covered exactly as by the deployed version
- O4: `live.py` → `a11y_find` returns `bounds_approximate: true` for zenity and leaves it out for the other four
- O1: `python3 -m unittest discover -s tests -p test_capture_password.py` → the zenity geometry hides the whole window
- O2: `python3 -m unittest discover -s tests -p test_capture_password.py` → a field past its window is `not_checked`, and the window stays hidden
- O3: `python3 -m unittest discover -s tests -p test_capture_password.py` → GTK3, Qt, Chromium and Gecko keep the exact box
- O2: `python3 -m unittest discover -s tests -p test_gtk4_bounds.py` → a failed or empty answer is `unknown`

## Review triage

- codex r1: 4 findings
- codex r1 F1 [blocker] A toolkit read that uses up the time limit leaves the password window unpainted => fixed (plan/2026-12-23-176-gtk4-mask-offset.md)
- codex r1 F2 [blocker] The plan does not say that the toolkit is read from the application's root => fixed (plan/2026-12-23-176-gtk4-mask-offset.md)
- codex r1 F3 [blocker] A field that appears or moves during the capture, or lies deeper than 64 levels, can be missed under `hidden` => rejected: true and reproduced, but older than this task and outside O2, which is about placing a field that was found; `docs/usage.md:227` says others may be missed; the owner decides on a separate issue
- codex r1 F4 The unchanged boxes of Qt, Chromium and Firefox have no exact check => fixed (plan/2026-12-23-176-gtk4-mask-offset.md)
- codex-diff r1: 4 findings
- codex-diff r1 F1 [blocker] The live evidence is a summary without its output => fixed (the PR description holds the full output and the tested commit)
- codex-diff r1 F2 The private-bus test cannot tell the application from its frame => fixed (e7d8e5e)
- codex-diff r1 F3 Several password fields paint the same window several times => fixed (e7d8e5e)
- codex-diff r1 F4 A GTK version of thousands of digits ends the walk => fixed (e7d8e5e)
