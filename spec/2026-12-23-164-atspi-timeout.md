---
status: approved
issue: 164
intent: intent/2026-12-23-164-atspi-timeout.md
---

# Spec: concurrent accessibility walks must not change each other's timeout

## Findings

Measured on 2026-12-23 on the owner's desktop: 662 nodes, a lookup that matches
nothing, at-spi2-core 2.60.6.

| Setup | Time per walk | Finished |
|---|---|---|
| One walk alone | 0.75 to 1.7 s (1.8 to 3.0 s in an earlier, colder run) | all |
| Two threads, one process | stopped at the 5 s limit | 0 of 8 |
| Two processes | 0.9 to 1.4 s | 24 of 24 |

- **libatspi is not safe to call from two threads.** Its source has no locks
  around its global state: the table of live objects, the queue of deferred
  messages and the timeout (`atspi-misc.c:189-192`, `:937`). The 20 s test did
  not crash, but nothing in the library prevents it.
- **A late call can be later than the issue says.** The restore sets a startup
  timeout of 15 s as well as the 800 ms. For an application libatspi has known
  for less than 15 s, `set_timeout` in `atspi-misc.c` uses what is left of the
  15 s. A restore that lands during another walk can therefore allow one native
  call of up to 15 s.
- **The too-short case is not reproduced.** With a 1 ms timeout, 150 uncached
  reads all succeeded, because every application answered within about 1 ms. It
  needs an application that is slow at that moment.

## Design

The `element` watch does its lookup in a child process. After that, only the MCP
main thread uses libatspi in the server process.

1. **New module `src/ai_mirror/a11y_probe.py`.** Run as
   `python -m ai_mirror.a11y_probe`, it reads one JSON request from stdin (role,
   name, app and an absolute monotonic deadline), calls
   `a11y.find(..., limit=1, enable=False)` and prints one JSON line with two
   booleans, `found` and `complete`. It returns no node and no note (`find`'s
   notes can hold application names), so no text from the screen leaves it.
   > 2026-12-25 (#182): three booleans now: `found`, `complete` and `withheld`.
2. **`watch.py` replaces the probe for `element`** in `wrap`, as it already does
   for `window_title`. `wait.py` and foreground `wait --element` do not change.
   > 2026-12-25 (#182): `window_title` has no probe of its own in the watch any more, and `wait --element` reports `withheld` too.
3. **One child per poll.** It is killed when the watch is cancelled or the
   deadline passes, even inside a native call. Every 50 ms the parent checks the
   cancel event and whether `watch.json` still holds this watch, because an MCP
   cancel and `control off` only change the file. It always reaps the child.
4. **`watch.start` turns accessibility on** for an `element` watch with
   `a11y.ensure_enabled()`, on the main thread. It uses `busctl` and not
   libatspi, and can wait on a lock and several 5 s calls. On the watch thread
   that could outlast the deadline or race `release_bus` at server exit.
5. **Results keep their meaning.** Found is true; a complete lookup without a
   match is false. An incomplete lookup, a crash or unreadable output is
   `unavailable`, unless the deadline passed or the watch was cancelled. An
   `absent` watch must never match because its child failed.
   > 2026-12-25 (#182): a lookup without a match that left something private out is neither: the watch goes on, never
   > confirms `absent`, and ends as `not_confirmed` with `withheld: true`.
6. **Existing rules stay.** The observation policy is checked before and after
   each probe. The child inherits the environment, takes its request on stdin so
   the query is not in the process list, and never inherits the MCP stdout. The
   spawn goes through `guard.check`.

Cost: starting the child takes about 0.23 s per poll, on top of a walk that
already uses about 0.5 s of CPU. A watch polls with a 1 s pause, so matches are
seen about 0.25 s later than today. This applies only to `element` watches.

## Alternatives rejected

- **Set the timeout before each native call.** The other thread can change it
  between the set and the call, and the library is still used from two threads.
- **A lock around each walk.** A foreground lookup or a screenshot mask would
  wait for the watch's walk, 1 to 3 s here, which breaks O4. Python can also
  release accessibility objects outside the lock.
- **One long-lived child per watch.** Saves the 0.23 s, but needs a request
  protocol, restart handling and a way to interrupt a stuck call. Worth
  revisiting if the cost matters.
- **Run probes on the main thread.** A watch would stall every other tool call.

## Risks

- An `element` watch shorter than about 0.3 s cannot finish a lookup and ends as
  `not_confirmed`.
- If the server is killed outright, a running child finishes its one read-only
  lookup and then exits.
- A failed start of the child ends the watch as `unavailable`, as a failed
  lookup does now.
- No host-specific risk. Hosts get this at their next ai-mirror update.

Out of scope: the unsafe defaults in `_call` (#172).

## Verification

- O1: a unit test runs an `element` watch with `a11y._atspi` replaced by a
  function that fails the test if the server process calls it. It fails on the
  current code.
- O2: the same test, because the watch's calls happen in another process with its
  own timeout. A second test checks that the child gets its own deadline.
- O3: unit tests with a child that never answers: the watch ends at its deadline
  and on cancel, and the child is reaped. Live, foreground lookups during a watch
  stay within their limit.
- O4: live on p620, read-only: repeated `a11y_find` calls while an `element`
  watch runs all finish without `truncated`, at about the time they take alone.
- Unit tests also cover point 5, including `absent` with a failed child.
- The full unit suite and `nix flake check` pass.
