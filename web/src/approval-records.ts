import type { ApprovalPayload, Graph, InboxBrief, Run } from "./contracts.ts"

export function isSampleInboxRun(run: Run) {
  const model = run.snapshot.model as { provider?: string } | undefined
  return run.mode === "local" && !run.dry_run && model?.provider === "recorded" &&
    ["synthetic-2026-W02-v1", "synthetic-weekly-v1"].includes(String(run.snapshot.dataset))
}

export function standupItems(graph: Graph) {
  const steps = new Set(graph.nodes.filter(node => node.type === "standup").map(node => node.id))
  const inbox = new Set(graph.nodes.filter(node => node.type === "inbox").map(node => node.id))
  return new Set(graph.edges.flatMap(edge => {
    const [target, port] = edge.to.split(".")
    return port === "item" && inbox.has(target) && steps.has(edge.from.split(".")[0]) ? [target] : []
  }))
}

export function initialPayload(brief: InboxBrief, standup = false, localDay?: string): ApprovalPayload {
  const { tasks, events, as_of } = brief.brief
  if (standup) {
    const groups = [["Done", "done"], ["Blockers", "waiting"], ["Plans", "open"]] as const
    const blocks = groups.map(([title, status]) => {
      const entries = tasks.filter(task => task.status === status).map(task => "• " + task.title)
      return [title, ...(entries.length ? entries : ["None recorded"])].join("\n")
    })
    const day = localDay ?? new Date(as_of).toISOString().slice(0, 10)
    return { recipient: "team@example.test", text: ["Standup · " + day, ...blocks].join("\n\n") }
  }
  const sections = [
    "Daily briefing · " + as_of.slice(0, 10),
    brief.narrative,
    tasks.length ? ["Tasks", ...tasks.map(task => "• " + task.title)].join("\n") : null,
    events.length ? ["Calendar", ...events.map(event => "• " + event.title)].join("\n") : null,
  ]
  return { recipient: "owner@example.test", text: sections.filter(Boolean).join("\n\n") }
}

export function showWhitespace(value: string) {
  return Array.from(value, char => {
    if (char === " ") return "␠"
    if (char === "\n") return "↵\n"
    if (char === "\r") return "␍"
    if (char === "\t") return "⇥"
    if (/[\p{C}\p{M}\p{Z}\p{Default_Ignorable_Code_Point}\u2800␠↵␍⇥]/u.test(char)) {
      return "\\u{" + char.codePointAt(0)!.toString(16).toUpperCase() + "}"
    }
    return char === "\\" ? "\\\\" : char
  }).join("")
}

type Match = { x: number; y: number; count: number; previous?: Match }
type Path = { x: number; tail?: Match }

export function changeRange(before: string, after: string) {
  const left = Array.from(before)
  const right = Array.from(after)
  const paths = new Map<number, Path>([[1, { x: 0 }]])
  for (let distance = 0; distance <= 256; distance++) {
    for (let k = -distance; k <= distance; k += 2) {
      const down = paths.get(k + 1)
      const across = paths.get(k - 1)
      const insert = k === -distance || (k !== distance && down!.x > across!.x)
      const base = insert ? down! : across!
      const x = base.x + (insert ? 0 : 1)
      const y = x - k
      let count = 0
      while (x + count < left.length && left[x + count] === right[y + count]) count++
      const tail = count ? { x, y, count, previous: base.tail } : base.tail
      if (x + count === left.length && y + count === right.length) {
        const matches: Match[] = []
        for (let item = tail; item; item = item.previous) matches.unshift(item)
        const split = (text: string[], axis: "x" | "y") => {
          const parts = [""]
          let cursor = 0
          for (const match of matches) {
            const start = match[axis]
            const end = start + match.count
            if (start > cursor) parts.push(text.slice(cursor, start).join(""), "")
            parts[parts.length - 1] += text.slice(start, end).join("")
            cursor = end
          }
          if (cursor < text.length) parts.push(text.slice(cursor).join(""), "")
          return parts
        }
        return [split(left, "x"), split(right, "y")]
      }
      paths.set(k, { x: x + count, tail })
    }
  }
  return undefined
}
