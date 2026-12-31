import { useEffect, useRef, useState } from "react"
import { Inbox, RefreshCw } from "lucide-react"
import { api, RequestFailure } from "./api"
import { changeRange, initialPayload, showWhitespace } from "./approval-records"
import type { Approval, ApprovalDecision, ApprovalPayload, InboxBrief } from "./contracts"
import { titleFor } from "./icons"
import { asProblem } from "./session"

const fields = ["recipient", "text"] as const
const formatDate = (value: string) => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })

async function once<T>(scope: string, values: object, send: (key: string) => Promise<T>) {
  const checksum = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(values)))
  const fingerprint = Array.from(new Uint8Array(checksum), byte => byte.toString(16).padStart(2, "0")).join("")
  const storeKey = "nexus.approvalCommand." + scope + "." + fingerprint
  const key = sessionStorage.getItem(storeKey) ?? crypto.randomUUID()
  sessionStorage.setItem(storeKey, key)
  try {
    const result = await send(key)
    sessionStorage.removeItem(storeKey)
    return result
  } catch (error) {
    if (error instanceof RequestFailure && error.status && error.status < 500) sessionStorage.removeItem(storeKey)
    throw error
  }
}

function ExactValue({ slices }: { slices: string[] }) {
  return <pre>{slices.map((part, index) => index % 2
    ? <mark key={index}>{showWhitespace(part)}</mark> : showWhitespace(part))}</pre>
}

function ProposalDiff({ before, after, beforeLabel, afterLabel }: {
  before?: ApprovalPayload
  after: ApprovalPayload
  beforeLabel: string
  afterLabel: string
}) {
  return <section className="proposal-diff" aria-label="Exact payload">
    <h4>Exact payload</h4>
    <p className="approval-note">␠ Space · ↵ Newline · ⇥ Tab · ␍ Carriage return</p>
    {fields.map(field => {
      const changed = before !== undefined && before[field] !== after[field]
      const diff = changed ? changeRange(before[field], after[field]) : undefined
      return <div className="proposal-field" key={field}>
        <strong>{field === "recipient" ? "Recipient" : "Message text"}</strong>
        {before && <small>{changed ? "Changed" : "Unchanged"}</small>}
        {changed && !diff && <p className="approval-note">Compare both full values for this large edit</p>}
        <div className="proposal-values" data-compare={changed}>
          {changed && <div data-side="before"><h5>{beforeLabel}</h5><ExactValue slices={diff?.[0] ?? [before[field]]} /></div>}
          <div data-side="after"><h5>{afterLabel}</h5>
            <ExactValue slices={diff?.[1] ?? [after[field]]} />
          </div>
        </div>
      </div>
    })}
  </section>
}

type ReviewData = { brief: InboxBrief; approvals: Approval[] }

