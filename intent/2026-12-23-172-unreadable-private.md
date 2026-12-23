---
status: draft
issue: 172
author: olafkfreund
---

# Intent: an unreadable role or title must not count as "not private"

## Problem

ai-mirror decides what an agent may see from two accessibility reads: a
window's title (is it a private window?) and a control's role (is it a password
field?). When a read fails, `a11y._call` (`src/ai_mirror/a11y.py:146`) returns a
default, and that default means "not private".

An application that stalls for longer than the call timeout and then recovers
can trigger this. An application can also answer with an error.

Measured on 2026-12-23 with libatspi 2.60.6, on a private D-Bus with a fake
application that never answers and a 200 ms timeout:

| Read | What a stalled application gives |
|---|---|
| role, role name | raises an error |
| name (the window title) | `''`, **no error** |
| child count | `-1`, no error |
| child at an index | `None`, no error |

So catching errors is not enough: a title that timed out looks the same as a
window that has no title. The real leak was not reproduced end to end; the
effects below come from reading the code.

1. **Private window admitted.** With title `''`, `a11y_tree` and `a11y_find`
   (`a11y.py:459`, `:496`) list the contents of a private window. `resolve`
   (`:780`) lets `a11y_act` act inside one.
2. **Password text returned.** With role `''`, `_node` (`:231`) returns up to
   120 characters of a password field's text, and the walk goes below it.
   After a `set_text`, `_read_back` (`:1052`) reads the text back and can return
   it in an error.
3. **Owner not asked.** `a11y_act` asks the owner before it sets a password or
   presses a risky control (#144). With an unreadable role or name
   (`:904`, `:907`) it does not ask.
4. **Screenshot mask reports too much certainty.** `password_boxes`
   (`mask.py:195`) skips a control whose role is unreadable and can report
   `none` instead of `not_checked`. A stall is mostly caught already, because one
   timeout uses up the mask's 150 ms; an error reply is not. Children that
   cannot be read are skipped in the same way.

The AT-SPI event listener already drops an event when the role is unknown
(`atspi_events.py:33`), but it has the same gap for a title that timed out
(`:54`).

## Proposed outcome

- **O1.** When a window's title or its application's name cannot be read, none of the window's contents are returned, and the result says that something was withheld.
- **O2.** When a control's role cannot be read, its text is not returned and nothing below it is read.
- **O3.** `a11y_act` does not act in a window whose title or application name cannot be read.
- **O4.** `a11y_act` does not set text or press a control without the owner's answer when the control's role or name cannot be read.
- **O5.** When any role, title or list of children cannot be read during the password check of a capture, `password_fields` is `not_checked`, never `none`.
- **O6.** A window or control that answers and has no name works as it does now.
- **O7.** The event listener reports nothing for a window whose title or application name cannot be read.

## Affected users and systems

- Agents using `a11y_tree`, `a11y_find`, `a11y_act`, `point`, `wait --element`,
  `watch`, `events`, OCR and screenshots while an application is stalled.
- Hosts that run ai-mirror (p620, razer, p510), at their next update.

## Constraints

- Must not weaken the ownership gate, password masking or private-window rules.
- O6 is a hard limit: windows and controls without a name are common. Treating
  every empty name as private would hide ordinary content.
- One stalled application must not make every other application unreadable.
- Lookups must not get noticeably slower when applications answer. The mask
  still has to fit in its 150 ms.
- No new dependency. Tests must not reach the desktop (`guard.arm()`).

## Open questions

1. Items 3 and 4 go further than the issue, which names roles and titles only
   in walks and the mask. The cause is the same. Recommended: include both
   (O4 and O5 as written). Otherwise they become a separate issue.
