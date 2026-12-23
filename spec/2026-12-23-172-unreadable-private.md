---
status: approved
issue: 172
intent: intent/2026-12-23-172-unreadable-private.md
---

# Spec: an unreadable role or title must not count as "not private"

## Findings

Measured on 2026-12-23 with libatspi (at-spi2-core 2.60.6). The failures come
from a fake application on a private D-Bus with a 200 ms timeout. "Direct read"
is the same property read through Gio's D-Bus client.

| Application | libatspi name | direct name read | role | child count | child |
|---|---|---|---|---|---|
| answers, has a name | the name | the name | role | count | child |
| answers, no name | `''` | `''` | role | count | child |
| never answers | `''` after 200 ms | error | error | `-1` | `None` |
| answers with an error | `''` at once | error | error | `-1` | `None` |
| answers with a wrong type | `''` at once | wrong type, detected | role | count | child |

- **libatspi cannot tell "no title" from "could not read the title".** It drops
  the error (`atspi-misc.c:1401`). Timing does not help either: an error reply
  comes back at once.
- **A failed state read gives only `DEFUNCT`** (`atspi-accessible.c:736`), so
  `_showing` says no and the walk skips that control without a trace.
- **Really empty titles are common.** On the owner's desktop 11 of 15 showing
  windows have none. The direct read confirmed all 11 in 5.6 ms together, after
  8.8 ms once to connect.
- **The other failure answers do not occur normally.** In 12 applications and
  1082 controls there was no count of `-1`, no `None` child, no `DEFUNCT` state
  and no empty or invalid role. The slowest of 4491 reads took 10.6 ms.

## Design

### Reading

1. **`_title(acc)` in `a11y.py`** returns the name, or `None` when it cannot be
   read. A name that is not empty is used as it is. An empty one is checked with
   one direct read of the same property: an empty answer means no title, text is
   used as the title, and anything else is `None`. The time limit is what is left
   of the walk, at most 800 ms.
2. **The direct read uses one Gio connection to the accessibility bus** per
   process, made on first use and made again if it has closed. The address comes
   from `AT_SPI_BUS_ADDRESS` or `org.a11y.Bus`, the same places libatspi uses. It
   never starts a service. If the connection fails, the title is `None`.
3. **`_role(acc)`** returns the role name, or `None` when the read fails or gives
   an empty or `invalid` role.
4. **A walk records failed reads** of a role, title, state, child count, child,
   parent or index, with the application they belong to. Ordinary control names
   are not checked: they decide nothing about privacy, and the check would cost
   one read for each unnamed control.

### What each caller does with a failed read

| Where | Now | After |
|---|---|---|
| `_walk_desktop`, both paths: application name, window title | walks into it | yields it as withheld (`unreadable`), does not walk into it |
| `_walk_desktop`, `_walk_subtree`: role | walks below it | does not walk below it |
| `_node`: role | returns text | returns `withheld: unreadable`, with no text, value, caret or labels |
| `_path_from`: role of a control above the match | accepts the match | drops the match |
| `_labelled_by`: role above the label | returns the label | drops the label |
| `tree`, `find` | say nothing | add `unreadable: <count>`; an empty `find` says to try again, not to close a window |
| `wait --element`, `watch` | a miss can confirm `absent` | `unavailable` when nothing was found and something was unreadable |
| `point` | could ring a control in a private window | does not see it; the answer stays "not found", without a reason |
| `interactive_in` (screenshot marks) | could mark it | leaves it out |
| `resolve`: application name, window title | lets `a11y_act` in | `unavailable`, nothing is done |
| `risk_facts`: role, name, description, parents, dialog and its labels, multi-line state | empty means harmless | the facts say `unread` |
| `act`, every action but `focus` | does not ask | asks the owner when `unread` |
| `focused` | could pick the wrong control | `None` (unknown) if a state could not be read; `unread` if the focused control's facts could not |
| `input` rules | type, Space or Enter without asking | ask when the focused control is `unread` |
| `_read_back` after `set_text` | can return a password | does not read text back when the role is unreadable |
| `password_boxes` | can say `none` | `not_checked` when the failed read belongs to an application with a window in the captured area, or one that cannot be placed |
| event listener: application name, window title | treats `''` as no title | drops the event |

- **A new word for an agent:** `withheld: unreadable` on a row, and the
  `unreadable` count. Tool arguments do not change.
- **The question to the owner** has rule `unread` and says "This control could
  not be read, so its risk is unknown." An unattended session has nobody to ask,
  so it is refused, as for other risky actions.
- **The mask needs special care.** It takes a withheld window as "outside the
  capture". An unreadable one must count as a failed read, or the fix itself
  would produce a false `none`.
- **Only the stalled application is affected.** Others are still returned. An
  application outside the captured area does not change `password_fields`,
  unless it uses up the 150 ms, as now.

### Checked and left alone

- Hyprland's own windows (`host.windows`): class, title, position and size come
  in one reply, so one of them cannot fail alone, and a failed reply raises.
- `_a11y_enabled`: a failed read already gives `not_checked`.
- A failed read of actions, bounds, value or process id: it hides a control or
  its position and does not reveal anything.
- `focus` in `a11y_act` never asks, by design (#144). It is still refused in an
  unreadable window.
- Typing when no focused control is found at all: does not ask now (#144) and
  will not. Many applications never report focus.
- An application that lies about its title or role. This change is about failed
  reads, not hostile applications.

## Alternatives rejected

- **Catch the errors in `_call` only.** Misses every title.
- **Treat every empty title as private.** Hides 11 of 15 windows (O6).
- **Judge by response time.** Misses error replies.
- **Read the role as a sign of life.** An application that stalls during the
  title read and recovers before the role read passes. That is the reported case.
- **Read everything through Gio.** Replaces libatspi for no further gain.
- **Wait for a libatspi fix.** Worth reporting there, by the owner, but it would
  arrive much later.

## Risks

- **More questions and more `not_checked`** while an application is stalled. That
  is the intent; normal use should show none (measured above, checked again
  below).
- **If the direct connection fails while libatspi works,** every window without a
  title is withheld. It fails safe, but hides much. `unreadable` in the reply
  makes it visible.
- **The mask has 150 ms.** The first capture of a process pays about 9 ms to
  connect, plus about 0.5 ms for each window without a title.
- **`wait` ends with `unavailable`** on one failed read when nothing matched. It
  already does that for an incomplete search.
- **Hosts:** p620, razer and p510 at their next update. No migration.

## Verification

A new flake check runs the real libatspi against the fake application on a
private D-Bus, for each kind of failure in the table above. Unit tests with fakes
cover each row of the caller table. Each test must fail on the old code first,
except those for O6.

- O1: `tree` and `find` on a private window whose title stalls or gives an error
  return no content and a count of what was unreadable. Same for the
  application's name. Same in a window that recovers after the title read.
- O2: a password field whose role fails returns no text, value or label, and
  nothing below it, in both walk paths and after `set_text`.
- O3: `act` on a control in such a window raises `unavailable` and writes nothing.
- O4: `act` and `input` ask the owner for each failed fact; no answer means
  nothing is written; an unattended session is refused.
- O5: each kind of failed read in a captured window gives `not_checked`; the same
  failure in an application outside the capture still gives `none`.
- O6: a window that answers with an empty title gives the same `tree` and `find`
  result as before. On p620, before and after: same number of nodes, 0
  unreadable, the same `password_fields`, and a median time at most 10% longer
  for `a11y_find` and for the mask.
- O7: the listener reports nothing for each kind of failure and still reports
  events from a window with an empty title.
- All: the full unit suite and `nix flake check`.
