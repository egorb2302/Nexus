import assert from "node:assert/strict"
import { setTimeout as delay } from "node:timers/promises"
import { api } from "../src/api.ts"
import { createStep, linkIssue, positions, removeStep, specification } from "../src/graph.ts"
import { DraftSession } from "../src/session.ts"
import daily from "../../examples/daily.json" with { type: "json" }

const port = process.env.NEXUS_TEST_PORT
assert.ok(port && /^\d+$/.test(port), "Run uv run --locked python scripts/check_editor.py")
const local = globalThis.fetch
globalThis.fetch = (path, options) => local(new URL(path, "http://127.0.0.1:" + port), options)
const catalog = await api.catalog()
const sources = await api.sources()
for (const node of daily.nodes) {
  const spec = specification(catalog, node)
  const step = createStep(spec, daily, sources)
  assert.deepEqual(step.config, node.config)
  assert.ok(!daily.nodes.some(n => n.id === step.id))
}
const connected = catalog.nodes.find(n => n.type === "read_notes" && n.version === 3)
assert.throws(() => createStep(connected, daily, []), /Connect/)
const source = { kind: "notes", id: crypto.randomUUID(), revoked_at: null, error_code: null }
assert.deepEqual(createStep(connected, daily, [source]).config, { sourceRef: source.id })
assert.throws(() => createStep(connected, daily, [{ ...source, revoked_at: "yesterday" }]), /Connect/)
const example = { graph: daily, layout: positions({ graph: daily, layout: {} }) }
const removed = removeStep(example, "waiting")
assert.equal(removed.graph.edges.length, 7)
assert.equal(removed.layout.waiting, undefined)
for (const edge of daily.edges) {
  const graph = { ...daily, edges: daily.edges.filter(e => e !== edge) }
  assert.equal(linkIssue(graph, edge, catalog), undefined)
  assert.match(linkIssue(daily, edge, catalog), /already connected/)
}
const broken = { from: "calendar.events", to: "waiting.tasks" }
assert.match(linkIssue(daily, broken, catalog), /TaskList.*EventList/)
assert.match(linkIssue({ ...daily, edges: [] }, { from: "waiting.tasks", to: "waiting.tasks" }, catalog), /cycle/)
const session = new DraftSession("N10 round trip", example)
session.edit(removed)
await session.flush()
const id = session.read().identity.id
assert.deepEqual((await api.draft(id)).graph, removed.graph)
session.undo()
await session.submit("validate")
assert.equal(session.read().result.kind, "valid")
const second = new DraftSession("N10 round trip", await api.draft(id))
const updated = {
  layout: { ...example.layout, waiting: { x: 550.75, y: -15 } },
  graph: {
    ...daily,
    nodes: daily.nodes.map(n => n.id === "waiting" ? { ...n, config: { hours: 72 } } : n),
  },
}
session.edit(updated)
await delay(600)
for (let i = 0; i < 50 && session.read().dirty; i++) await delay(100)
assert.equal(session.read().dirty, false)
const reopened = await api.draft(id)
assert.deepEqual(reopened.layout, updated.layout)
assert.deepEqual(reopened.graph, updated.graph)
await second.submit("validate")
assert.equal(second.read().error.code, "stale_revision")
await session.submit("publish")
assert.equal(session.read().result.kind, "published")
const item = (await api.workflows()).find(w => w.id === id)
const retry = new DraftSession(item.name, reopened)
await retry.submit("publish")
assert.deepEqual(retry.read().result, session.read().result)
assert.equal((await api.workflows()).find(w => w.id === id).published_id, item.published_id)
const version = await (await fetch("/api/v1/versions/" + item.published_id)).json()
assert.deepEqual(version.graph, updated.graph)
assert.deepEqual(version.layout, updated.layout)
assert.equal(version.draft_revision, reopened.revision)
console.log("Restored and published", id, reopened.revision, item.published_id)
const exact = 9007199254740993n
const precise = new DraftSession(item.name, reopened)
precise.edit({
  ...updated,
  graph: {
    ...updated.graph,
    nodes: updated.graph.nodes.map(n => n.id === "waiting" ? { ...n, config: { hours: exact } } : n),
  },
})
assert.ok(await precise.flush())
const moved = new DraftSession(item.name, await api.draft(id))
moved.edit({ ...moved.read().doc, layout: example.layout })
assert.ok(await moved.flush())
const restored = await api.draft(id)
assert.equal(restored.graph.nodes.find(n => n.id === "waiting").config.hours, exact)
moved.edit(updated)
assert.ok(await moved.flush())
assert.deepEqual((await api.draft(id)).graph, updated.graph)
