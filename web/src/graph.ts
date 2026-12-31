import type { Catalog, Graph, Link, NodeSpec, Position, Property, Snapshot, Source, Step } from "./contracts.ts"

export function specification(catalog: Catalog, step: Step) {
  return catalog.nodes.find(n => n.type === step.type && n.version === step.version)
}

export function sourcesFor(spec: Pick<NodeSpec, "type">, sources: Source[]) {
  return sources.filter(s => "read_" + s.kind === spec.type && !s.revoked_at && !s.error_code)
}

export function properties(spec: NodeSpec): [string, Property][] {
  const { properties, $defs } = spec.config_schema
  return Object.entries(properties).map(([field, rule]) => {
    if (!("$ref" in rule)) return [field, rule]
    const key = rule.$ref.split("#/$defs/")[1]
    if (!key || !$defs || !Object.hasOwn($defs, key)) throw new Error("Missing schema for " + field)
    return [field, $defs[key]]
  })
}

export function createStep(spec: NodeSpec, graph: Graph, sources: Source[]): Step {
  const defaults: Record<string, number> = { hours: 48, limit: 5, maxItems: 20, count: 1 }
  const config: Step["config"] = {}
  for (const [field, rule] of properties(spec)) {
    if (rule.const !== undefined) config[field] = rule.const
    else if (rule.type === "integer" && Object.hasOwn(defaults, field)) config[field] = defaults[field]
    else if (field === "sourceRef") {
      const first = sourcesFor(spec, sources)[0]
      if (!first) throw new Error("Connect a " + spec.type.slice(5) + " source first")
      config[field] = first.id
    } else throw new Error("Unsupported property " + field)
  }
  let id = spec.type
  for (let i = 2; graph.nodes.some(n => n.id === id); i++) id = spec.type + "_" + i
  return { id, type: spec.type, version: spec.version, config }
}

export function removeStep(doc: Snapshot, id: string): Snapshot {
  if (doc.graph.nodes.length <= 1) throw new Error("Keep at least one node in the draft")
  const layout = { ...doc.layout }
  delete layout[id]
  const nodes = doc.graph.nodes.filter(n => n.id !== id)
  const edges = doc.graph.edges.filter(e => !e.from.startsWith(id + ".") && !e.to.startsWith(id + "."))
  return { layout, graph: { ...doc.graph, nodes, edges } }
}

export function linkIssue(graph: Graph, link: Link, catalog: Catalog): string | undefined {
  const endpoint = /^[a-zA-Z][\w-]{0,63}\.[a-zA-Z][\w-]{0,63}$/u
  if (!endpoint.test(link.from) || !endpoint.test(link.to)) return "Use a node ID and a port name"
  const [from, output] = link.from.split(".")
  const [to, input] = link.to.split(".")
  const source = graph.nodes.find(n => n.id === from)
  const target = graph.nodes.find(n => n.id === to)
  if (!source || !target) return "Choose two existing nodes"
  const spec = specification(catalog, target)
  const left = specification(catalog, source)?.output_ports.find(p => p.name === output)
  const right = spec?.input_ports.find(p => p.name === input)
  if (!left || !right) return "Connect an output to an input"
  if (left.data_type !== right.data_type) {
    return link.to + " expects " + right.data_type + ", but " + link.from + " provides " + left.data_type
  }
  if (graph.edges.some(e => e.to === link.to)) return link.to + " is already connected"
  if (spec?.input_rule === "exactly_one" && graph.edges.some(e => e.to.startsWith(to + "."))) {
    return to + " accepts only one input"
  }
  const reachable = new Set([to])
  for (const node of reachable) {
    if (node === from) return "Connecting " + link.from + " to " + link.to + " would create a cycle"
    for (const e of graph.edges) {
      if (e.from.startsWith(node + ".")) reachable.add(e.to.split(".")[0])
    }
  }
}

export function positions(doc: Snapshot): Record<string, Position> {
  const positions = { ...doc.layout }
  const incoming = new Map<string, string[]>()
  for (const edge of doc.graph.edges) {
    const target = edge.to.split(".")[0]
    incoming.set(target, [...(incoming.get(target) ?? []), edge.from.split(".")[0]])
  }
  const depth = new Map<string, number>()
  for (let i = 0; i < doc.graph.nodes.length; i++) {
    for (const { id } of doc.graph.nodes) {
      if (depth.has(id)) continue
      const parents = incoming.get(id) ?? []
      if (parents.every(p => depth.has(p))) {
        depth.set(id, Math.max(0, ...parents.map(p => depth.get(p)! + 1)))
      }
    }
  }
  for (const [index, node] of doc.graph.nodes.entries()) {
    if (Object.hasOwn(positions, node.id)) continue
    const x = (depth.get(node.id) ?? index) * 218
    let y = node.type === "read_calendar" ? 236 : 0
    while (Object.values(positions).some(p => Math.abs(p.x - x) < 178 && Math.abs(p.y - y) < 100)) y += 132
    positions[node.id] = { x, y }
  }
  return positions
}
