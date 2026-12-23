---
status: draft
issue: 164
spec: spec/2026-12-23-164-atspi-timeout.md
# coders: none. The steps are sequential and short, so the manager does them.
tiers:
  1: "heavy — concurrency: a child process with a deadline, a cancel and a kill path"
  2: "heavy — concurrency: moves the watch thread off libatspi; observation gate and absent semantics must hold"
  3: "light — documentation only"
  4: "standard — read-only live check on p620; the check is counts and times"
reviewers:
  - codex        # plan review (agent-team default; steps 1 and 2 are heavy)
  - codex-diff   # diff review by a provider other than the implementer (Claude)
files:
  - intent/2026-12-23-164-atspi-timeout.md
  - spec/2026-12-23-164-atspi-timeout.md
  - plan/2026-12-23-164-atspi-timeout.md
  - src/ai_mirror/a11y_probe.py      # new
  - src/ai_mirror/watch.py
  - tests/test_a11y_probe.py         # new
  - tests/test_watch.py
  - docs/usage.md
  - AGENTS.md
dependencies: []
---

# Plan: concurrent accessibility walks must not change each other's timeout

libatspi has one timeout and other unlocked global state per process. An
`element` watch (#145) uses it from the watch thread while the MCP main thread
may be using it too. The watch's lookup moves to a child process, so in the
server only the main thread uses libatspi.

Approved decisions carried from the spec:

- **Child.** `python -m ai_mirror.a11y_probe` reads one JSON request on stdin:
  `{role?, name?, app?, deadline}`, with `deadline` an absolute
  `time.monotonic()` value (one clock for all processes on Linux). It calls
  `a11y.find(..., limit=1, enable=False, deadline=...)` and prints one JSON
  line: `{found, truncated, content, note}`. It never prints a node, name or
  text from the screen. `note` is `find`'s own text about why it is incomplete.
- **One child per poll,** started with `sys.executable` and the `PYTHONPATH`
  form used by `atspi_events._spawn`. stdin and stdout are pipes and stderr is
  `DEVNULL`, so nothing inherits the MCP stdout. The query is not in argv. The
  spawn calls `guard.check` on the innermost real call.
- **Parent.** `ask(value, budget, cancel)` calls `a11y.ensure_enabled()`
  (`busctl`, not libatspi), spawns the child and waits in steps of at most
  50 ms. On cancel or deadline it kills the child; every path reaps it.
- **Results.** Found is `True`; a complete lookup without a match is `False`.
  With the deadline passed or the cancel set, the result is `False`. An
  incomplete lookup, a non-zero exit or unreadable output otherwise raises
  `MirrorError('unavailable', ...)`. A failed child must never make an `absent`
  watch match: `wait.poll` drops a late or cancelled result, and `unavailable`
  is an exception, not a value.
- **Watch.** `wrap` in `watch._run` replaces the `element` probe, as it already
  does for `window_title`. The observation check runs before and after it.
  `wait.py` and foreground `wait --element` do not change.
- **Accepted cost.** About 0.25 s more per `element` poll, and an `element`
  watch shorter than about 0.3 s ends as `not_confirmed`.

Rejected: a timeout before each call (another thread can still change it), a
lock per walk (foreground requests would wait 1 to 3 s), and one long-lived
child (protocol and restart code for 0.23 s).

Out of scope: the unsafe defaults in `a11y._call` (#172).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 While an element watch runs, no accessibility call made for another request gets a timeout set by the watch | test_watch: an element watch ends with a result while `a11y._atspi` and `a11y.find` in the server process raise | pre-merge |
| O2 While another request walks the tree, no accessibility call made for the watch gets a timeout set by that request | the same test, and test_a11y_probe: the child calls find with the deadline from its request | pre-merge |
| O3 A walk ends no later after its deadline with a concurrent walk than it does alone | test_a11y_probe: a child that never answers is killed at the deadline and on cancel; step 4: foreground walk times during a watch | pre-merge |
| O4 A foreground accessibility request made during an element watch still answers within its own time limit | step 4: every a11y_find during the watch finishes without `truncated` | pre-merge |

## Steps

1. `src/ai_mirror/a11y_probe.py` (new) with `_spawn()`, `ask()` and `main()`,
   and `tests/test_a11y_probe.py` (new). Tests first. They use small stand-in
   children (`python -c`), never the real accessibility bus:
   - found, complete miss, incomplete (`truncated`, or `content` false), non-zero
     exit and garbage output give the results listed above;
   - a child that sleeps is killed at the deadline and within 0.5 s of a cancel,
     and `returncode` is set afterwards;
   - `main()` passes `limit=1`, `enable=False` and the request's deadline to
     `find`, and its output holds no node data;
   - the real `_spawn` raises `guard.Blocked` in tests.
   → verify by `python3 -m unittest discover -s tests -p test_a11y_probe.py -v`
   Deps: none
   Traps: tests cannot reach the desktop (`guard.arm()` in `Base.setUp`);
   nothing inherits the MCP stdout; stdlib only.
   Skills: none
2. `src/ai_mirror/watch.py:87-89`: in `wrap`, for `element`, use
   `a11y_probe.ask(value, budget, cancel)`. `tests/test_watch.py`:
   - add the O1/O2 test and run it red on the current code first;
   - `Watch.setUp` stubs `a11y_probe.ask` in place of `a11y.find` (line 52);
   - `test_observation_denied_inside_the_element_probe` (line 262): `wait`'s own
     inner check no longer runs. The check after the probe must still give
     `observation_denied`, now with the probe called once and its result dropped;
   - an `absent` element watch with a failing child ends as `unavailable`.
   → verify by `python3 -m unittest discover -s tests -p 'test_wa*.py' -v`,
   then the full suite and `nix flake check`
   Deps: 1
   Traps: revocation and the observation gate must not weaken.
   Skills: none
3. `docs/usage.md` (watch section) and the `AGENTS.md` code map: the child
   process, the accepted cost, and the rule that only the main thread of the
   server uses libatspi. → verify by reading the diff
   Deps: 2
   Traps: `CLAUDE.md` is a symlink to `AGENTS.md`; edit `AGENTS.md`.
   Skills: none
4. Live check on p620, read-only and under a minute. Start the checkout's MCP
   server on stdio, start one 30 s `element` watch for a name that does not
   exist, and call `a11y_find` repeatedly before and during it. Record only
   counts, times and `truncated`. Then cancel the watch and confirm that no
   child is left. No control request, input or capture.
   → verify by no `truncated` reply and similar times before and during
   Deps: 2
   Traps: uses the one watch slot and shows the "watching" chip meanwhile; do
   not start if `watch status` says one is running.
   Skills: none

## Post-merge

1. None required. Hosts get the change at their next ai-mirror update.

## Tests

- `python3 -m unittest discover -s tests -v` → OK
- `nix flake check` → exit 0

Independent test groups run in parallel to keep the wait short.

## Rollback

Revert the PR. No state, schema or configuration changes.

## Deviations

None yet.

## Evidence

None yet.

## Review triage

None yet.
