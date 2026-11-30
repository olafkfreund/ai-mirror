---
status: approved
issue: 102
intent: intent/2026-11-30-102-browser-reader.md
---

# Rendered text from a selected browser tab

## Design

Use an opt-in dedicated Chromium-compatible profile and a browser extension with temporary `activeTab` permission. The user explicitly selects and arms one tab with the extension action. The browser integration exposes a fixed plain-text read over a local native-messaging bridge tied to that dedicated session. The MCP tool accepts neither a remote debugging endpoint nor a tab selector supplied by the agent. Prefer a single armed tab at a time. Use fixture evidence to prove identity and visibility; refuse when selection, navigation, activation, window mapping, or browser-session ownership is ambiguous.

Return only bounded rendered text in the selected tab viewport. Exclude hidden or clipped text, editable values, privileged browser pages, and frames whose visibility cannot be established. Never export a DOM snapshot, storage, cookies, or a general script or browser-write interface. Check observation policy and matching grant before and after the read. Revalidate the browser document and tab identity immediately before returning. Treat content as untrusted. Existing Herdr reading stays on its current route.

[Chromium extension activeTab permission](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab)

## Alternatives rejected

Direct access to an existing browser profile would expose unrelated content. An agent-facing generic DevTools port or arbitrary script API would exceed the approved scope. OCR remains the fallback when visibility or identity cannot be established.

## Risks

Viewport and occlusion can be difficult to establish on dynamic pages. The first delivery supports only cases it can verify and documents omissions. The spec must be validated against a disposable Chromium profile before selecting the final bridge mechanism in the plan.

## Verification

In a disposable Chromium fixture, verify visible text, offscreen and hidden text refusal, excluded input values, reselecting a tab, navigation during a read, tab or window changes, missing or foreign grants, and the byte cap. Include a second unarmed tab and an unrelated profile to test the scope.
