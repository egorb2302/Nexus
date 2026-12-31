import type { RunEvent } from "./contracts.ts"

export function readEvent(data: string): RunEvent | undefined {
  try {
    const event = JSON.parse(data)
    if (Number.isSafeInteger(event?.sequence) && event.sequence > 0
      && typeof event.kind === "string" && typeof event.status === "string"
      && (event.node_id === null || typeof event.node_id === "string")
      && (event.error_code === null || typeof event.error_code === "string")
      && typeof event.created_at === "string" && Array.isArray(event.warnings)
      && event.warnings.every((warning: unknown) => typeof warning === "string")) return event
  } catch {
    return undefined
  }
}

export function mergeEvent(events: RunEvent[], event: RunEvent) {
  if (events.some(previous => previous.sequence === event.sequence)) return events
  return [...events, event].sort((a, b) => a.sequence - b.sequence)
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined
}

export function sourceKey(value: unknown) {
  const ref = record(value)
  if (typeof ref?.source_id !== "string" || typeof ref.item_id !== "string" || typeof ref.revision !== "number") return
  return JSON.stringify([ref.source_id, ref.item_id, ref.revision])
}

export function outputSources(value: unknown) {
  const found = new Map<string, { label: string; ref: unknown }>()
  function collect(item: unknown) {
    if (Array.isArray(item)) {
      item.forEach(collect)
      return
    }
    const obj = record(item)
    if (!obj) return
    const ref = record(obj.source_ref)
    const key = sourceKey(ref)
    if (ref && key && !found.has(key)) {
      found.set(key, { label: typeof obj.title === "string" ? obj.title : String(ref.item_id), ref })
    }
    Object.values(obj).forEach(collect)
  }
  collect(value)
  return found
}

export function pinnedSources(snapshot: Record<string, unknown>) {
  const sources = new Map<string, unknown>()
  for (const list of [snapshot.notes, snapshot.meetings]) {
    if (!Array.isArray(list)) continue
    for (const item of list) {
      const key = sourceKey(record(item)?.source_ref)
      if (key) sources.set(key, item)
    }
  }
  return sources
}

export const isActive = (status: string) => ["queued", "running", "retry_wait", "waiting_approval"].includes(status)
