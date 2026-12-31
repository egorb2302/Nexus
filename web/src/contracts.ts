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
export type TemplateSlot = { id: string; kind: "notes" | "calendar"; required: boolean }
export type WorkflowTemplate = Snapshot & { version: number; slots: TemplateSlot[] }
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

export type RunReceipt = {
  run_id: string
  workflow_version_id: string
  status: string
  mode: string
  input_digest: string
  created_at: string
}
export type Run = RunReceipt & {
  number: number
  dispatch: string
  dry_run: boolean
  replay_of: string | null
  error_code: string | null
  warnings: string[]
  graph: Graph
  snapshot: Record<string, unknown>
}
export type RunEvent = {
  sequence: number
  kind: string
  status: string
  node_id: string | null
  error_code: string | null
  warnings: string[]
  created_at: string
}
export type RunStep = {
  ordinal: number
  node_id: string
  status: string
  input_digest: string
  port: string | null
  output_ref: string | null
  output: unknown
  warnings: string[]
  error_code: string | null
  created_at: string
  narrative: string | null
  usage: Record<string, number | null>
}
export type RunAttempt = {
  ordinal: number
  number: number
  node_id: string
  input_digest: string
  status: string
  error_code: string | null
  started_at: string
  heartbeat_at: string
  lease_until: string
  deadline_at: string
  finished_at: string | null
}
export type InboxBrief = {
  dataset: string
  narrative: string | null
  brief: { as_of: string; tasks: InboxTask[]; events: InboxSource[] }
}
export type InboxSource = { title: string; source_url: string }
export type InboxTask = InboxSource & { status: "done" | "waiting" | "open" }
export type ApprovalField = "recipient" | "text"
export type ApprovalPayload = Record<ApprovalField, string>
export type ApprovalDecision = "approve" | "return" | "reject"
export type Approval = ApprovalPayload & {
  id: string
  run_id: string
  node_id: string
  version_id: string
  revision: number
  previous_id: string | null
  status: "pending" | "approved" | "returned" | "rejected" | "expired" | "superseded" | "simulated"
  initiator: string
  payload_hash: string
  created_at: string
  expires_at: string
  decided_at: string | null
  simulated_at: string | null
  changed_fields: ApprovalField[]
}
export type VersionComparison = {
  execution_changed: boolean
  contracts_changed: boolean
  nodes_added: string[]
  nodes_removed: string[]
  nodes_changed: string[]
  edges_added: [string, string][]
  edges_removed: [string, string][]
  layout_changed: boolean
}
