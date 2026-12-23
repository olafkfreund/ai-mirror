---
status: draft
issue: 178
author: olafkfreund
---

# Intent: `hidden` means the password check saw the same thing before and after the capture

## Problem

A capture looks for password fields before and after it takes the picture, blacks out what it found and
reports `password_fields`. In three cases it answers `hidden`, or `none`, although a field may be visible:

1. **A further field appears during the capture.** With one field before and two after, the answer is `hidden`.
2. **A field moves during the capture.** In the picture it can be in a place that neither look saw.
3. **A field lies deeper than 64 levels.** The search stops there and does not say so.

An agent, and the person who relies on it, reads `hidden` as "what was found is covered". `point` goes
further: it uses text read from a capture unless the status is `not_checked`.

The documentation says that others may have been missed, so no promise is broken. But the capture knows
that something changed, or that it stopped early, and keeps it to itself. Earlier work already treats a failed read (#172) and a
search that ran out of time (#144) as `not_checked`. These three cases were left out.

## Proposed outcome

- **O1.** When the look after the capture covers a different area than the look before it, the capture reports `not_checked`, and everything either look found is black.
- **O2.** When the search stopped at its depth limit with something left below it, the capture reports `not_checked`, never `hidden` or `none`.
- **O3.** A window that does not change keeps the status it has today, in GTK3, GTK4, Qt, Chromium and Firefox.
- **O4.** `a11y_find` and `a11y_tree` return what they return today.

## Affected users and systems

- `screenshot`, comparison captures and `ocr`, which look twice.
- `point`, which finds fewer controls by text while the status is `not_checked`.
- The check of a window for the live preview, which looks once and accepts only a clear answer.
- p620, razer and p510 with the next bump of `ai-mirror`.

## Constraints

- Must not slow a capture by more than 10 %.
- Must not refuse a capture that is allowed today. The existing refusal, when a first field appears, stays.
- Must not count a different order or a repeated box as a change.
- Known limit that stays: a field that appears and disappears again between the two looks cannot be seen.
- No new dependencies.
- How deep real applications go has never been measured here. The spec needs that number: if common web
  pages pass 64 levels, O2 would take away their status, and the limit itself has to be reconsidered.

## Open questions

1. When the two looks differ, should the capture only report `not_checked`, or first try once more?
   - **Only report it (recommended).** Simple, no extra time, and the agent can take another capture itself.
   - **Try once more.** Fewer `not_checked` answers with animated windows, but such a capture takes about twice as long.
