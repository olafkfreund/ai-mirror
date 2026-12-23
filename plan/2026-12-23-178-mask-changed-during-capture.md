---
status: draft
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
- **Depth.** `Missed` gains an optional record of the applications that were cut at the depth limit. Only the mask asks for it.
  A cut application gives `not_checked` unless its windows are surely elsewhere, the test already used for failed reads.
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

1. `src/ai_mirror/mask.py:257-264`, `after_capture`: clip each box of the first look with `_clip(box, rect)` and drop those
   outside. If `set(before) != set(after)`, or either status is `not_checked`, return `before + after` with `not_checked`. Otherwise `hidden` with boxes and
   `none` without. This covers the special case at 259-260, so remove it.
   Tests in `tests/test_capture_password.py`: a field added, moved and removed, each through `control.screenshot`, a comparison capture and
   `ocr.masked_capture`, with every pixel of every box of both looks black and the status `not_checked`; the same boxes in another
   order and repeated stay `hidden`; a scaled capture whose second area cuts the field, and one whose second area leaves it out, do not
   count as a change; nothing before and one after still refuses an unbuffered `screenshot`.
   → verify by `python3 -m unittest discover -s tests -p 'test_capture_password.py'`; red first: added and moved give `hidden`.
   Deps: none
   Traps: `rect` can be a list or a tuple. Boxes are tuples; keep them so, or `set` fails. `control.py:2069` raises when `after_capture` returns
   boxes and the capture was not buffered: a box outside the cut area must not cause that. Boxes must be painted even
   when the status is `not_checked`.
   Skills: none
2. `src/ai_mirror/a11y.py:163-167` and `655-664`: `Missed` takes `depth=False`; with `depth=True` it has an empty list `cut`, otherwise `cut` is
   `None`. In the plain walk, where `level < depth` is false and `missed.cut` is a list that does not hold this application yet, read the child count
   with the `_read` call `_children` uses (288), and append `missed.app` when it is above 0.
   `src/ai_mirror/mask.py:180`: ask for it. `mask.py:249`: test `[*missed.apps, *missed.cut]` with `elsewhere`.
   Tests in `tests/test_capture_password.py`: a chain that puts a password field at level 65 gives `not_checked`; so does the same chain without a
   password; a field exactly at level 64 is found and gives `hidden`; a deep application whose window is elsewhere changes nothing; a child count that
   fails at the limit gives `not_checked`. In `tests/test_unreadable.py`: `tree` with a small depth and `find` on a deep tree return the
   same as before, without `unreadable`, and `tree` reads no child count at its limit.
   → verify by `python3 -m unittest discover -s tests -p 'test_capture_password.py'` and `-p 'test_unreadable.py'`; red first: level 65 gives `none`.
   Deps: 1
   Traps: `missed.apps` makes `tree` and `find` answer `unreadable`, so never put a cut application there. A password field and a withheld
   node leave the loop before the limit is tested, which is right. Do not touch the Collection path: the mask never uses it.
   Skills: none
3. `tests/check_atspi_failures.py`, part `rest`: a real walk with libatspi over an application of nested panels with a password at level 65, checked in
   `mask` (`not_checked`) and `tree` (no `unreadable`), and one with the password at level 64 (`hidden` is not possible without bounds in the fake: check that its
   window's box is returned with a GTK4 toolkit).
   → verify by `bash tests/check_atspi_failures.sh`: exit 0, about 35 s.
   Deps: 2
   Traps: private D-Bus only. The scene is one JSON argument and nests 64 levels, which Python's `json` accepts.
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
   b. a GTK3 window that moves its password field every 20 ms: the branch gives `not_checked` in at least one of 10 captures and never `hidden` with a
      visible field. The window draws the field on a plain light background, so the script finds visible field pixels by colour.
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

None yet.

## Evidence

None yet.

## Review triage

Plan review pending.
