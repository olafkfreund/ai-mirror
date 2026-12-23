---
status: approved
issue: 179
intent: intent/2026-12-23-179-failed-read-other-process.md
---

# Spec: a failed read under the capture is never dropped because of a process id

## Design

1. **Remember the process of every window, not only of the application.** `mask.password_boxes` keeps, for each application, the
   process id of its root. It will keep a set: that one, and the one of each window the walk lists. A window is added before
   anything else about it is decided, so also when its title or role cannot be read.
2. **Ask all of them.** `elsewhere(app)` says that a failed read does not matter. It will do so only when every process in the set has
   a window known to Hyprland, and none of those windows is under the capture. An unknown process id counts as "perhaps under the capture".
3. **Nothing else changes.** The window matching, `a11y.py` and the depth check of #178 stay as they are.
4. **Text.** None for users: `docs/usage.md` already says that a failed read under the captured area gives `not_checked`.

Tried on a scratch copy of the #178 branch: a failed role, state, child count, child, window title and window role all give
`not_checked` in both arrangements of processes, instead of `none` in one of them. The 80 tests of the four files
that cover this still pass.

## Alternatives rejected

- **Count every failed read**, as #178 does for the depth limit. One stalled application on another workspace would then take the status from
  every capture (O2).
- **Trust the match**: a failed read counts when the application has a window matched under the capture. A window whose title or role cannot be
  read is never matched, so its failure would still be dropped.
- **Leave it**, because no real application is known to do this. The fix is a few lines, and the check should not depend on it.

## Risks

- **Slightly more `not_checked`**: when a read fails in an application that has a window process unknown to Hyprland.
- **What stays**: if the application cannot even list its windows, only its own process id is known. If that one is
  elsewhere, the failure is still dropped. Counting it would break O2 for a stalled application.
- **Time**: libatspi keeps the process id per application, so the additional read costs next to nothing.
- All three hosts get the change with the next `ai-mirror` bump. p510 needs its own approval.

## Verification

- O1: unit tests with an application process elsewhere and a window process under the capture, for a failed role, state, child
  count, child, window title and window role. Red first: they give `none`.
- O2: the existing tests for a stalled application elsewhere stay as they are and pass. One more has a second window that is also elsewhere.
- O3: the existing status tests pass unchanged. `tests/check_atspi_failures.sh` passes with the real libatspi. The password check
  itself is timed before and after with that harness, and is at most 5 % slower.
- No live check: real applications have one process id, so the desktop cannot show the difference.
