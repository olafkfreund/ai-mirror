---
status: approved
issue: 115
author: olafkfreund
---

# Intent for make desktop observations visible and user-controllable

## Problem

Desktop reads differ in whether they light the watching indicator. The user has no shared preference to pause observations or restrict desktop content to the grant holder.

## Proposed outcome

Applicable desktop reads visibly indicate observation. A human can pause them or require an active, caller-owned grant. Status and setup remain usable under the stricter policy.

## Affected users and systems

Screenshots, attached captures, OCR, clipboard, accessibility, other content-bearing reads, and the bar indicator.

## Constraints

Keep seat control independent of the observation toggle. Ensure every applicable read uses the same policy, including embedded results from action tools. Keep titles and clipboard data out of diagnostics.

## Open questions

The spec should define which metadata remains available while paused and how existing installations choose their policy.
