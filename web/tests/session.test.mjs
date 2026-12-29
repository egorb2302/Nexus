import assert from "node:assert/strict"
import { test } from "node:test"
import { setTimeout as delay } from "node:timers/promises"
import { decode, encode, RequestFailure } from "../src/api.ts"
import { linkIssue } from "../src/graph.ts"
import { DraftSession } from "../src/session.ts"

const doc = x => ({
  graph: { schemaVersion: 1, nodes: [{ id: "start", type: "schedule", version: 1, config: {} }], edges: [] },
  layout: { start: { x, y: 0 } },
})

function server() {
  const calls = []
  return {
    calls,
    async save(identity, name, snapshot, key) {
      calls.push(["save", identity?.revision, snapshot.layout.start.x, key])
      return { id: "a", revision: (identity?.revision ?? 0) + 1, name, ...snapshot }
    },
    async validate({ revision }) {
      calls.push(["validate", revision])
      return { valid: true, revision, order: ["start"] }
    },
    async publish({ revision }, key) {
      calls.push(["publish", revision, key])
      return { number: 1, draft_revision: revision, id: "p" }
    },
  }
}

test("exact integer tokens survive JSON decoding, a layout edit and encoding", async () => {
  const api = server()
  const saved = { ...doc(1), id: "a", revision: 1, name: "A" }
  const json = '{"hours":9007199254740993}'
  saved.graph.nodes[0].config = decode(json)
  const session = new DraftSession("A", saved, api)
  session.edit({ ...session.read().doc, layout: doc(2).layout })
  assert.ok(await session.flush())
  assert.equal(encode(session.read().doc.graph.nodes[0].config), json)
})

test("refuse an unsafe config before it can enter history or a save", async () => {
  const api = server()
  const unsafe = doc(1)
  unsafe.graph.nodes[0] = {
    id: "waiting", type: "filter_waiting", version: 1, config: JSON.parse('{"hours":9007199254740993}'),
  }
  assert.throws(() => new DraftSession("A", { ...unsafe, id: "a", revision: 1 }, api), /waiting.hours/)
  const session = new DraftSession("A", doc(0), api)
  for (const hours of [Number.MAX_SAFE_INTEGER + 1, 0, 1.5, Infinity]) {
    unsafe.graph.nodes[0].config.hours = hours
    assert.throws(() => session.edit(unsafe), /waiting.hours/)
  }
  assert.equal(session.read().canUndo, false)
  assert.equal(session.read().dirty, false)
  assert.deepEqual(api.calls, [])
  unsafe.graph.nodes[0].config.hours = Number.MAX_SAFE_INTEGER
  session.edit(unsafe)
  assert.ok(await session.flush())
})

test("reject malformed port addresses before checking compatibility", () => {
  for (const address of ["start", ".out", "start.", "start.out.extra", "1.out", "a..b"]) {
    assert.match(linkIssue(doc(0).graph, { from: address, to: "other.in" }, {}), /port name/)
    assert.match(linkIssue(doc(0).graph, { from: "start.out", to: address }, {}), /port name/)
  }
})

test("no write on open, debounced edits, undo and redo are saved", async () => {
  const api = server()
  const session = new DraftSession("A", doc(0), api)
  assert.equal(api.calls.length, 0)
  session.edit(doc(1))
  session.edit(doc(2))
  assert.equal(api.calls.length, 0)
  await delay(700)
  assert.equal(api.calls.length, 1)
  assert.equal(api.calls[0][2], 2)
  session.undo()
  assert.equal(session.read().doc.layout.start.x, 1)
  await session.submit("validate")
  session.redo()
  await session.flush()
  assert.deepEqual(api.calls.map(call => call.slice(0, 3)), [
    ["save", undefined, 2], ["save", 1, 1], ["validate", 2], ["save", 2, 2],
  ])
  session.undo()
  session.edit(doc(4))
  assert.equal(session.read().canRedo, false)
  await session.flush()
})

test("publication waits for the edit that arrived during a write", async () => {
  const api = server()
  const first = Promise.withResolvers()
  const save = api.save
  api.save = async (...args) => {
    const result = await save(...args)
    if (!args[0]) await first.promise
    return result
  }
  const session = new DraftSession("A", doc(0), api)
  session.edit(doc(1))
  const pending = session.flush()
  session.edit(doc(2))
  const publish = session.submit("publish")
  session.edit(doc(3))
  assert.equal(api.calls.length, 1)
  first.resolve()
  await Promise.all([pending, publish])
  assert.deepEqual(api.calls.map(c => c.slice(0, 2)), [["save", undefined], ["save", 1], ["publish", 2]])
  assert.equal(api.calls[1][2], 2)
  assert.equal(session.read().dirty, false)
  assert.equal(session.read().result.kind, "published")
  await session.submit("publish")
  assert.equal(api.calls[2][2], api.calls[3][2])
})

test("unknown outcome replays the original body and key before newer edits", async () => {
  const api = server()
  const save = api.save
  api.save = async (...args) => {
    const result = await save(...args)
    if (api.calls.length === 1) throw new TypeError("lost reply")
    return result
  }
  const session = new DraftSession("A", doc(0), api)
  session.edit(doc(1))
  await session.submit("publish")
  assert.equal(session.read().dirty, true)
  assert.equal(api.calls.length, 1)
  session.edit(doc(2))
  await session.submit("validate")
  assert.deepEqual(api.calls[0], api.calls[1])
  assert.notEqual(api.calls[1][3], api.calls[2][3])
  assert.deepEqual(api.calls[2].slice(0, 3), ["save", 1, 2])
  assert.deepEqual(api.calls[3], ["validate", 2])
})

test("reopening after a lost publication receipt reuses its command key", async () => {
  const api = server()
  const publish = api.publish
  const saved = { ...doc(1), id: "a", revision: 1, name: "A" }
  api.publish = async (...args) => {
    await publish(...args)
    throw new TypeError("lost reply")
  }
  const first = new DraftSession("A", saved, api)
  await first.submit("publish")
  assert.equal(first.read().error.code, "unavailable")
  api.publish = publish
  const next = new DraftSession("A", saved, api)
  await next.submit("publish")
  assert.deepEqual(api.calls[0], api.calls[1])
  next.edit(doc(2))
  await next.submit("publish")
  assert.notEqual(api.calls[1][2], api.calls[3][2])
})

test("stale revision keeps the working copy and prevents automatic overwrite", async () => {
  const api = server()
  api.save = async () => {
    api.calls.push("conflict")
    throw new RequestFailure({ code: "stale_revision", message: "Reload" })
  }
  const session = new DraftSession("A", { ...doc(1), id: "a", revision: 1, name: "A" }, api)
  session.edit(doc(2))
  await session.submit("publish")
  session.edit(doc(3))
  await session.submit("validate")
  assert.equal(await session.flush(), false)
  assert.deepEqual(api.calls, ["conflict"])
  assert.equal(session.read().doc.layout.start.x, 3)
  assert.equal(session.read().error.code, "stale_revision")
})
