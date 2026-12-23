---
status: draft
issue: 176
author: olafkfreund
---

# Intent: the password mask covers the password field in GTK4 windows

## Problem

When a password field is on screen, a capture is meant to black it out and report
`password_fields: "hidden"`. In some GTK4 windows it blacks out the wrong place and still
reports `hidden`. In a zenity login dialog the box lands 24 px left of and 32 px above the
password field, so the field stays visible to the agent.

GTK4 loses the padding and border of every parent when it reports where a widget is. The error
is zero in many layouts, and in others it depends on the application's styling. ai-mirror has no
sign that a position is wrong.

The same positions are returned by `a11y_find` and `a11y_tree`, so a click aimed at them can
miss. The bug is older than #173 and #174.

## Proposed outcome

- **O1.** In the zenity username and password dialog, a capture leaves no pixel of the password field visible.
- **O2.** A capture never reports `hidden` when it cannot place the password field reliably.
- **O3.** Password fields that are placed correctly today, in GTK3, Qt, Chromium and Firefox, are still covered, with no larger area hidden than now.
- **O4.** An agent that reads the position of an element in a GTK4 window is told that the position may be off.

## Affected users and systems

- Anyone whose agent captures a screen with a GTK4 password field on it: p620, razer and p510.
- `screenshot`, `ocr` and the window comparison, which all use the same password check.
- `a11y_find`, `a11y_tree`, `a11y_act` and `point`, which read the same positions.

## Constraints

- Must not trust a fixed correction: the error differs per application.
- Must not make a failed read count as "nothing to hide" (#172).
- Must not slow a capture noticeably beyond the cost accepted in #174.
- No new dependencies.
- The cause is in GTK4. A report to GTK is the owner's to write; agents supply evidence only.

## Open questions

1. When the field cannot be placed reliably, what should a GTK4 capture hide?
   - **The whole window (recommended).** Safe whatever the layout, but the agent cannot see that
     window while a password field is showing.
   - **A larger area around the reported position.** The agent sees more, but a layout with enough
     padding could still leave the field visible, which breaks O2.
2. Is a warning on GTK4 positions (O4) enough for now, with correcting them left to a later issue?
   Recommended: yes. The leak is the urgent part.
