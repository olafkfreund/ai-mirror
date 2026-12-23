---
status: approved
issue: 178
spec: spec/2026-12-23-178-mask-changed-during-capture.md
coders:
  1: codex   # the owner asked for an agent team; small tricky logic goes to Codex by the default routing
  2: codex   # same; follows step 1 in the same file, so the same worker keeps its context
tiers:
  1: "heavy — security: decides when a capture may say that passwords are hidden"
  2: "heavy — security: decides when the password search counts as complete"
  3: "standard — test code only, against the real libatspi"
  4: "light — documentation only"
  5: "heavy — security: the only check of the real applications; needs the owner's grant"
reviewers:
  - codex        # plan review (agent-team default; steps 1, 2 and 5 are heavy)
  - claude-diff  # diff review by a fresh agent of a provider other than the implementer of steps 1 and 2
files:
  - intent/2026-12-23-178-mask-changed-during-capture.md
  - spec/2026-12-23-178-mask-changed-during-capture.md
  - plan/2026-12-23-178-mask-changed-during-capture.md
  - src/ai_mirror/mask.py
  - src/ai_mirror/a11y.py
  - tests/*.py       # new tests; atspi_fake.py and check_atspi_failures.py
  - docs/usage.md
  - AGENTS.md
dependencies: []
---

# Plan: `hidden` means the password check saw the same thing before and after the capture

A capture looks for password fields before and after it takes the picture. Today it answers `hidden` although a
further field appeared, a field moved, or the search stopped at 64 levels. It must answer `not_checked` then.

Approved decisions carried from the spec:

- **Comparison.** `after_capture` clips the boxes of both looks to the area it is given and compares them as sets.
  Different sets give `not_checked`. Every box of both looks is returned and painted. Order and repeats do not count.
- **Why clip.** A scaled capture is cut to whole blocks, so the second look covers a smaller area than the first.
- **Depth.** `Missed` gains an optional `cut` flag, set when a node at the depth limit has children or their number cannot
  be read. Only the mask asks for it, and answers `not_checked` when it is set. Windows that are surely elsewhere are never entered.
- **Unchanged.** `a11y_find`, `a11y_tree` and marks return the same and make no extra reads. The refusal "a password
  field appeared during capture" stays. The limit stays at 64: the deepest of 13 measured page loads was 36.
- **No second try** when the looks differ (owner's decision).
- **Known limit that stays:** a field that appears and disappears, or moves away and back, between the looks.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a capture whose two looks cover different areas reports `not_checked`, and everything either look found is black | step 1 tests | pre-merge |
| O2 a search that stopped at its depth limit with something left below it reports `not_checked` | step 2 and 3 tests | pre-merge |
| O3 a window that does not change keeps its status in GTK3, GTK4, Qt, Chromium and Firefox | step 1 tests, step 5 live check | pre-merge |
| O4 `a11y_find` and `a11y_tree` return what they return today | step 2 tests | pre-merge |

## Steps

1. `src/ai_mirror/mask.py:257-264`, `after_capture`: `combined = boxes + after`, always returned. Compare
   `{_clip(b, rect) for b in boxes} - {None}` with the same set for `after`. If they differ, or either status is `not_checked`, the status is
   `not_checked`; otherwise `hidden` with boxes and `none` without. This covers the special case at 259-260, so remove it.
   Tests in `tests/test_capture_password.py`: change `test_screenshot_hides_password_field_and_tracks_movement` (402), which moves the field during
   `grim` and expects `hidden`, to expect `not_checked` with every pixel of both boxes black. Add: a field added, moved and
   removed, each through `control.screenshot`, a comparison capture and `ocr.masked_capture`, with the same two assertions; the same boxes in
   another order and repeated stay `hidden`; a scaled capture whose second area cuts the field, and one whose second area
   leaves it out, both stay `hidden` as today; nothing before and one after still refuses an unbuffered `screenshot`.
   → verify by `python3 -m unittest discover -s tests -p 'test_capture_password.py'`; red first: added and moved give `hidden`.
   Deps: none
   Traps: `rect` can be a list or a tuple. Boxes must be painted even when the status is `not_checked`.
   Skills: none
2. `src/ai_mirror/a11y.py:163-167` and `655-664`: `Missed` takes `depth=False` and sets `cut` to `False` with `depth=True`, else to `None`. In the
   plain walk, where `level < depth` is false and `missed.cut is False`, read the child count with the `_read` call `_children` uses
   (288) but with 1 as its default, and set `cut` to `True` when it is above 0.
   `src/ai_mirror/mask.py:180`: ask for it. `mask.py:249`: `or missed.cut`.
   Tests in `tests/test_capture_password.py`: a chain that puts a password field at level 65 gives `not_checked`; so does the same chain without a
   password; a field exactly at level 64 is found and gives `hidden`; a deep application whose window is elsewhere changes nothing; a
   deep covered window whose own process differs from its application's, while that application has a window elsewhere, gives
   `not_checked`; so does a child count that fails at the limit, in both arrangements of processes. In `tests/test_unreadable.py`: `tree` with a small depth, and `find`
   down to its limit through the plain walk, return the same as before without `unreadable`, and `child_reads` of the
   node at the limit is 0 for both.
   → verify by `python3 -m unittest discover -s tests -p 'test_capture_password.py'` and `-p 'test_unreadable.py'`; red first: level 65 gives `none`.
   Deps: 1
   Traps: `missed.apps` makes `tree` and `find` answer `unreadable`, so never record a cut there. A password field and a withheld
   node leave the loop before the limit is tested, which is right. Do not touch the Collection path: the mask never uses it.
   Skills: none
3. `tests/check_atspi_failures.py`, part `rest`: a real walk with libatspi over an application of nested panels, the one at level 64 with its own
   name. With a password at level 65: `mask` answers `not_checked`, and the fake's call log shows that the level-64 panel's child count was
   read, and that neither its child nor the password was asked for. `tree` with depth 64 returns no `unreadable`. With the password at level
   64 and a GTK4 toolkit: the window's whole box is returned (the fake has no positions, so `hidden` is not possible).
   → verify by `bash tests/check_atspi_failures.sh`: exit 0, about 35 s.
   Deps: 2
   Traps: private D-Bus only. The scene is one JSON argument and nests 64 levels, which Python's `json` accepts. `not_checked` alone proves
   nothing here: a timeout gives it too.
   Skills: none
4. `docs/usage.md`, "Password fields in captures": when `not_checked` now appears, and the limit that stays. `AGENTS.md`: one line under
   the invariants.
   → verify by reading the diff, and the full unit suite.
   Deps: 1, 2
   Traps: `CLAUDE.md` is a symlink to `AGENTS.md`: edit `AGENTS.md`.
   Skills: none
5. Live on p620 with the owner's grant, deployed version against branch, throwaway windows only and one at a time, dummy values only:
   a. one still password window each in GTK3, GTK4 (zenity), Qt, Chromium and Firefox: same status and same black pixels in three
      captures each. A first Firefox capture that is refused because its tree is still loading is repeated and reported.
   b. a GTK3 window that moves its password field once, on a signal. The script runs the capture in its own process and wraps
      `mask.password_boxes`: after the first look it sends the signal, waits until the field reports its new place, and lets the capture go on. It
      records the boxes of both looks, requires that they differ, that the status is `not_checked`, and that both places are black. The
      deployed version, run the same way, shows `hidden`. Three runs each.
   c. median time of 20 area captures each: at most 10 % slower.
   → verify by a script that reads the pixels and prints one line per case. The PR carries its full output.
   Deps: 1, 2
   Traps: accessibility is off without a grant, so assert the status first. Test windows take the focus: the owner keeps their hands off.
   Skills: none

## Post-merge

1. Bump the `ai-mirror` input in `nixos_config` and deploy p620 and razer with the owner's OK. p510 needs its own OK.
2. Tell the owner to reconnect `ai-mirror` in open sessions.

## Tests

- `python3 -m unittest discover -s tests`: all pass (1305 before this change), run in four parts at once.
- `nix flake check`: passes.
- `bash tests/check_atspi_failures.sh`: exit 0.
- The manager reruns every check of steps 1 and 2 after the handoff, and commits.
- Diff review by a fresh Claude agent, given only the plan path, the diff and the reviewer contract.

## Rollback

Revert the merge commit and bump the input again. No state or configuration changes.

## Deviations

- Step 2: all its tests are in `tests/test_unreadable.py`, which already has nested nodes, failing reads and process ids.
- Step 5a: one GTK3 capture of the branch, the first after the grant, gave `not_checked`. It did not happen again in 40 further captures,
  and its cause is not known. The deployed version was not the first to capture in that run, so it is not shown to be free of it. The field was black.

## Evidence

- 1: `python3 -m unittest test_capture_password test_masking test_capture_seam test_point test_preview_mask` → 112 passed (Codex wrote it, the manager reran it)
- 1 red: `python3 -m unittest test_capture_password` (new tests, code before the fix) → 10 failures, each `'hidden' != 'not_checked'`
- O1: `python3 -m unittest test_capture_password` → added, moved and removed give `not_checked` in screenshot, comparison and OCR, every pixel of both looks black
- 2: `python3 -m unittest test_capture_password test_unreadable test_a11y_collection test_a11y_password test_gtk4_bounds` → 95 passed (Codex wrote it, the manager reran it)
- 2 red: the same command (new tests, code of step 1) → 6 failures, each `'none' != 'not_checked'`
- O2: `python3 -m unittest test_unreadable` → level 65 gives `not_checked`, level 64 is found and gives `hidden`
- O4: `python3 -m unittest test_unreadable` → `tree` and `find` return the same, with 0 child reads at the limit
- 3: `bash tests/check_atspi_failures.sh` → exit 0, three new `#178` checks ok
- 4: `python3 -m unittest` over all `tests/test_*.py`, in four parts → 1315 passed
- 5: `python3 live178.py` (p620, owner's grant) → 11 of 12 checks ok. Qt, Chromium, Firefox and zenity (GTK4): same status and black pixels in 3+3 captures. Moved field: deployed `hidden`, branch `not_checked`, both places black, 3 of 3 each. Median 416 ms deployed, 410 ms branch (-1.3 %)
- 5 red: `python3 live178.py` → GTK3: the first branch capture of the run gave `not_checked`, the other two and all three deployed ones `hidden`; the black area was the same in all six
- 5: `python3 why178.py` (second grant, logs how each look ended) → GTK3: 20 of 20 deployed and 20 of 20 branch captures `hidden`, first look 73 to 81 ms of its 150 ms
- O3: `python3 live178.py` and `python3 why178.py` → same status in all five toolkits, except the one capture above

## Review triage

- codex r1: 6 findings
- codex r1 F1 [blocker] a cut in a covered window could be dropped, because the test looks at the application's process => fixed (spec/2026-12-23-178-mask-changed-during-capture.md)
- codex r1 F2 [blocker] live step 5b could fail a correct build, or pass without a movement => fixed (plan/2026-12-23-178-mask-changed-during-capture.md)
- codex r1 F3 a field in the strip that a scaled capture cuts off would change from `hidden` to `none` => fixed (plan/2026-12-23-178-mask-changed-during-capture.md)
- codex r1 F4 step 3 could pass on a timeout without reaching level 64 => fixed (plan/2026-12-23-178-mask-changed-during-capture.md)
- codex r1 F5 `find` was not checked for extra reads => fixed (plan/2026-12-23-178-mask-changed-during-capture.md)
- codex r1 F6 an existing test expects `hidden` for a moved field => fixed (plan/2026-12-23-178-mask-changed-during-capture.md)
- claude-diff r1: 2 findings
- claude-diff r1 F1 `cut` is one flag for the whole walk, not one per application => rejected: this is the approved design, and the stricter one
- claude-diff r1 F2 a child count that cannot be read sets `cut` and is also recorded as a failed read => rejected: both give `not_checked`
