---
status: approved
issue: 178
intent: intent/2026-12-23-178-mask-changed-during-capture.md
---

# Spec: `hidden` means the password check saw the same thing before and after the capture

## What was measured

Depth of the accessibility tree, on 2026-12-23, off-screen with a private D-Bus and a 1400x1000 window.
Hidden parts were skipped, as the mask does.

| Page | Chromium: depth, nodes | Firefox: depth, nodes |
|---|---|---|
| github.com/login | 12, 204 (password at 11) | 10, 114 (password at 8) |
| accounts.google.com | 17, 198 | |
| login.microsoftonline.com | 19, 205 | |
| reddit.com/login | 19, 175 | |
| bbc.co.uk/news | 19, 502 | |
| a GitHub pull request list | 21, 565 | 14, 147 |
| a long Wikipedia article | 22, 917 | 18, 453 |
| youtube.com | 24, 374 | |
| amazon.co.uk | 28, 470 | |
| vscode.dev | 36, 423 | |

Nothing came near 64 levels, so the limit stays and reporting it costs these pages nothing. A signed-in
web application or an Electron application was not measured and could be deeper.

## Design

1. **Compare the two looks.** `mask.after_capture` clips the boxes of both looks to the captured area it is
   given and compares them as sets. If the sets differ, the status is `not_checked`. Every box of both looks is
   still returned and painted. Order and repeated boxes do not count.
   - The clipping matters: a scaled capture is cut to whole blocks, so its second look covers a slightly
     smaller area than the first. Without it, a field at the edge would look as if it had changed.
   - Only the comparison is clipped. The boxes and the choice between `hidden` and `none` stay as they are.
   - This replaces the special case for "nothing before, something after", which gives the same answer.
2. **Report the depth limit.** The walk's `Missed` record gains an optional `cut` flag. When the caller asks for it,
   the plain walk checks a node at the depth limit for children, and sets the flag if it has any or if their number
   cannot be read. A password field at the limit is found, and needs nothing below it.
3. **Use it in the mask.** `password_boxes` asks for the flag and answers `not_checked` when it is set. The mask never
   goes into a window that is surely elsewhere, so a cut there cannot happen and needs no further test.
   (Changed after the plan review: the first version reused the test for failed reads. That test looks at the
   application's process, while windows are matched by their own process first, so it could drop a real cut.)
4. **Leave the others alone.** `a11y_find`, `a11y_tree` and marks do not ask, so they make no extra reads and return
   what they return today. The mask never uses the Collection search, so that needs no change.
5. **Text.** `docs/usage.md` says when `not_checked` now appears, and names the limit that stays.

`screenshot`, comparison captures and `ocr` all go through these two functions, so they need no change. The
refusal "a password field appeared during capture" also stays as it is.

## Alternatives rejected

- **Try the capture once more.** Decided against by the owner.
- **Refuse the capture.** The rest of the picture is still useful, and the status already carries the doubt.
- **Ignore small movements.** A field that moved by a few pixels shows those pixels.
- **Compare the total area instead of the boxes.** More code, for the rare case of one box inside another.
- **Raise the depth limit.** It would move the hole, not close it.
- **Always check for children at the limit.** `a11y_tree` is often called with a small depth and would pay one more
  read for every node there.

## Risks

- **More `not_checked`** while a page with a password field scrolls or animates, or when a login form closes during
  the capture. `point` then finds nothing by text in that picture. That is the intended answer.
- **A field that appears and disappears between the looks**, or moves away and back, is still missed. It cannot be
  seen from here, and the documentation says so.
- **An application deeper than 64 levels** always gets `not_checked`, and its window is refused for the live preview.
- All three hosts get the change with the next `ai-mirror` bump. p510 needs its own approval.

## Verification

- O1: unit tests for a field that is added, moved and removed, each with every box painted, through `screenshot`, a
  comparison capture and `ocr`. The same boxes in another order or repeated stay `hidden`. A field cut by the
  smaller second area stays `hidden`.
- O2: unit tests for a tree of 65 levels, with a password field below the limit, with none, and in an application whose
  window is elsewhere. `tests/check_atspi_failures.sh` gains a deep application, read with the real libatspi.
- O3: live on p620 with the owner's grant, deployed version against branch: one still password window each in GTK3, GTK4,
  Qt, Chromium and Firefox keeps its status and its black area. The median capture time is at most 10 % higher.
- O4: unit tests that `a11y_find` and `a11y_tree` return the same and make no extra reads on a tree deeper than their limit.
