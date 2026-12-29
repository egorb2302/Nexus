import type { Catalog, Draft, Problem, Published, Snapshot, Source, Validated, Workflow } from "./contracts.ts"

export class RequestFailure extends Error {
  readonly problem: Problem

  constructor(problem: Problem) {
    super(problem.message)
    this.problem = problem
  }
}

async function request<T>(path: string, method = "GET", data?: object): Promise<T> {
  const response = await fetch("/api/v1/" + path, {
    method,
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
    headers: data ? { "Content-Type": "application/json" } : undefined,
    body: data ? JSON.stringify(data) : undefined,
  })
  const value = await response.json()
  if (!response.ok) throw new RequestFailure(value)
  return value
}

const route = (id: string) => "workflows/" + encodeURIComponent(id)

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
}
