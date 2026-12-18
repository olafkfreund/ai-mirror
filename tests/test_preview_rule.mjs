// Runs the shipped plugin/PreviewRule.js against all gating, privacy, freshness,
// title/class matching, missing-field, and address-normalisation cases.
import test from "node:test"
import assert from "node:assert/strict"
import vm from "node:vm"
import { readFileSync } from "node:fs"

const src = readFileSync(new URL("../plugin/PreviewRule.js", import.meta.url), "utf8")
  .replace(/^\.pragma library\s*$/m, "")
const ctx = vm.createContext({})
vm.runInContext(src, ctx)

const decide = vm.runInContext("decide", ctx)
const normalize = vm.runInContext("normalize", ctx)
const screencastDelta = vm.runInContext("screencastDelta", ctx)

const NOW = 1700000000

function baseState(previewOverrides = {}, stateOverrides = {}) {
  return {
    owner: "agent",
    preview: {
      address: "0x55a1b2c3d4e0",
      title: "Draft notes",
      class: "org.gnome.TextEditor",
      mask: "none",
      vetted_at: NOW - 1,
      ...previewOverrides,
    },
    ...stateOverrides,
  }
}

function baseToplevel(overrides = {}) {
  return {
    address: "55a1b2c3d4e0",
    title: "Draft notes",
    class: "org.gnome.TextEditor",
    workspace: { active: false },
    ...overrides,
  }
}

test("happy path returns live when every condition holds", () => {
  assert.equal(decide(baseState(), NOW, false, 0, baseToplevel()), "live")
})

test("accepts class from Quickshell HyprlandToplevel.lastIpcObject", () => {
  const tl = baseToplevel({ class: undefined, lastIpcObject: { class: "org.gnome.TextEditor" } })
  assert.equal(decide(baseState(), NOW, false, 0, tl), "live")
  const bad = baseToplevel({ class: undefined, lastIpcObject: { class: "firefox" } })
  assert.equal(decide(baseState(), NOW, false, 0, bad), "placeholder:class")
})

test("owner not agent returns none", () => {
  for (const owner of ["off", "pending", "handoff", "", null, undefined]) {
    assert.equal(
      decide(baseState({}, { owner }), NOW, false, 0, baseToplevel()),
      "none",
      String(owner),
    )
  }
})

test("hidden true returns none", () => {
  assert.equal(decide(baseState(), NOW, true, 0, baseToplevel()), "none")
})

test("screencasts above zero returns none", () => {
  for (const count of [1, 2, 10]) {
    assert.equal(decide(baseState(), NOW, false, count, baseToplevel()), "none", String(count))
  }
})

test("visible workspace returns none even if mask is private or stale", () => {
  const visible = baseToplevel({ workspace: { active: true } })
  assert.equal(decide(baseState(), NOW, false, 0, visible), "none")
  assert.equal(decide(baseState({ mask: "private" }), NOW, false, 0, visible), "none")
  assert.equal(decide(baseState({ vetted_at: NOW - 60 }), NOW, false, 0, visible), "none")
})

test("mask values private, password, unknown, and unrecognized return placeholder", () => {
  assert.equal(decide(baseState({ mask: "private" }), NOW, false, 0, baseToplevel()), "placeholder:private")
  assert.equal(decide(baseState({ mask: "password" }), NOW, false, 0, baseToplevel()), "placeholder:password")
  assert.equal(decide(baseState({ mask: "unknown" }), NOW, false, 0, baseToplevel()), "placeholder:unknown")
  assert.equal(decide(baseState({ mask: "other" }), NOW, false, 0, baseToplevel()), "placeholder:unknown")
})

test("stale vetted_at (>= 5 s) returns placeholder:stale, < 5 s returns live", () => {
  assert.equal(decide(baseState({ vetted_at: NOW - 4.999 }), NOW, false, 0, baseToplevel()), "live")
  assert.equal(decide(baseState({ vetted_at: NOW - 5 }), NOW, false, 0, baseToplevel()), "placeholder:stale")
  assert.equal(decide(baseState({ vetted_at: NOW - 12 }), NOW, false, 0, baseToplevel()), "placeholder:stale")
  // Clock skew: a vetting time in the future is not fresh.
  assert.equal(decide(baseState({ vetted_at: NOW + 60 }), NOW, false, 0, baseToplevel()), "placeholder:stale")
})

test("class mismatch returns placeholder:class", () => {
  assert.equal(
    decide(baseState(), NOW, false, 0, baseToplevel({ class: "firefox" })),
    "placeholder:class",
  )
})

test("title mismatch returns placeholder:title", () => {
  assert.equal(
    decide(baseState(), NOW, false, 0, baseToplevel({ title: "Different title" })),
    "placeholder:title",
  )
})

test("long titles are compared on their first 240 characters on both sides", () => {
  const prefix240 = "a".repeat(240)
  assert.equal(
    decide(
      baseState({ title: prefix240 }),
      NOW,
      false,
      0,
      baseToplevel({ title: prefix240 + " — trailing suffix" }),
    ),
    "live",
  )
  assert.equal(
    decide(
      baseState({ title: prefix240 + "X" }),
      NOW,
      false,
      0,
      baseToplevel({ title: prefix240 + "Y" }),
    ),
    "live",
  )
  const prefix239 = "a".repeat(239)
  assert.equal(
    decide(
      baseState({ title: prefix239 + "X" }),
      NOW,
      false,
      0,
      baseToplevel({ title: prefix239 + "Y" }),
    ),
    "placeholder:title",
  )
})

