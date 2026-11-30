---
status: approved
issue: 114
intent: intent/2026-11-30-114-mcp-compatibility.md
---

# Legacy and 2026 MCP protocol support over stdio

## Design

Keep the current stdio implementation and add the narrow protocol changes needed to serve both handshake clients and the 2026-07-28 edition. Handle discovery and modern request metadata, enforce the advertised revision and response rules, and retain legacy initialize and tool behavior. Use the pinned official specification and cross-check with a maintained SDK in tests. Do not add transports or enable network listening. Preserve one server process identity per stdio connection for desktop grants, independent of the MCP wire edition.

Add an isolated subprocess fixture that communicates with actual newline-delimited JSON-RPC. Test at least one maintained SDK in legacy and modern modes. Document client configurations, including which named clients were actually exercised and how to use fallback. Coordinate cancellation behavior with #103 so long-running capture can process a cancellation without changing the execution order of desktop actions.

[MCP 2026-07-28 specification announcement](https://blog.modelcontextprotocol.io/posts/2026-07-28/) · [Official SDK negotiation](https://ts.sdk.modelcontextprotocol.io/v2/protocol-versions)

## Alternatives rejected

An advertised version bump without implementing the corresponding lifecycle would mislead clients. A runtime SDK migration changes more than these transport tests require. Use one if the narrow implementation fails conformance or starts duplicating substantial SDK code.

## Risks

Some clients use legacy fallback or different image handling. Test these at the protocol boundary. Keep process-level grant ownership tied to the connection despite the modern wire protocol's stateless model.

## Verification

Verify discovery, legacy initialize, supported and rejected versions, tool listing, valid and invalid calls, notifications, cancellation where applicable, and mixed text/image content. Assert stdout remains exclusively protocol traffic. Use synthetic content and temporary runtime directories.
