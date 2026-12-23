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
3. **Windows that the walk drops count too.** A window whose state cannot be read is left out by the walk, so the mask never sees it.
   The walk's `Missed` record will remember such nodes, and `elsewhere` adds their processes to the set. (Added after the plan review, which
   showed that a password could still be missed under `none` this way.)
   The window matching and the depth check of #178 stay as they are, and `a11y_find` and `a11y_tree` return what they return today.
4. **Text.** None for users: `docs/usage.md` already says that a failed read under the captured area gives `not_checked`.

Tried on a scratch copy: a failed role, state, child count and child inside the window, and a failed title, role and state of the window
itself, all give `not_checked` in both arrangements of processes. A failed title or state of a window that is elsewhere still gives `none`.

## Alternatives rejected

- **Count every failed read**, as #178 does for the depth limit. One stalled application on another workspace would then take the status from
  every capture (O2).
- **Trust the match**: a failed read counts when the application has a window matched under the capture. A window whose title or role cannot be
  read is never matched, so its failure would still be dropped.
- **Leave it**, because no real application is known to do this. The fix is a few lines, and the check should not depend on it.

## Risks

- **Slightly more `not_checked`**: when a read fails in an application that has a window process unknown to Hyprland.
- **What stays**: when the application's own name or role cannot be read, or it cannot hand over its list of windows or one of them, there is no window to
  ask for a process. Only the application's own process is known then. If that one is elsewhere, the failure is still
  dropped. Counting it would break O2 for a stalled application.
- **O2 needs known processes**: a window with a failed read and an unknown process id gives `not_checked`, also when it is elsewhere.
- **Time**: libatspi keeps the process id per application, so the additional read costs next to nothing.
- All three hosts get the change with the next `ai-mirror` bump. p510 needs its own approval.

## Verification

- O1: unit tests with an application process elsewhere and a window process under the capture, for a failed role, state, child
  count and child inside the window, and a failed title, role and state of the window itself. Red first: they give `none`.
- O2: the existing tests for a stalled application elsewhere stay as they are and pass. One more has a second window that is also elsewhere.
- O3: the existing status tests pass unchanged. `tests/check_atspi_failures.sh` passes with the real libatspi. The password check
  itself is timed before and after with that harness, and is at most 5 % slower.
- No live check: real applications have one process id, so the desktop cannot show the difference.
