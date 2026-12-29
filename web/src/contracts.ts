export type Position = { x: number; y: number }
export type Step = {
  id: string
  type: string
  version: number
  config: Record<string, string | number | bigint>
}
export type Link = { from: string; to: string }
export type Graph = { schemaVersion: number; nodes: Step[]; edges: Link[] }
export type Snapshot = { graph: Graph; layout: Record<string, Position> }
export type Workflow = { id: string; name: string; revision: number }
export type Draft = Workflow & Snapshot
export type Port = { name: string; data_type: string }
export type Property = { type: string; const?: string; exclusiveMinimum?: number }
export type NodeSpec = {
  type: string
  version: number
  trigger: boolean
  input_ports: Port[]
  output_ports: Port[]
  input_rule: "all" | "exactly_one"
  config_schema: {
    properties: Record<string, Property | { $ref: string }>
    $defs?: Record<string, Property>
  }
}
export type Catalog = { nodes: NodeSpec[]; max_nodes: number }
export type Source = { id: string; kind: string; revoked_at: string | null; error_code: string | null }
export type Problem = { code: string; message: string; retryable?: boolean; edge_index?: number; node_id?: string; path?: string }
export type Published = { id: string; number: number; draft_revision: number }
export type Validated = { valid: boolean; revision: number; order: string[] }
