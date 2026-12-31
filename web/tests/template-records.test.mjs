import assert from "node:assert/strict"
import test from "node:test"
import { initialPayload, standupItems } from "../src/approval-records.ts"
import { availableSources, bindingIssue, readTemplate } from "../src/template-records.ts"

test("validates the file envelope and keeps integer parameters exact", async () => {
  const parsed = await readTemplate(new Blob(['{"hours":9007199254740993}']))
  assert.equal(parsed.hours, 9007199254740993n)
  for (const value of ["f", "[]", "null", "0"]) {
    await assert.rejects(readTemplate(new Blob([value])), { message: "Choose a valid Nexus template JSON file" })
  }
  await assert.rejects(readTemplate(new Blob([" ".repeat(256 * 1024 + 1)])), /256 KB/)
})

test("requires local bindings for a connected template and filters by source kind and access", () => {
  const notes = { id: "n2", kind: "notes", required: false }
  const calendar = { id: "n3", kind: "calendar", required: false }
  assert.equal(bindingIssue([notes, calendar], {}), "")
  assert.match(bindingIssue([notes, calendar], { n2: "a" }), /each slot/)
  assert.equal(bindingIssue([notes, calendar], { n2: "a", n3: "b" }), "")
  assert.match(bindingIssue([{ ...notes, required: true }], {}), /required/)
  const source = { id: "a", kind: "notes", revoked_at: null, error_code: null }
  assert.deepEqual(availableSources([source, { ...source, revoked_at: "today" },
    { ...source, error_code: "unavailable" }, { ...source, kind: "calendar" }], notes), [source])
})

test("recognizes Standup by edge and groups facts for a separate team proposal", () => {
  const graph = {
    nodes: [{ id: "n9", type: "standup" }, { id: "n4", type: "inbox" }, { id: "n3", type: "inbox" }],
    edges: [{ from: "n9.brief", to: "n4.item" }],
  }
  assert.deepEqual([...standupItems(graph)], ["n4"])
  const proposal = initialPayload({ brief: {
    as_of: "2026-01-06T09:00:00Z", events: [{ title: "Personal event" }],
    tasks: [{ status: "done", title: "First" }, { status: "open", title: "Second" }],
  } }, true)
  assert.deepEqual(proposal, {
    recipient: "team@example.test",
    text: "Standup · 2026-01-06\n\nDone\n• First\n\nBlockers\nNone recorded\n\nPlans\n• Second",
  })
})

test("dates Standup by the local trigger day with a UTC fallback", () => {
  const brief = { brief: { as_of: "2026-01-05T16:30:00Z", tasks: [], events: [] } }
  assert.equal(initialPayload(brief, true, "2026-01-06").text.split("\n")[0], "Standup · 2026-01-06")
  assert.equal(initialPayload(brief, true).text.split("\n")[0], "Standup · 2026-01-05")
  assert.equal(initialPayload(brief, false, "2026-01-06").text.split("\n")[0], "Daily briefing · 2026-01-05")
})
