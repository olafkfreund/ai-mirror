---
status: approved
issue: 120
intent: intent/2026-11-30-120-grant-lifecycle.md
---

# Reliable desktop grant lifecycle

## Design

Put grant validation and state transitions in `src/ai_mirror/control.py`. For mutations, check owner, current generation, and the existing server PID plus process start identity. Allow the CLI to act on explicit CLI-owned grants. Treat old state without a bound holder as inactive and ask again. Re-read under the control lock before changing state or refreshing activity. Check authority again at the last practical point before each side effect, including input after target lookup, AT-SPI writes, process launch, clipboard writes, and window dispatch.

Use one conditional revocation transition for manual stop, idle expiry, a dead holder, and session loss. Publish the new generation and signal the relevant helpers before accessibility cleanup or audit can delay release. Human stop remains unconditional. If cleanup can overlap a new request, preserve and serialize responsibility for the saved accessibility settings. Keep state on disk for CLI and shell coordination. Use a monotonic inactivity deadline for live grants. Drive expiry independently of tool traffic and make status report the same effective state.

Build and land this issue before #115 and #103. The implementation plan must identify how both MCP and CLI handoffs release any live helper, including across activity immediately before expiry.

## Alternatives rejected

A read-only expiry check leaves holds alive when a client stops sending calls. Separate owner predicates in each tool let behavior diverge. A daemon redesign is unnecessary unless a focused plan proves the existing process boundaries cannot support prompt release.

## Risks

Human stop must win over delayed activity updates. A delayed exit must not end a later grant. Signal handling, cleanup ordering, and CLI workflows need explicit regression coverage. Already-dispatched app effects may complete after stop.

## Verification

Use deterministic concurrency tests with controlled interleavings. Check that a second MCP server is refused, that CLI-owned input still works, and that expiry and process exit each release held input. Fault-inject cleanup delays or errors. Run the isolated compositor test from #117 when available.
