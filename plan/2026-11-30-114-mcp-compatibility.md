---
status: draft
issue: 114
spec: spec/2026-11-30-114-mcp-compatibility.md
coders:
  1: "codex — implement revision-specific wire behavior"
  2: "codex — deliver cancellation without parallel desktop actions"
  3: "agy — pin an SDK fixture and document client evidence"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Serve legacy and modern MCP over stdio

Serve handshake revisions currently accepted through 2025-11-25 and the 2026-07-28 edition over stdio alone. Preserve per-process desktop grant identity and serialized desktop actions. Implement a usable request-cancellation path for #103. Verify two protocol modes with a pinned maintained SDK and document tested clients only.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Implement revision-specific wire behavior.** In mcp.py dispatch and handle (lines 299–336), add server/discover and modern request-version validation per the published 2026-07-28 spec. Keep the legacy initialize reply and tools methods, enforce the appropriate response/error metadata for each revision, and test unsupported or mixed editions. Keep newline JSON-RPC framing, isolate notifications, and preserve content and tool error results. Do not add HTTP or network listening. Keep desktop grant identity at the stdio process scope. Pin the normative revision in the test comments. Verify supported and rejected versions, initialization/discovery, invalid calls and tool schema listing via a fake stdio server runtime.
2. **Deliver cancellation without parallel desktop actions.** In mcp.py main and call_tool (lines 266 and 345), add an input reader that can receive cancellation and EOF while an action is waiting. Route matching notifications/cancelled by request ID and scope to in-flight work. Pass a cancellation signal to long waits that need it, including #103's capture. Keep normal tool execution in one ordered worker and stop queued tool work on disconnect. Bound buffered requests and line size without reducing supported clipboard payload size. A full queue cannot block reading an in-flight cancellation; reject excess requests with a bounded error or close cleanly and release the grant. Keep stdout writes serialized and existing kill handling effective. Verify arrival order, duplicate IDs, wrong-ID cancel, EOF, queue overflow, and cleanup.
3. **Pin an SDK fixture and document client evidence.** Add tests/test_mcp_stdio.py and a maintained SDK test fixture exercised over a real subprocess in legacy and modern modes. Use a private runtime and fake synthetic tool effects so no Wayland reads or writes occur. Cover initialization, discovery, tool listing, image and text content, semantic and protocol errors, notifications, cancellation, and clean stdout. Add the transport check to flake checks where it can run without network. Update README.md and docs/usage.md with the negotiated versions, tested SDK/client versions, and how legacy fallback behaves.

## Tests

Run the Python suite and nix flake check. Prove the pinned SDK can connect and make tool calls in both modes. Prove cancellation reaches a tool waiting with no incoming data on its capture pipe.

## Rollback

Revert the modern wire path and reader changes with their tests. The old handshake remains the fallback until the next verified release.

## References

[MCP 2026-07-28 revision](https://blog.modelcontextprotocol.io/posts/2026-07-28/) · [MCP TypeScript SDK migration](https://ts.sdk.modelcontextprotocol.io/v2/migration/support-2026-07-28)
