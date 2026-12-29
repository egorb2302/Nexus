import assert from "node:assert/strict"
import { test } from "node:test"
import { setTimeout as delay } from "node:timers/promises"
import { RequestFailure } from "../src/api.ts"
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
