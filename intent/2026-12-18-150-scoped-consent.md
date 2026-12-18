---
status: approved
issue: 150
author: olafkfreund
---

# Intent: one grant covers the whole desktop, without mid-task stops

Reopened 2026-12-18. The first version proposed consent scoped to one window
or workspace. The owner rejected it: a scope breaks real work, because
pop-ups, file choosers and windows moved to another monitor fall outside it.
And asking again midway defeats an autonomous agent. The scoped-consent spec
draft is withdrawn.

## Problem

ai-mirror exists so an agent can do a task on the real desktop by itself,
after one human approval. A grant already covers every monitor, window and
layer. But some gate refusals can stop a task partway, with no way forward
except waiting or a human:

- typing refused because a surface appeared after the grant (`_refuse_new_surfaces`): a notification toast, an OSD, a pop-up;
- an app's pop-up or file chooser that opens as a new window or layer, which the agent does not know how to address;
- a window that moves to another monitor or workspace mid-task.

Nobody has checked end to end that a normal multi-window task finishes under
one grant without a stall. Where it does not, the refusal either tells the
agent nothing it can act on, or blocks it on something unrelated to the task.

## Proposed outcome

- **O1.** One approved grant covers the whole desktop: every monitor treated as one desktop, every window, pop-up, file chooser and layer. No action within a grant ever asks the human again. The grant ends only through `control off`, a handoff the agent asked for, holder exit, inactivity expiry or a compositor restart.
- **O2.** An app's pop-up menu, dialog or file chooser, opened during a grant, can be found, typed into and clicked by the agent with the same tools as any window.
- **O3.** A window that moves to another monitor or workspace during a grant stays reachable by its address, and input follows it.
- **O4.** A surface that appears during a grant and cannot take the keyboard (a notification toast, an OSD, the frame) never blocks typing. A surface that may hold the keyboard still refuses. The refusal names a way forward the agent can take by itself: wait for it to close, or address it directly.
- **O5.** A scripted task in the compositor check runs from start to end under one grant, with no human input after the approval. It opens an app's file chooser, types a path into it, and moves a window to a second output then types into it.

## Affected users and systems

- Agents using MCP: fewer stalls, and refusals that say what to do next.
- `control.py`: `_refuse_new_surfaces`, `_furniture`, target and focus checks.
- `host.py`: window and layer lookups. `docs/usage.md`.
- The compositor check, which needs a second virtual output and a test app with a file chooser.

## Constraints

- No safety regression. A surface that may hold the keyboard still refuses typing, because typing into the wrong surface is the failure #29 and #39 fixed. Private windows keep their refusal or masking, and the ownership gate is unchanged.
- No new human prompts during a grant.
- Fail closed where a surface's keyboard behaviour cannot be established.
- No new dependencies.

## Open questions

1. Hyprland's `layers` output has no keyboard-interactivity field. Is a namespace allow-list (notifications, OSD, the frame) acceptable for O4, or must it be measured from the compositor (for example, which surface holds keyboard focus after it maps)?
