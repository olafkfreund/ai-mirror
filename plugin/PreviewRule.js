.pragma library

// Live-preview visibility rule (#150). Returns "live" only when the agent owns
// control, the preview is not hidden, no screencast is active, the target
// window is on an inactive workspace, the server vetted it as mask === "none"
// within the last 5 seconds, and its class and first 240 title chars still
// match. Otherwise returns "placeholder:<reason>" or "none" (never "live").
var TITLE_LIMIT = 240
var MAX_AGE_S = 5
var KNOWN_MASKS = ["private", "password", "unknown"]

function normalize(address) {
  if (typeof address !== "string") return ""
  var s = address.trim().toLowerCase()
  if (s.indexOf("0x") === 0) s = s.slice(2)
  if (!/^[0-9a-f]+$/.test(s)) return ""
  return "0x" + s
}

function _toplevelClass(toplevel) {
  if (typeof toplevel.class === "string") return toplevel.class
  if (toplevel.lastIpcObject && typeof toplevel.lastIpcObject.class === "string") {
    return toplevel.lastIpcObject.class
  }
  return null
}

function decide(state, now, hidden, screencasts, toplevel) {
  if (!state || typeof state !== "object" || state.owner !== "agent") return "none"
  if (hidden !== false) return "none"
  if (typeof screencasts !== "number" || !isFinite(screencasts) || screencasts !== 0) return "none"

  var preview = state.preview
  if (!preview || typeof preview !== "object") return "none"
  if (!toplevel || typeof toplevel !== "object") return "none"

  var pAddr = normalize(preview.address)
  var tAddr = normalize(toplevel.address)
  if (!pAddr || !tAddr || pAddr !== tAddr) return "none"

  if (!toplevel.workspace || typeof toplevel.workspace !== "object"
      || typeof toplevel.workspace.active !== "boolean") {
    return "placeholder:missing"
  }
  if (toplevel.workspace.active) return "none"

  if (typeof preview.mask !== "string" || !preview.mask) return "placeholder:missing"
  if (preview.mask !== "none") {
    if (KNOWN_MASKS.indexOf(preview.mask) >= 0) return "placeholder:" + preview.mask
    return "placeholder:unknown"
  }

  if (typeof now !== "number" || !isFinite(now)) return "placeholder:missing"
  if (typeof preview.vetted_at !== "number" || !isFinite(preview.vetted_at)) return "placeholder:missing"
  // A vetting time ahead of now (clock skew) must not keep a window live forever.
  var age = now - preview.vetted_at
  if (!(age < MAX_AGE_S && age > -1)) return "placeholder:stale"

  var tClass = _toplevelClass(toplevel)
  if (typeof preview.class !== "string" || tClass === null) return "placeholder:missing"
  if (tClass !== preview.class) return "placeholder:class"

  if (typeof preview.title !== "string" || typeof toplevel.title !== "string") return "placeholder:missing"
  if (toplevel.title.slice(0, TITLE_LIMIT) !== preview.title.slice(0, TITLE_LIMIT)) return "placeholder:title"

  return "live"
}
