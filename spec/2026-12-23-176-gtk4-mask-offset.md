---
status: approved
issue: 176
intent: intent/2026-12-23-176-gtk4-mask-offset.md
---

# Spec: the password mask covers the password field in GTK4 windows

## What GTK4 does

- GTK4 answers a window-relative position by adding up each parent's position
  (`gtkatspiutils.c`, 4.24.1). Each sum loses the padding and border of that parent.
- The reported position is therefore too far left and up, or right. ai-mirror cannot tell which.
- GTK4 calls itself `GTK` with a version such as `4.24.1` (`gtkatspiroot.c`).
- A field in a popover can lie outside the window: 122 px down in a 120 px high window in the test.

## Design

1. **Know the toolkit.** A helper in `a11y.py` reads the application's toolkit name and version and
   answers `gtk4`, `other` or `unknown`. It is `gtk4` when the name is `gtk` in any letter case and the
   major version is 4 or higher. An empty or failed read is `unknown`, never `other` (#172).
2. **Hide the window.** In `mask.password_boxes`, when a showing password field belongs to a `gtk4` or
   `unknown` application, the box is the part of its window inside the captured area. This also holds
   when the reported position is outside the captured area. Fields of `other` applications are placed
   as now.
3. **Say when that is not enough.** If the reported box of such a field is missing, or reaches past the
   window's edge, the status is `not_checked` and the window is still hidden. The field may be in a popover.
4. **Warn about positions.** Rows from `a11y_find` and `a11y_tree`, and the controls listed by
   `screenshot` with `marks`, carry `bounds_approximate: true` when the toolkit is `gtk4` or `unknown`.
   The field is absent otherwise. `point` returns it too when it used such a position.
5. **Cost.** The mask reads the toolkit only after it finds a password field, once per application.
   The tree, find and marks read it once per application. All reads stay inside the existing time limits.
6. **Text.** `docs/usage.md` and `gotchas.md` explain the hidden window and the new field.

`screenshot`, `ocr` and window comparison all use `password_boxes`, so they need no change of their own.

## Alternatives rejected

- **A fixed correction.** The error was 0, 1 and 24/32 px in different layouts.
- **A margin around the reported position.** Enough padding defeats it. The owner chose the window.
- **Working out the lost padding from the tree.** AT-SPI does not report padding or border.
- **Refusing the capture.** The rest of the screen is safe to show.
- **Hiding every GTK4 window.** Only one with a showing password field is affected.
- **Waiting for a GTK fix.** Hosts would leak until every application used the fixed version.

## Risks

- **A popover near the window's edge.** If the reported box fits inside the window but the real field
  reaches past it, that part stays visible and the status is `hidden`. Hyprland does not list popovers,
  so this cannot be detected. This is the one known gap in O2.
- **Less to see.** An agent cannot see a GTK4 window while it shows a password field. It can still use
  `a11y_find`.
- **An application with an empty toolkit name** gets its whole window hidden, which would break O3 for
  it. The live check covers Qt, Chromium and Firefox.
- All three hosts get the change with the next `ai-mirror` bump. p510 needs its own approval.

## Verification

- O1: live on p620 with the owner's grant: in the zenity dialog, every pixel of the window is black in
  `screenshot` by area and by window, and in a comparison capture. `ocr` returns no text from it.
- O2: unit tests for `gtk4`, `unknown`, a failed read, a field outside the captured area, and a box past
  the window's edge. `tests/check_atspi_failures.sh` gains an application that does not answer the
  toolkit read. The popover gap above is documented, not tested.
- O3: unit tests that GTK3, Qt, Chromium and Firefox names give the same boxes as before, and a live
  check of one password field in each. The capture time is measured before and after.
- O4: unit tests for the field in `a11y_find`, `a11y_tree`, marks and `point`, and its absence for other
  toolkits. The live check confirms it for zenity.