function Review({ runId, nodeId, version, standup, localDay }: {
  runId: string; nodeId: string; version: number; standup: boolean; localDay?: string
}) {
  const [data, setData] = useState<ReviewData>()
  const [draft, setDraft] = useState<ApprovalPayload>()
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [refresh, setRefresh] = useState(0)
  const [clock, setClock] = useState(Date.now)
  const inFlight = useRef(false)
  const updates = useRef<HTMLHeadingElement>(null)
  const recipientFocus = useRef<HTMLInputElement>(null)
  const latest = data?.approvals[0]
  const previous = data?.approvals.find(record => latest?.previous_id === record.id)
  const expires = latest ? Date.parse(latest.expires_at) : NaN
  const status = latest && ["pending", "approved"].includes(latest.status) && expires <= clock ? "expired" : latest?.status

  useEffect(() => {
    let active = true
    Promise.all([api.brief(runId, nodeId), api.approvals(runId, nodeId)])
      .then(([brief, approvals]) => {
        if (active) setData({ brief, approvals })
      })
      .catch(problem => {
        if (active) {
          setData(undefined)
          setError(asProblem(problem).message)
        }
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [nodeId, refresh, runId])

  useEffect(() => {
    if (!Number.isFinite(expires)) return
    const timer = setTimeout(() => setClock(Date.now()), Math.max(0, expires - Date.now()))
    return () => clearTimeout(timer)
  }, [expires])
  useEffect(() => { recipientFocus.current?.focus() }, [!!draft])

  function reload() {
    setDraft(undefined)
    setLoading(true)
    setError("")
    setRefresh(value => value + 1)
  }

  async function mutate(scope: string, values: object, send: (id: string) => Promise<Approval>) {
    if (inFlight.current || loading) return
    inFlight.current = true
    setBusy(true)
    setError("")
    setNotice("")
    try {
      await once(scope, values, send)
      setClock(Date.now())
      reload()
      updates.current?.focus()
    } catch (problem) {
      if (problem instanceof RequestFailure && [403, 404, 409].includes(problem.status ?? 0)) {
        setNotice("Review refreshed after " + titleFor(problem.problem.code).toLowerCase())
        reload()
      } else {
        setError(asProblem(problem).message)
      }
    } finally {
      setBusy(false)
      inFlight.current = false
    }
  }

  function propose(payload: ApprovalPayload) {
    const previousId = latest?.id ?? null
    if (payload.recipient !== payload.recipient.trim()) {
      setError("Remove leading or trailing spaces from the recipient")
      return
    }
    void mutate("proposal." + runId + "." + nodeId, { ...payload, previousId },
      key => api.proposeApproval(runId, nodeId, payload, previousId, key))
  }

  function decide(decision: ApprovalDecision) {
    if (latest) void mutate(decision + "." + latest.id, { hash: latest.payload_hash },
      key => api.decideApproval(latest, decision, key))
  }

  const simulated = latest?.simulated_at
  const editable = !!status && ["pending", "approved", "returned", "expired"].includes(status)
  const disabled = busy || loading
  const canSave = draft && draft.recipient.trim() && draft.text.trim() &&
    (!latest || status === "returned" || status === "expired" || fields.some(field => draft[field] !== latest[field]))
  const brief = data?.brief
  return <div className="approval-review">
    <h4 ref={updates} tabIndex={-1}>Simulated delivery</h4>
    <p className="approval-note">Use synthetic recipients and text. Sending records a local simulation</p>
    {loading && <p role="status">Loading Inbox approval</p>}
    {busy && <p role="status">Saving approval update</p>}
    {notice && <p role="status">{notice}</p>}
    {error && <div className="run-message run-error" role="alert">{error}
      {!data && <button onClick={reload}>Retry approval</button>}
    </div>}
    {brief && <>
      <p className="approval-source">Local Inbox brief · {brief.brief.tasks.length} {brief.brief.tasks.length === 1 ? "task" : "tasks"} · {brief.brief.events.length} {brief.brief.events.length === 1 ? "calendar entry" : "calendar entries"}</p>
      {latest && <div className="approval-meta">
        <dl className="run-definitions">
          <div><dt>Initiator</dt><dd>{titleFor(latest.initiator)}</dd></div>
          <div><dt>Version</dt><dd>{version} · Proposal {latest.revision}</dd></div>
          <div><dt>Expires</dt><dd><time dateTime={latest.expires_at}>{formatDate(latest.expires_at)}</time></dd></div>
          {simulated && <div><dt>Simulated at</dt><dd><time dateTime={simulated}>{formatDate(simulated)}</time></dd></div>}
        </dl>
        <span className="run-status" data-status={status} role="status">{status && titleFor(status)}</span>
      </div>}
      {!latest && !draft && <p>No delivery proposal yet</p>}
      {status === "approved" && !draft && <p className="approval-note">This revision is ready for a separate simulated send</p>}
      {status === "rejected" && <p className="approval-note">The original brief is still in your local Inbox</p>}
      {draft && <form className="proposal-form" onSubmit={event => {
        event.preventDefault()
        if (canSave) propose(draft)
      }}>
        <label>Recipient<input ref={recipientFocus} required maxLength={160} value={draft.recipient} disabled={disabled}
          aria-describedby={standup ? "standup-recipient-help" : undefined}
          autoComplete="off" onChange={event => setDraft({ ...draft, recipient: event.target.value })} /></label>
        {standup && <p className="approval-note" id="standup-recipient-help">Use one team alias or address</p>}
        <label>Message text<textarea required maxLength={16000} rows={5} value={draft.text} disabled={disabled}
          onChange={event => setDraft({ ...draft, text: event.target.value })} /></label>
        {status === "approved" && <p className="approval-note">Saving an edit invalidates this approval</p>}
        <ProposalDiff before={latest} after={draft} beforeLabel="Current revision" afterLabel="Draft proposal" />
        <div className="approval-actions">
          <button type="submit" className="accent" disabled={disabled || !canSave}>Submit for approval</button>
          <button type="button" disabled={disabled} onClick={() => { setDraft(undefined); setError("") }}>Cancel edit</button>
        </div>
      </form>}
      {!draft && latest && <ProposalDiff before={previous} after={latest} beforeLabel="Previous revision" afterLabel="Current proposal" />}
      {!draft && <div className="approval-actions">
        {status === "pending" && <div className="approval-decisions" role="group" aria-label="Decision">
          <button className="accent" disabled={disabled} onClick={() => decide("approve")}>Approve</button>
          <button disabled={disabled} onClick={() => decide("return")}>Return for edits</button>
          <button disabled={disabled} onClick={() => decide("reject")}>Reject</button>
        </div>}
        {status === "approved" && latest && <button className="accent" disabled={disabled}
          onClick={() => void mutate("simulate." + latest.id, { hash: latest.payload_hash },
            key => api.simulateApproval(latest, key))}>Simulate send</button>}
        {(!latest || editable) && <button className={latest ? undefined : "accent"} disabled={disabled}
          onClick={() => {
            setDraft(latest ? { recipient: latest.recipient, text: latest.text } : initialPayload(brief, standup, localDay))
            setError("")
            setNotice("")
          }}>{latest ? "Edit proposal" : "Create proposal"}</button>}
        <button disabled={disabled} onClick={() => { setNotice(""); reload() }}><RefreshCw size={15} />Refresh review</button>
      </div>}
    </>}
  </div>
}

export function InboxApproval({ runId, nodes, version, standups, localDay }: {
  runId: string; nodes: string[]; version: number; standups: Set<string>; localDay?: string
}) {
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState("")
  const nodeId = nodes.includes(picked) ? picked : nodes[0]
  return <section className="inbox-approval" aria-label="Inbox approval">
    <div className="approval-heading">
      <h3><Inbox size={20} />Inbox approval</h3>
      <button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide approval review" : "Review Inbox item"}</button>
    </div>
    {open && <>
      {nodes.length > 1 && <label className="approval-picker">Inbox item
        <select value={nodeId} onChange={event => setPicked(event.target.value)}>
          {nodes.map(node => <option key={node} value={node}>{node}</option>)}
        </select>
      </label>}
      <Review key={nodeId} runId={runId} nodeId={nodeId} version={version} standup={standups.has(nodeId)} localDay={localDay} />
    </>}
  </section>
}
