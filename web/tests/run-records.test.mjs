import assert from "node:assert/strict"
import test from "node:test"
import { mergeEvent, outputSources, pinnedSources, readEvent, sourceKey } from "../src/run-records.ts"

const event = sequence => ({
  sequence, kind: "step", status: "succeeded", node_id: "notes",
  error_code: null, warnings: [], created_at: "2026-01-05T09:00:00Z",
})

test("replayed SSE records do not add duplicates and late records remain in sequence", () => {
  const first = mergeEvent([], readEvent(JSON.stringify(event(1))))
  const afterReconnect = mergeEvent(first, readEvent(JSON.stringify(event(3))))
  assert.equal(mergeEvent(afterReconnect, readEvent(JSON.stringify(event(1)))), afterReconnect)
  assert.deepEqual(mergeEvent(afterReconnect, event(2)).map(record => record.sequence), [1, 2, 3])
  assert.equal(readEvent("offline"), undefined)
  assert.equal(readEvent(JSON.stringify({ ...event(2), warnings: [{}] })), undefined)
})

test("step evidence only matches the exact source, item and revision", () => {
  const source_ref = { source_id: "notes", item_id: "entry", revision: 1 }
  const note = { source_ref, text: "Pinned note" }
  const task = { source_ref, title: "Derived task" }
  const sources = outputSources({ tasks: [task, task] })
  const snapshot = pinnedSources({ notes: [note] })
  assert.equal(sources.size, 1)
  assert.equal(sources.get(sourceKey(source_ref)).label, task.title)
  assert.equal(snapshot.get(sourceKey(source_ref)), note)
  assert.equal(snapshot.get(sourceKey({ ...source_ref, revision: 2 })), undefined)
})
