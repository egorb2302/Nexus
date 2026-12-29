import { api, RequestFailure } from "./api.ts"
import type { Draft, Problem, Snapshot, Workflow } from "./contracts.ts"

type Transport = Pick<typeof api, "save" | "validate" | "publish">
type Change = { doc: Snapshot; key: string }
type Result = { kind: "valid" | "published"; text: string }
export type DraftState = {
  doc: Snapshot
  identity: Workflow | null
  saving: boolean
  dirty: boolean
  pending: "validate" | "publish" | null
  result?: Result
  error?: Problem
  canUndo: boolean
  canRedo: boolean
}

export function asProblem(error: unknown): Problem {
  return error instanceof RequestFailure ? error.problem :
    { code: "unavailable", message: "Cannot reach Nexus. Check the local API and retry" }
}

function checkIntegers(doc: Snapshot) {
  for (const step of doc.graph.nodes) {
    for (const [field, value] of Object.entries(step.config)) {
      if (typeof value === "number" && (!Number.isSafeInteger(value) || value < 1)) {
        throw new RequestFailure({
          code: "unsupported_number",
          message: step.id + "." + field + " must be an integer from 1 to " + Number.MAX_SAFE_INTEGER,
          node_id: step.id,
        })
      }
      if (typeof value === "bigint" && value < 1n) {
        throw new RequestFailure({ code: "unsupported_number", message: field + " must be positive" })
      }
    }
  }
}

export class DraftSession {
  readonly name: string
  private state: DraftState
  private saved: Snapshot | null
  private past: Snapshot[] = []
  private future: Snapshot[] = []
  private timer?: ReturnType<typeof setTimeout>
  private retry?: Change
  private inFlight?: Promise<boolean>
  private listeners = new Set<() => void>()
  private transport: Transport

  constructor(name: string, initial: Snapshot | Draft, transport: Transport = api) {
    checkIntegers(initial)
    this.name = name
    this.transport = transport
    const doc = { graph: initial.graph, layout: initial.layout }
    const identity = "id" in initial ? { id: initial.id, name, revision: initial.revision } : null
    this.saved = identity ? doc : null
    this.state = { doc, identity, saving: false, pending: null, dirty: false, canUndo: false, canRedo: false }
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }

  read = () => this.state

  private update(patch: Partial<DraftState>) {
    this.state = { ...this.state, ...patch, canUndo: !!this.past.length, canRedo: !!this.future.length }
    for (const listener of this.listeners) listener()
  }

  private change(doc: Snapshot) {
    clearTimeout(this.timer)
    const conflict = this.state.error?.code === "stale_revision"
    this.update({ doc, dirty: true, result: undefined, error: conflict ? this.state.error : undefined })
    if (!conflict) this.timer = setTimeout(() => void this.flush(), 550)
  }

  edit(doc: Snapshot) {
    if (this.state.pending || this.state.doc === doc) return
    checkIntegers(doc)
    this.past = [...this.past.slice(-79), this.state.doc]
    this.future = []
    this.change(doc)
  }

  undo() {
    if (this.state.pending || !this.past.length) return
    this.future.push(this.state.doc)
    this.change(this.past.pop()!)
  }

  redo() {
    if (this.state.pending || !this.future.length) return
    this.past.push(this.state.doc)
    this.change(this.future.pop()!)
  }

  private async drain() {
    while (this.retry || this.saved !== this.state.doc) {
      const change = this.retry ?? { doc: this.state.doc, key: crypto.randomUUID() }
      try {
        const { id, revision, name } = await this.transport.save(
          this.state.identity, this.name, change.doc, change.key,
        )
        this.retry = undefined
        this.saved = change.doc
        this.update({ identity: { id, revision, name } })
      } catch (error) {
        const problem = asProblem(error)
        if (!(error instanceof RequestFailure) || problem.retryable) {
          this.retry = change
        } else {
          this.retry = undefined
          if (problem.code !== "stale_revision" && this.state.doc !== change.doc) continue
        }
        this.update({ error: problem, saving: false, dirty: true })
        return false
      }
    }
    this.update({ saving: false, dirty: false })
    return true
  }

  flush() {
    clearTimeout(this.timer)
    if (this.inFlight) return this.inFlight
    if (this.state.error?.code === "stale_revision") return Promise.resolve(false)
    this.update({ saving: true, error: undefined })
    this.inFlight = this.drain().finally(() => { this.inFlight = undefined })
    return this.inFlight
  }

  async submit(action: "validate" | "publish") {
    if (this.state.pending || this.state.error?.code === "stale_revision") return
    this.update({ pending: action, result: undefined })
    try {
      if (!(await this.flush())) return
      const identity = this.state.identity!
      if (action === "validate") {
        const check = await this.transport.validate(identity)
        this.update({ result: { kind: "valid", text: "Valid · Revision " + check.revision } })
      } else {
        const key = "editor.publish." + identity.id + "." + identity.revision
        const receipt = await this.transport.publish(identity, key)
        this.update({ result: { kind: "published", text: "Published version " + receipt.number } })
      }
    } catch (error) {
      this.update({ error: asProblem(error) })
    } finally {
      this.update({ pending: null })
    }
  }
}
