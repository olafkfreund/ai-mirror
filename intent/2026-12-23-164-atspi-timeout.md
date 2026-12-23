---
status: draft
issue: 164
author: olafkfreund
---

# Intent: concurrent accessibility walks must not change each other's timeout

## Problem

libatspi has one call timeout for the whole process. Each accessibility walk
sets it once from its own remaining time (1 ms to 1 s) and puts the default
(800 ms) back when it ends (`src/ai_mirror/a11y.py:416` and `:426`). Since
`watch` (#145), an `element` watch walks on its own thread while the MCP main
thread can walk too, so each can change the other's timeout.

Two things go wrong:

1. **Too long** (reported in the issue). A walk with little time left gets
   800 ms or 1 s back, and one native call can run that far past its deadline.
2. **Too short** (found while writing this, by reading the code; not yet
   reproduced). A watch probe that starts just before the watch's deadline can
   set a timeout of a few milliseconds. Calls the main thread makes meanwhile
   can then fail. `_call` (`a11y.py:146`) turns a failed call into a default
   value, so the failure is silent, and some defaults are not safe:
   - a failed role read gives `''`, which is not "password text". `_node` can
     then return the field's text, and the screenshot mask (`mask.py:195`) can
     miss a password box;
   - a failed title read gives `''`, so a window that is private because of its
     title can be admitted;
   - a failed child count gives 0, so a lookup can report "not found" for
     something that is on the screen.

   Accessibility calls outside a walk, such as those `a11y_act` makes, rely on
   the 800 ms default and are exposed in the same way.

The issue says no data crosses between walks. That holds, but because of the
second case the worst outcome is not only a late reply.

## Proposed outcome

- **O1.** While an `element` watch runs, no accessibility call made for another request gets a timeout set by the watch.
- **O2.** While another request walks the tree, no accessibility call made for the watch gets a timeout set by that request.
- **O3.** A walk ends no later after its deadline with a concurrent walk than it does alone.
- **O4.** A foreground accessibility request made during an `element` watch still answers within its own time limit.

## Affected users and systems

- Anyone using `watch` with an `element` predicate together with `a11y_find`,
  `a11y_tree`, `a11y_act`, `point`, `wait --element` or a masked screenshot in
  the same MCP server.
- Hosts that run ai-mirror (p620, razer, p510), at their next update.
- Separate CLI calls and separate MCP servers are not affected: each process
  has its own timeout.

## Constraints

- Must not weaken the ownership gate, password masking or private-window rules.
- `control off` and the kill switch must stop a watch and a foreground walk as
  promptly as they do now.
- No new dependency, and no change to tool arguments or results.
- Tests must not reach the desktop (`guard.arm()`).
- The spec must check whether libatspi supports calls from two threads at all.
  If it does not, correcting the timeout alone is not enough.

## Open questions

1. **Should unsafe defaults be fixed here too?** An application that hangs for
   over a second can make a role or title read fail with no second walk
   involved. Recommendation: a separate issue, because it changes privacy rules
   in every walk, while this task removes the concurrent cause.

The mechanism (a lock, a separate process or a timeout per call) is left to the
spec. A timeout set before each call does not meet O1 and O2 alone: the other
thread can change it between the set and the call.
