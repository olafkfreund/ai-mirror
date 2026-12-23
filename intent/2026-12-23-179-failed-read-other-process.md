---
status: approved
issue: 179
author: olafkfreund
---

# Intent: a failed read under the capture is never dropped because of a process id

## Problem

When a read fails during the password check of a capture, the answer should be `not_checked` (#172). One
exception is meant to keep a stalled application from spoiling every capture: a failed read does not matter when
all windows of that application are elsewhere.

The check decides this from the process id of the application. The window matching next to it goes by the
process id of the window first. When the two differ, a failed read in a window under the capture is dropped, and
the capture answers `none` although a password field can be visible. This is reproduced with the test fakes for a
failed role, state, child count and child.

It is unlikely in practice. The accessibility library takes the process id from the application's connection, so
an ordinary application and its windows have the same one. No real application is known to do otherwise.

## Proposed outcome

- **O1.** A failed read in a window that may be under the capture gives `not_checked`, whatever the process ids of the application and the window are.
- **O2.** A stalled application whose windows are all elsewhere still does not change the answer of a capture.
- **O3.** A capture with no failed read keeps the status it has today.

## Affected users and systems

- `screenshot`, comparison captures, `ocr`, and the check of a window for the live preview.
- p620, razer and p510 with the next bump of `ai-mirror`.

## Constraints

- Must not slow the password check: it is already 19 % slower since #172.
- Must not make `not_checked` more frequent for ordinary applications.
- Implementation starts after #178 is merged, because both change the same lines.
- No new dependencies.

## Open questions

None.