test("address mismatch returns none", () => {
  assert.equal(
    decide(baseState({ address: "0x55a1" }), NOW, false, 0, baseToplevel({ address: "0x9999" })),
    "none",
  )
})

test("missing or malformed fields never return live", () => {
  const cases = [
    ["null state", () => decide(null, NOW, false, 0, baseToplevel())],
    ["undefined state", () => decide(undefined, NOW, false, 0, baseToplevel())],
    ["missing preview", () => decide({ owner: "agent" }, NOW, false, 0, baseToplevel())],
    ["null preview", () => decide({ owner: "agent", preview: null }, NOW, false, 0, baseToplevel())],
    ["undefined hidden", () => decide(baseState(), NOW, undefined, 0, baseToplevel())],
    ["undefined screencasts", () => decide(baseState(), NOW, false, undefined, baseToplevel())],
    ["negative screencasts", () => decide(baseState(), NOW, false, -1, baseToplevel())],
    ["NaN screencasts", () => decide(baseState(), NOW, false, Number.NaN, baseToplevel())],
    ["null toplevel", () => decide(baseState(), NOW, false, 0, null)],
    ["missing preview.address", () => decide(baseState({ address: undefined }), NOW, false, 0, baseToplevel())],
    ["invalid preview.address", () => decide(baseState({ address: "not-hex" }), NOW, false, 0, baseToplevel())],
    ["missing toplevel.address", () => decide(baseState(), NOW, false, 0, baseToplevel({ address: undefined }))],
    ["missing toplevel.workspace", () => decide(baseState(), NOW, false, 0, baseToplevel({ workspace: null }))],
    ["missing workspace.active", () => decide(baseState(), NOW, false, 0, baseToplevel({ workspace: {} }))],
    ["missing preview.mask", () => decide(baseState({ mask: undefined }), NOW, false, 0, baseToplevel())],
    ["missing preview.vetted_at", () => decide(baseState({ vetted_at: undefined }), NOW, false, 0, baseToplevel())],
    ["NaN preview.vetted_at", () => decide(baseState({ vetted_at: Number.NaN }), NOW, false, 0, baseToplevel())],
    ["string preview.vetted_at", () => decide(baseState({ vetted_at: String(NOW) }), NOW, false, 0, baseToplevel())],
    ["missing now", () => decide(baseState(), undefined, false, 0, baseToplevel())],
    ["NaN now", () => decide(baseState(), Number.NaN, false, 0, baseToplevel())],
    ["missing preview.class", () => decide(baseState({ class: undefined }), NOW, false, 0, baseToplevel())],
    ["missing toplevel.class", () => decide(baseState(), NOW, false, 0, baseToplevel({ class: undefined }))],
    ["missing preview.title", () => decide(baseState({ title: undefined }), NOW, false, 0, baseToplevel())],
    ["missing toplevel.title", () => decide(baseState(), NOW, false, 0, baseToplevel({ title: undefined }))],
  ]

  for (const [label, run] of cases) {
    const result = run()
    assert.notEqual(result, "live", label)
    assert.ok(
      result === "none" || result.startsWith("placeholder:"),
      `${label}: unexpected result ${String(result)}`,
    )
  }
})

test("normalize handles prefixed, unprefixed, mixed-case, whitespace, and invalid address forms", () => {
  assert.equal(normalize("0x55a1b2c3d4e0"), "0x55a1b2c3d4e0")
  assert.equal(normalize("55a1b2c3d4e0"), "0x55a1b2c3d4e0")
  assert.equal(normalize("0X55A1B2C3D4E0"), "0x55a1b2c3d4e0")
  assert.equal(normalize("55A1B2C3D4E0"), "0x55a1b2c3d4e0")
  assert.equal(normalize("  0xAbCd  "), "0xabcd")
  assert.equal(normalize("  AbCd  "), "0xabcd")
  for (const bad of ["", "   ", "0x", "0X", "not-hex", "0x123g", null, undefined, 0x1234]) {
    assert.equal(normalize(bad), "", String(bad))
  }
})

test("decide matches addresses across prefixed and uppercase forms", () => {
  assert.equal(
    decide(baseState({ address: "0x55a1b2c3d4e0" }), NOW, false, 0, baseToplevel({ address: "55A1B2C3D4E0" })),
    "live",
  )
  assert.equal(
    decide(baseState({ address: "55a1b2c3d4e0" }), NOW, false, 0, baseToplevel({ address: "0X55A1B2C3D4E0" })),
    "live",
  )
})

test("every share but a window share counts as a screencast", () => {
  // Hyprland 0.57 names the type; older versions number it.
  assert.equal(screencastDelta("1,monitor"), 1)
  assert.equal(screencastDelta("0,monitor"), -1)
  assert.equal(screencastDelta("1,0"), 1)
  assert.equal(screencastDelta("0,0"), -1)
  // wf-recorder -o DP-3 on 0.57, measured; unknown types count too.
  assert.equal(screencastDelta("1,region"), 1)
  assert.equal(screencastDelta("0,region"), -1)
  assert.equal(screencastDelta("1,something-new"), 1)
  // The preview's own toplevel capture is a window share; it must not hide the preview.
  assert.equal(screencastDelta("1,window"), 0)
  assert.equal(screencastDelta("0,window"), 0)
  assert.equal(screencastDelta("1,1"), 0)
  assert.equal(screencastDelta(""), 0)
  assert.equal(screencastDelta(undefined), 0)
})
