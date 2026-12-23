---
status: approved
issue: 172
spec: spec/2026-12-23-172-unreadable-private.md
# coders: none. The steps are sequential in one file, so the manager does them.
tiers:
  1: "heavy — security: the reads every privacy decision will rest on"
  2: "heavy — security: private windows and password text in walks"
  3: "heavy — security: the owner's consent before a risky action"
  4: "heavy — security: password masking in captures"
  5: "standard — two small local changes with regression tests: the event listener and Hyprland's replies"
  6: "standard — a new check with the real libatspi; test code only"
  7: "light — documentation only"
  8: "standard — read-only before and after comparison on p620"
reviewers:
  - codex        # plan review (agent-team default; steps 1 to 4 are heavy)
  - codex-diff   # diff review by a provider other than the implementer (Claude)
files:
  - intent/2026-12-23-172-unreadable-private.md
  - spec/2026-12-23-172-unreadable-private.md
  - plan/2026-12-23-172-unreadable-private.md
  - src/ai_mirror/a11y.py
  - src/ai_mirror/a11y_probe.py
  - src/ai_mirror/api.py
  - src/ai_mirror/atspi_events.py
  - src/ai_mirror/host.py
  - src/ai_mirror/privacy.py
  - src/ai_mirror/mask.py
  - src/ai_mirror/risk.py
  - src/ai_mirror/wait.py
  - tests/*.py                       # new test_unreadable.py; existing fakes gain the new reads
  - tests/check_atspi_failures.sh    # new; its .py and atspi_fake.py are under tests/*.py
  - flake.nix                        # one new check, no new input
  - docs/usage.md
  - AGENTS.md
dependencies: []
---

# Plan: an unreadable role or title must not count as "not private"

ai-mirror decides what an agent may see and when to ask the owner from
accessibility reads. A failed read becomes a default that means "harmless".
libatspi hides many failures: a title that could not be read is `''`, a child
count `-1`, a child `None`, a state set only `DEFUNCT`. Only a role read raises.

Approved decisions carried from the spec:

- **Title.** `_title(acc)` returns the name, or `None` when unreadable. A name
  that is not empty is used as it is. An empty one is checked with one direct
  D-Bus read of the same property: an empty string means no title, text is used
  as the title, anything else (error, timeout, wrong type) is `None`.
- **Direct read.** One Gio connection to the accessibility bus per process, made
  on first use and again if closed. Address from `AT_SPI_BUS_ADDRESS`, else
  `org.a11y.Bus` `GetAddress`. `NO_AUTO_START`. Time limit: what is left of the
  walk, at most 800 ms, shared by the address, the connection, the sign-in and the
  read, and enforced by cancelling. A failed connection gives `None`.
- **Role.** `_role(acc)` returns the role name, or `None` when the read fails or
  gives `''` or `invalid`. The walk reads it once and hands it to its caller with
  the node, so one answer decides both what is returned and what is entered.
- **Failed reads are recorded** during a walk with the application they belong to:
  role, title, state, child count, child, parent, index. A parent of `None` before
  the application is reached is a failed read.
- **Names of ordinary controls** are checked only when a lookup by name is about to
  confirm that a control is absent. Checking all adds about 230 ms to a 1 s walk.
- **Walks.** An application or window with an unreadable name is yielded as
  withheld (`unreadable`) and not entered. Nothing below a control with an
  unreadable role is read. Such a control is returned as `withheld: unreadable`
  without text, value, caret or labels. A match below an unreadable role is
  dropped, and so is a label.
- **Replies.** `tree` and `find` add `unreadable: <count>` when it is not 0. An
  empty `find` with unreadable windows says to try again. No name of an
  unreadable window or application appears in a reply.
- **Lookups that found nothing** while something was unreadable run once more
  within their time limit, because a control that vanishes during a walk is also a
  failed read. After a second failure `wait` and `watch` say `unavailable`. They
  never take it as proof that a control is absent.
- **`point`** gives no reason for "not found" and does not try OCR after a failed
  read. Marks leave the control out.
- **`a11y_act`** raises `unavailable` and writes nothing when the application's
  name, the window's title or a role on the path is unreadable, and `sensitive`
  below a password field. Every action but `focus` asks the owner
  when a fact behind the risk rules is unreadable: rule `unread`, reason "This
  control could not be read, so its risk is unknown." An unattended session is
  refused. Text is not read back when the role is unreadable.
- **`input`.** `focused` has three answers: the control, `None` after a complete
  search without a focus (as now, #144), and `unread` when a read failed or the
  walk stopped after one. On `unread`, typing, Space, Enter, Delete and Ctrl+D ask.
  After a yes the focus is read again: still `unread` leaves it to the window
  check, a readable one counts as changed and nothing is sent.
- **Mask.** `not_checked` unless the failed read belongs to an application whose
  process id is known and has windows, none of them in the captured area. An
  unreadable window, or one placed without a process id, is never "outside".
- **Event listener.** Reads the application's name and the window's title directly
  for every event, not from libatspi's cache, and drops the event on a failure.
- **Hyprland's replies.** A window whose class or title is missing or not text is
  private. A monitor without a workspace name raises. A visible private window
  without a usable position refuses the capture.

Rejected: catching errors only (misses titles), treating every empty title as
private (hides 11 of 15 windows on the owner's desktop), judging by response time
(misses error replies), and using a role read as a sign of life (misses an
application that recovers in between).

Out of scope, with reasons in the spec: failed reads of layers and of the Hyprland
config (deliberate, documented choices), failed reads that only hide a control,
typing after a complete search without a focus (#144), an unnamed control in
`a11y_find`, and applications that lie.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 When a window's title or its application's name cannot be read, none of the window's contents are returned, and the result says that something was withheld | steps 2 and 6 | pre-merge |
| O2 When a control's role cannot be read, its text is not returned and nothing below it is read | steps 2, 3 and 6 | pre-merge |
| O3 `a11y_act` does not act in a window whose title or application name cannot be read | steps 3 and 6 | pre-merge |
| O4 `a11y_act` does not set text or press a control without the owner's answer when the control's role or name cannot be read | step 3 | pre-merge |
| O5 When any role, title or list of children cannot be read during the password check of a capture, `password_fields` is `not_checked`, never `none` | steps 4 and 6 | pre-merge |
| O6 A window or control that answers and has no name works as it does now | steps 2, 4, 6 and 8 | pre-merge |
| O7 The event listener reports nothing for a window whose title or application name cannot be read | step 5 | pre-merge |

For O5, an application with no window in the captured area is the approved
exception (spec, "Only the stalled application is affected").

## Steps

1. `src/ai_mirror/a11y.py` near `_call` (:146): add `_direct(acc, prop)` (the Gio
   read, the only place that touches the connection), `_text(acc, prop)` with
   `_title(acc)` for `Name`, `_role(acc)`, and `_missed()`, which records a failed
   read in a ContextVar list that a walk's caller may set. Add
   `_children(acc)`, which yields `(index, child)` and records a count below 0, a
   `None` child or a `DEFUNCT` state; it replaces the four copies of the
   child loop in the walks. → verify by `tests/test_unreadable.py`: each kind of
   answer in the spec's table, a closed connection, a connection that fails, and a
   bus socket that accepts and never answers (must return within the limit)
   Deps: none
   Traps: tests cannot reach the desktop. `Base.setUp` stubs `_direct` to return
   `''`, so existing fakes keep meaning "really empty"; tests of a failure
   override it. `_check_budget` must still run around every read, and a failed read
   is recorded before that check can stop the walk. Only the main thread or a child
   process may call these (#164).
   Skills: none
2. `src/ai_mirror/a11y.py` `_labelled_by` (:173), `_node` (:212), `_path_from`
   (:332), `_app_matches` (:354), `_first_showing_child` (:366), `_walk_subtree`
   (:374), `_walk_desktop` (:429, both paths), `tree` (:625), `interactive_in`
   (:657), `find` (:684): use the new reads as decided above. The walk yields the
   role as a seventh value; its users in `a11y.py` and `mask.py` take it instead of
   reading it again. Add one helper that runs `find` for a yes or no answer, with
   the single retry and the name check for `absent`, and use it in
   `src/ai_mirror/wait.py:293` and `src/ai_mirror/a11y_probe.py:61`. → verify by
   `tests/test_unreadable.py`: for the tree walk, the collection walk and the
   fallback walk, each of an unreadable application name, window title and role;
   a window that recovers right after the title read; a role that fails and
   recovers in turn, with zero calls to the text and child getters; an empty title
   and an unnamed control that work as before; through the public `wait` and
   `watch`, `absent` with a vanished control, a stalled application, a control
   whose name fails and a control that has no name
   Deps: 1
   Traps: `find` reads the application's name again for its notes (:705); it must
   not be reported for an unreadable one. `kept_out` tells the agent to close the
   window, which is wrong advice here. The probe child must still print only two
   booleans, and has to be told that the watch is for `absent`. The tests that
   replace `_walk` need the seventh value.
   Skills: none
3. `src/ai_mirror/a11y.py` `resolve` (:762), `risk_facts` (:801), `focused`
   (:832), `act` (:881), `_read_back` (:1004); `src/ai_mirror/risk.py`
   `press_reason`, `_key_reason`, `input_reasons`; `src/ai_mirror/api.py:643-651`
   and `:670-679`: facts carry `unread`, and the rules ask on it. `_point`
   (`api.py:709`) returns "not found" after a failed read. → verify by
   `tests/test_unreadable.py` and `tests/test_risk_input.py`: each fact unreadable
   in turn asks; zero writes before an answer and after a no; unattended is refused;
   `focus` does not ask; the three answers of `focused` through `_input_gate`, for
   typing, Space, Enter, Delete and Ctrl+D; a malformed parent; a password field
   whose role fails after `set_text` returns no text and its text getter is not
   called, also through `_states`; `point` never starts OCR after a failed read
   and still does after an ordinary miss
   Deps: 1, 2
   Traps: `ask.action` needs `role` and `name` as text, so `None` becomes `''`. The
   name and reason never go to the audit log. After the answer, `act` compares role
   and name again; unread before and readable after counts as changed. The parent
   search ends at the role `application`; a `None` before that is a failed read.
   Skills: none
4. `src/ai_mirror/mask.py` `password_boxes` (:120): collect the walk's failed
   reads and give `not_checked` when one is relevant to the captured area. →
   verify by `tests/test_unreadable.py`: each kind of failure in a captured window,
   the same in an application outside it, an unreadable window title, an empty
   title, a failed process id with another window of the same title, one application
   with a window inside and one outside, and a desktop whose children fail
   Deps: 1, 2
   Traps: level 1 with `withheld` sets the frame state to "outside" (:183), which
   would hide an unreadable window. The walk runs ahead of the loop, so a failed
   read is matched by its application's index and not by the current state.
   Skills: none
5. `src/ai_mirror/atspi_events.py:54`: read both names with `a11y._direct`.
   `src/ai_mirror/host.py` `windows` (:303) and `visible_workspaces` (:250), and
   `src/ai_mirror/privacy.py` `refuse` (:83): as decided above. → verify by
   `tests/test_atspi_child.py`: no row for an unreadable name, also with a cached
   title, and a row for an empty title; and by `tests/test_unreadable.py` for
   Hyprland's replies
   Deps: 1
   Traps: this process runs a main loop, so libatspi caches here. Test rows without
   a class or title must gain one, not be exempted.
   Skills: none
6. `tests/atspi_fake.py` (a fake registry and applications on a private D-Bus),
   `tests/check_atspi_failures.py` and `.sh`, and a check `atspi-failures` in
   `flake.nix`: the real libatspi and the real `a11y` and `mask` code against
   applications that stall, answer with an error, answer with a wrong type, or
   answer normally, and the listener with a cached title that then fails. Covers O1,
   O2, O3, O5, O6 and O7. → verify by running it against the source of `master` (must
   fail) and against this branch (must pass)
   Deps: 2, 3, 4, 5
   Traps: the names must not match `test_*.py`, or the unit run would pick them up
   without a bus. It must refuse to run unless the bus is the private one.
   Skills: none
7. `docs/usage.md` (`a11y_tree`, `a11y_find`, `a11y_act`, `wait`, password fields)
   and `AGENTS.md` (an invariant: a failed read is never "not private"; the new
   check) → verify by reading them against the code
   Deps: 2, 3, 4
   Traps: `CLAUDE.md` is a symlink to `AGENTS.md`.
   Skills: none
8. Live comparison on p620, this branch against `master` in a separate worktree,
   alternating, 10 runs each: node count of `tree`, `unreadable`, status and time of
   `password_boxes` for each output, time of a `find` that matches nothing. Counts
   and times only. Also 10 first captures in new processes, for the cold connection.
   → pass when `unreadable` is 0, the node counts and statuses are the same within a
   pair, each median is at most 10% longer, and no first capture turns
   `not_checked` because of its connection
   Deps: 1 to 4
   Traps: read-only, `enable=False`, no names printed. The desktop is in use: a pair
   whose node counts differ is run again, up to three times, and reported.
   Skills: none

## Tests

- Every test for O1 to O5 and O7 is run against the old code first and must fail at
  its own assertion. The setup must work without `_direct`, so that it does not fail
  there instead.
- Full unit suite: `python3 -m unittest discover -s tests` in parallel groups.
- `nix flake check -L` on the final commit: exit 0.

## Rollback

Revert the squash commit. No state, option or file format changes.

## Deviations

- Step 1, a child that is `None`: the plan counts every one as a failed read. On the owner's desktop a
  Qt WebEngine application (a Teams client) counts one child and then answers with the null reference
  `/org/a11y/atspi/null`, on 4 elements. Every capture over it would have been `not_checked` and every
  `absent` wait `unavailable`. So a `None` child is now checked with one direct read, as an empty title
  is (`_no_child`). An answered null means no child, as before this change; no answer, an error or
  anything else is still a failed read. The spec's "no `None` child" was true when it was measured.
- Step 4: `password_boxes` loads the accessibility library before its 150 ms start. Loading takes about
  80 ms once per process and used to count. With the new reads, 34 of 40 first captures came back
  `not_checked`, against 6 of 40 on `master`. Now 4 of 40, against 5 of 40.
- Step 1: `_role` gives `''` and not `None` for an unreadable role, because the rows and the question to
  the owner need text. A role that was read is never `''`. The function that records a failure is `_miss`.
- Step 3: the tests of the `input` rules are in `tests/test_unreadable.py` (class `Input`), with the
  other failure tests, and not in `tests/test_risk_input.py`.
- Step 8: accessibility was switched off on the desktop, so `password_boxes` alone would have compared
  nothing. The measuring process skipped only that on/off check, for both versions.

## Evidence

## Review triage

- codex r1: 10 findings
- codex r1 F1 [blocker] unreadable focus looked the same as no focus, so typing and Space did not ask => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F2 [blocker] a failed control name could still confirm absence => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F3 [blocker] the walk and its caller read the role separately, and resolve skipped roles on the path => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F4 [blocker] a failed parent read can be None without an error => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F5 a failed process id could place a window outside the capture => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F6 point could undo the result through OCR => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F7 other failed reads were not explained: Hyprland replies are now covered, layers and close shortcuts are excluded with their documented reasons => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F8 the listener could use a cached title => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F9 the connection had no time limit and the live check only used medians => fixed (plan/2026-12-23-172-unreadable-private.md)
- codex r1 F10 red tests could fail in their setup => fixed (plan/2026-12-23-172-unreadable-private.md)
