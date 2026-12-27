---
status: approved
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
  line with two booleans, `{found, complete}`. `complete` is false when `find`
  reports `truncated` or `content: false`. No node, name or note is printed:
  `find`'s notes can hold application names.
  > 2026-12-25 (#182): three booleans now: `{found, complete, withheld}`.
- **One child per poll,** started with `sys.executable` and the `PYTHONPATH`
  form used by `atspi_events._spawn`. stdin and stdout are pipes and stderr is
  `DEVNULL`, so nothing inherits the MCP stdout. The query is not in argv. The
  spawn calls `guard.check` on the innermost real call.
- **Parent.** `ask(value, budget, stopped)` spawns the child and waits in steps
  of at most 50 ms. When `stopped()` is true or the deadline passes it kills the
  child; every path reaps it.
- **`stopped`.** True when the cancel event is set or `watch.json` no longer
  holds this watch as `watching`. `watch.cancel()`, used by an MCP cancel and by
  `control off`, changes only the file.
- **Setup.** `watch.start` calls `a11y.ensure_enabled()` (`busctl`, not libatspi)
  on the main thread for an `element` watch, after validation, before the slot is
  taken, and only while observation is allowed. A failure is `start`'s error. On
  the watch thread it could outlast the deadline or race `release_bus`.
- **Results.** Found is `True`; a complete lookup without a match is `False`.
  With the deadline passed or `stopped()` true, the result is `False`. An
  incomplete lookup, a non-zero exit, or output that is not exactly two booleans otherwise raises
  `MirrorError('unavailable', ...)`. A failed child must never make an `absent`
  watch match: `wait.poll` drops a late or cancelled result, and `unavailable`
  is an exception, not a value.
  > 2026-12-25 (#182): the output must be exactly three booleans. A miss that left something private out never confirms
  > `absent`, and ends as `not_confirmed` with `withheld: true`.
- **Watch.** `wrap` in `watch._run` replaces the `element` probe, as it already
  does for `window_title`. The observation check runs before and after it.
  `wait.py` and foreground `wait --element` do not change.
  > 2026-12-25 (#182): `window_title` has no probe of its own in the watch any more, and `wait --element` reports `withheld` too.
- **Accepted cost.** About 0.25 s more per `element` poll, and an `element`
  watch shorter than about 0.3 s ends as `not_confirmed`.

Rejected: a timeout before each call (another thread can still change it), a
lock per walk (foreground requests would wait 1 to 3 s), and one long-lived
child (protocol and restart code for 0.23 s).

Out of scope: the unsafe defaults in `a11y._call` (#172).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 While an element watch runs, no accessibility call made for another request gets a timeout set by the watch | test_watch: an element watch whose probe finds a match ends as `confirmed`, the probe was called, and `a11y._atspi` and `a11y.find` in the server process were never called | pre-merge |
| O2 While another request walks the tree, no accessibility call made for the watch gets a timeout set by that request | the same test, and test_a11y_probe: the child calls find with the deadline from its request | pre-merge |
| O3 A walk ends no later after its deadline with a concurrent walk than it does alone | test_a11y_probe: a child that never answers is killed at the deadline and when stopped; step 4: the deadline overrun of a 0.3 s walk during a child walk is at most 100 ms more than alone | pre-merge |
| O4 A foreground accessibility request made during an element watch still answers within its own time limit | step 4: every a11y_find that overlaps a child walk is complete and within its 5 s limit, and their median time is at most 1.5 times the median alone | pre-merge |

## Steps

1. `src/ai_mirror/a11y_probe.py` (new) with `_spawn()`, `ask()` and `main()`,
   and `tests/test_a11y_probe.py` (new). Tests first. They use small stand-in
   children (`python -c`), never the real accessibility bus:
   - found, complete miss, incomplete, non-zero exit, garbage output, and valid
     JSON with a missing or wrongly typed flag give the results listed above;
   - a child that sleeps is killed at the deadline and within 0.5 s of `stopped`,
     and `returncode` is set afterwards;
   - `main()` passes `limit=1`, `enable=False` and the request's deadline to
     `find`, and a distinctive name in both a node and `note` is not in its output;
   - the real `_spawn` raises `guard.Blocked` in tests.
   → verify by `python3 -m unittest discover -s tests -p test_a11y_probe.py -v`
   Deps: none
   Traps: tests cannot reach the desktop (`guard.arm()` in `Base.setUp`);
   nothing inherits the MCP stdout; stdlib only.
   Skills: none
2. `src/ai_mirror/watch.py:87-89`: in `wrap`, for `element`, use
   `a11y_probe.ask(value, budget, stopped)`; in `start` (line 145), the setup
   call. `tests/test_watch.py`:
   - add the O1/O2 test and run it red after step 1 and before changing
     `watch.py`, so the red result names the old call path;
   - with a blocked stand-in child, a cancel through MCP, `control off`, and
     `stop_for_exit` each end with that child reaped, also when a new watch has
     taken the slot;
   - setup runs on the calling thread, its failure takes no slot, and it is not
     called for other predicates;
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
4. Live check on p620, read-only and under a minute. Record only counts, times
   and `truncated`. No control request, input or capture.
   - O4: start the checkout's MCP server on stdio. Time `a11y_find` for a name
     that does not exist (5 s limit), 8 times alone and then during a 30 s
     `element` watch until 8 samples overlap a running child (seen in `/proc`).
   - Cancel the watch; no child is left within 1 s.
   - O3: in one Python process, time `a11y.find` with a 0.3 s deadline, 8 times
     alone and 8 times while `a11y_probe.ask` runs on another thread.
   → verify by the O3 and O4 limits in "Done when"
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

- Step 2: `watch.start` also checks for a busy slot before the accessibility
  setup, so a refused start switches nothing on (Codex diff review F1). The check
  under the lock stays.

## Evidence

- 1: `python3 -m unittest discover -s tests -p test_a11y_probe.py` → OK, 8 tests
- 1 red: `python3 -m unittest discover -s tests -p test_a11y_probe.py` → FAILED (errors=2): a stuck child raised "Cannot send input after starting communication" on the second wait
- 2: `python3 -m unittest` over every tests/test_*.py, in four parallel groups → OK, 1236 tests
- 2 red: `python3 -m unittest tests.test_watch.Watch.test_the_element_watch_leaves_libatspi_to_the_main_thread` → FAILED: unavailable instead of confirmed, because the walk ran in the server
- 2: `nix flake check -L` on 2a3a163 → exit 0 (Ran 1236 tests, and the VM checks)
- 3: docs/usage.md
- 3: AGENTS.md
- 4: `live.py` on p620, a scratch script → 8 of 8 overlapping a11y_find complete, no probe child left after cancel, server exit 0
- O1: `python3 -m unittest tests.test_watch.Watch.test_the_element_watch_leaves_libatspi_to_the_main_thread` → OK
- O2: `python3 -m unittest discover -s tests -p test_a11y_probe.py` → OK, the child gets its own deadline
- O3: `live.py` on p620 → largest overrun of a 0.3 s walk 0.4 ms alone, 0.5 ms during a child walk (limit: 100 ms more)
- O4: `live.py` on p620 → median a11y_find 762 ms alone, 822 ms during child walks, ratio 1.08 (limit 1.5), slowest 862 ms

## Review triage

- codex r1: 5 findings
- codex r1 F1 [blocker] an MCP cancel or `control off` changes only the file, so the child could keep running => fixed (plan/2026-12-23-164-atspi-timeout.md)
- codex r1 F2 [blocker] accessibility setup on the watch thread can outlast the deadline and race server exit => fixed (plan/2026-12-23-164-atspi-timeout.md)
- codex r1 F3 [blocker] the child's `note` can hold application names => fixed (spec/2026-12-23-164-atspi-timeout.md)
- codex r1 F4 the O1 and O2 test could pass on the old code path => fixed (plan/2026-12-23-164-atspi-timeout.md)
- codex r1 F5 the O3 and O4 checks had no time limits => fixed (plan/2026-12-23-164-atspi-timeout.md)
- codex-diff r1: 2 findings
- codex-diff r1 F1 a busy `element` start switched accessibility on before it was refused => fixed (e0b6939)
- codex-diff r1 F2 a probe reply with extra fields was accepted, so an `absent` watch could match on it => fixed (e0b6939)
