import type {
  Approval, ApprovalDecision, ApprovalPayload, Catalog, Delivery, Draft, InboxBrief, Problem, ProposalPayload, Published,
  Run, RunAttempt, RunReceipt, RunStep, Snapshot, Source, TelegramStatus, Validated, VersionComparison, Workflow, WorkflowTemplate,
} from "./contracts.ts"

export class RequestFailure extends Error {
  readonly problem: Problem
  readonly status?: number

  constructor(problem: Problem, status?: number) {
    super(problem.message)
    this.problem = problem
    this.status = status
  }
}

const integerFields = new Set(["hours", "maxItems", "limit", "count"])

export function decode(text: string) {
  return JSON.parse(text, (key: string, value: unknown, context?: { source?: string }) => {
    if (!integerFields.has(key) || typeof value !== "number" || Number.isSafeInteger(value)) return value
    if (!context?.source || !/^\d+$/.test(context.source)) {
      throw new RequestFailure({ code: "unsupported_number", message: "Cannot read this number exactly" })
    }
    return BigInt(context.source)
  })
}

export function encode(value: object) {
  return JSON.stringify(value, (_, item: unknown) => {
    if (typeof item !== "bigint") return item
    const raw = (JSON as JSON & { rawJSON?: (text: string) => unknown }).rawJSON
    if (!raw) {
      throw new RequestFailure({ code: "unsupported_number", message: "Cannot save this number exactly" })
    }
    return raw(item.toString())
  })
}

async function request<T>(path: string, method = "GET", data?: object): Promise<T> {
  const response = await fetch("/api/v1/" + path, {
    method,
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
    headers: data ? { "Content-Type": "application/json" } : undefined,
    body: data ? encode(data) : undefined,
  })
  const value = decode(await response.text())
  if (!response.ok) throw new RequestFailure(value, response.status)
  return value
}

const route = (id: string) => "workflows/" + encodeURIComponent(id)
const runRoute = (id: string) => "runs/" + encodeURIComponent(id)
const versionRoute = (id: string) => "versions/" + encodeURIComponent(id)
const inboxRoute = (id: string, node: string) => "inbox/" + encodeURIComponent(id) + "/" + encodeURIComponent(node)
const approvalRoute = (id: string) => "approvals/" + encodeURIComponent(id)
const deliveryRoute = (id: string) => "deliveries/" + encodeURIComponent(id)

export const api = {
  catalog: () => request<Catalog>("node-types"),
  workflows: () => request<Workflow[]>("workflows"),
  sources: () => request<Source[]>("sources"),
  draft: (id: string) => request<Draft>(route(id) + "/draft"),
  save: (identity: Workflow | null, name: string, doc: Snapshot, key: string) => {
    const command = { graph: doc.graph, layout: doc.layout, idempotency_key: key }
    return identity
      ? request<Draft>(route(identity.id) + "/draft", "PUT", {
          ...command, expected_revision: identity.revision,
        })
      : request<Draft>("workflows", "POST", { ...command, name })
  },
  validate: ({ id, revision }: Workflow) =>
    request<Validated>(route(id) + "/validate?expected_revision=" + revision, "POST"),
  publish: ({ id, revision }: Workflow, key: string) =>
    request<Published>(route(id) + "/publish", "POST", {
      expected_revision: revision, idempotency_key: key,
    }),
  versions: (id: string) => request<Published[]>(route(id) + "/versions"),
  standupTemplate: () => request<WorkflowTemplate>("templates/standup"),
  previewTemplate: (template: object) => request<WorkflowTemplate>("templates/preview", "POST", { template }),
  exportTemplate: (id: string) => request<WorkflowTemplate>(versionRoute(id) + "/template"),
  installTemplate: (template: WorkflowTemplate, name: string, bindings: Record<string, string>, key: string) =>
    request<Draft>("templates/install", "POST", { template, name, bindings, idempotency_key: key }),
  runs: (id: string) => request<Run[]>(route(id) + "/runs"),
  run: (id: string) => request<Run>(runRoute(id)),
  steps: (id: string) => request<RunStep[]>(runRoute(id) + "/steps"),
  attempts: (id: string) => request<RunAttempt[]>(runRoute(id) + "/attempts"),
  runEvents: (id: string, after: number) => new EventSource("/api/v1/" + runRoute(id) + "/events?after=" + after),
  dryRun: (id: string, key: string) => request<RunReceipt>(versionRoute(id) + "/dry-run", "POST", { idempotency_key: key }),
  sampleInbox: (id: string, day: string, key: string) =>
    request<RunReceipt>(versionRoute(id) + "/sample-inbox", "POST", { day, idempotency_key: key }),
  replay: (id: string, key: string) => request<RunReceipt>(runRoute(id) + "/replay", "POST", { idempotency_key: key }),
  compare: (from: string, to: string) => request<VersionComparison>(versionRoute(from) + "/compare/" + encodeURIComponent(to)),
  brief: (id: string, node: string) => request<InboxBrief>(inboxRoute(id, node)),
  approvals: (id: string, node: string) => request<Approval[]>(inboxRoute(id, node) + "/approvals"),
  proposeApproval: (id: string, node: string, payload: ProposalPayload, previous: string | null, key: string) =>
    request<Approval>(inboxRoute(id, node) + "/approvals", "POST", { ...payload, previous_id: previous, idempotency_key: key }),
  decideApproval: (approval: Approval, decision: ApprovalDecision, key: string) =>
    request<Approval>(approvalRoute(approval.id) + "/decision", "POST", {
      decision, payload_hash: approval.payload_hash, idempotency_key: key,
    }),
  simulateApproval: (approval: Approval, key: string) =>
    request<Approval>(approvalRoute(approval.id) + "/simulate", "POST", {
      payload_hash: approval.payload_hash, idempotency_key: key,
    }),
  telegramStatus: () => request<TelegramStatus>("integrations/telegram/status"),
  verifyTelegram: (key: string) =>
    request<TelegramStatus>("integrations/telegram/verify", "POST", { idempotency_key: key }),
  enableTelegram: (key: string) =>
    request<TelegramStatus>("integrations/telegram/enable", "POST", { idempotency_key: key }),
  disableTelegram: (key: string) =>
    request<TelegramStatus>("integrations/telegram/disable", "POST", { idempotency_key: key }),
  revokeTelegram: (key: string) =>
    request<TelegramStatus>("integrations/telegram/revoke", "POST", { idempotency_key: key }),
  deliveries: (run: string, node: string) =>
    request<Delivery[]>(inboxRoute(run, node) + "/deliveries"),
  createDelivery: (approval: Approval, key: string) =>
    request<Delivery>(approvalRoute(approval.id) + "/deliveries", "POST", { idempotency_key: key }),
  attemptDelivery: (delivery: Delivery, key: string) =>
    request<Delivery>(deliveryRoute(delivery.id) + "/attempt", "POST", { idempotency_key: key }),
  reconcileDelivery: (
    delivery: Delivery,
    partIndex: number,
    uncertaintyId: string,
    outcome: "delivered" | "not_delivered",
    key: string,
  ) =>
    request<Delivery>(deliveryRoute(delivery.id) + "/reconcile", "POST", {
      outcome, part_index: partIndex, uncertainty_id: uncertaintyId, idempotency_key: key,
    }),
}
