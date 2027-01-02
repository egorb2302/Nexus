import { useEffect, useRef, useState } from "react"
import { Inbox, RefreshCw } from "lucide-react"
import { api, RequestFailure } from "./api"
import { changeRange, initialPayload, showWhitespace } from "./approval-records"
import type {
  Approval, ApprovalDecision, ApprovalPayload, Delivery, InboxBrief, ProposalPayload, TelegramStatus,
} from "./contracts"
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

type ReviewData = { brief: InboxBrief; approvals: Approval[]; telegram?: TelegramStatus; deliveries: Delivery[] }
type DraftProposal = ApprovalPayload & { channel: "simulate" | "telegram" }

function TelegramPanel({ telegram, busy, act }: {
  telegram?: TelegramStatus
  busy: boolean
  act: (scope: string, send: (key: string) => Promise<unknown>) => void
}) {
  if (!telegram) return null
  const status = telegram.status
  return <section className="telegram-panel" aria-label="Telegram connection">
    <div className="telegram-heading">
      <h5>Telegram</h5>
      <span className="telegram-status" data-status={status}>{titleFor(status)}</span>
    </div>
    <dl className="run-definitions">
      <div><dt>Configured</dt><dd>{telegram.configured ? "Yes, bot credentials present on the server" : "No bot credentials on the server"}</dd></div>
      {telegram.bot && <div><dt>Bot</dt><dd>@{telegram.bot.username}</dd></div>}
      <div><dt>Destination</dt><dd>{telegram.destination ? `${telegram.destination.label} · ${telegram.destination.chat_id}` : "No authorized destination bound"}</dd></div>
      <div><dt>Server switch</dt><dd>Live delivery {telegram.live_delivery_enabled ? "enabled" : "disabled"} · local simulation remains available</dd></div>
      <div><dt>Incoming</dt><dd>Mode {telegram.input_mode} · webhook secret {telegram.webhook_secret_configured ? "configured" : "missing"}</dd></div>
      {telegram.webhook_present && <div><dt>Webhook</dt><dd>A Telegram webhook is already configured on this bot</dd></div>}
      {telegram.last_error_code && <div><dt>Last error</dt><dd>{titleFor(telegram.last_error_code)}</dd></div>}
    </dl>
    {status === "revoked" && <p className="approval-note">This connection is revoked. Verify the bot again to start a fresh rebind; live delivery then needs a fresh approval.</p>}
    {status === "unverified" && telegram.bot && <p className="approval-note">The active bot credentials are not verified. Verify the bot before enabling live delivery.</p>}
    <p className="approval-note">Simulation never contacts Telegram. Live delivery needs an enabled connection, an explicit chat allowlist and a fresh approval bound to that destination.</p>
    <div className="approval-actions">
      {telegram.configured && <button type="button" disabled={busy} onClick={() => act("telegram.verify", key => api.verifyTelegram(key))}>Verify bot</button>}
      {telegram.configured && status === "disabled" && telegram.live_delivery_enabled && telegram.allowlist_configured && telegram.bot &&
        <button type="button" className="accent" disabled={busy} onClick={() => act("telegram.enable", key => api.enableTelegram(key))}>Enable live delivery</button>}
      {status === "enabled" && <button type="button" disabled={busy} onClick={() => act("telegram.disable", key => api.disableTelegram(key))}>Disable Telegram</button>}
      {status !== "revoked" && telegram.bot && <button type="button" disabled={busy} onClick={() => act("telegram.revoke", key => api.revokeTelegram(key))}>Revoke Telegram</button>}
    </div>
  </section>
}

function DeliveryHistory({ deliveries, error, busy, now, act, reload }: {
  deliveries: Delivery[]
  error: string
  busy: boolean
  now: number
  act: (scope: string, values: object, send: (key: string) => Promise<unknown>) => void
  reload: () => void
}) {
  if (!deliveries.length && !error) return null
  return <section className="delivery-history" aria-label="Telegram delivery history">
    <div className="delivery-head">
      <h5>Telegram delivery history</h5>
      <button type="button" disabled={busy} onClick={reload}>Reload history</button>
    </div>
    {error && <div className="run-message run-error" role="alert">{error}
      <button type="button" disabled={busy} onClick={reload}>Retry history</button>
    </div>}
    {deliveries.map(delivery => {
      const retryAt = delivery.next_attempt_at ? Date.parse(delivery.next_attempt_at) : NaN
      const retryAllowed = !Number.isFinite(retryAt) || retryAt <= now
      return <article className="delivery-record" key={delivery.id}>
        <div className="delivery-head">
          <strong>{titleFor(delivery.status)}</strong>
          <span className="approval-note">Live Telegram · chat {delivery.destination_chat_id}</span>
        </div>
        <dl className="run-definitions">
          <div><dt>Approval</dt><dd>Revision {delivery.approval_revision} · attempts {delivery.attempts}</dd></div>
          <div><dt>Created</dt><dd><time dateTime={delivery.created_at}>{formatDate(delivery.created_at)}</time></dd></div>
          {delivery.completed_at && <div><dt>Completed</dt><dd><time dateTime={delivery.completed_at}>{formatDate(delivery.completed_at)}</time></dd></div>}
          {delivery.next_attempt_at && <div><dt>Retry after</dt><dd><time dateTime={delivery.next_attempt_at}>{formatDate(delivery.next_attempt_at)}</time></dd></div>}
          {delivery.error_code && <div><dt>Reason</dt><dd>{titleFor(delivery.error_code)}{delivery.http_status ? ` · HTTP ${delivery.http_status}` : ""}</dd></div>}
          {delivery.retry_after != null && <div><dt>Retry-After</dt><dd>{delivery.retry_after} seconds</dd></div>}
          {delivery.reconciled_at && <div><dt>Reconciled</dt><dd><time dateTime={delivery.reconciled_at}>{formatDate(delivery.reconciled_at)}</time></dd></div>}
        </dl>
        <ol className="delivery-parts" aria-label="Telegram message parts">
          {delivery.parts.map(part => <li key={part.part_index}>
            <div>
              <strong>Part {part.part_index}</strong> · {titleFor(part.status)} · attempts {part.attempts}
              {part.provider_message_id != null && <> · Telegram message {part.provider_message_id}</>}
              {part.sent_at && <> · <time dateTime={part.sent_at}>{formatDate(part.sent_at)}</time></>}
              {part.error_code && <> · {titleFor(part.error_code)}{part.http_status ? ` (HTTP ${part.http_status})` : ""}</>}
            </div>
            {part.status === "unknown" && part.uncertainty_id && <div className="delivery-uncertainty">
              <p className="approval-note">Exact uncertain part {part.part_index} · uncertainty {part.uncertainty_id}</p>
              <pre>{part.text}</pre>
              <div className="approval-actions">
                <button type="button" className="accent" disabled={busy}
                  onClick={() => act(
                    `reconcile.${delivery.id}.${part.part_index}.${part.uncertainty_id}.delivered`,
                    { part_index: part.part_index, uncertainty_id: part.uncertainty_id, outcome: "delivered" },
                    key => api.reconcileDelivery(delivery, part.part_index, part.uncertainty_id!, "delivered", key),
                  )}>Mark delivered</button>
                <button type="button" disabled={busy}
                  onClick={() => act(
                    `reconcile.${delivery.id}.${part.part_index}.${part.uncertainty_id}.not_delivered`,
                    { part_index: part.part_index, uncertainty_id: part.uncertainty_id, outcome: "not_delivered" },
                    key => api.reconcileDelivery(delivery, part.part_index, part.uncertainty_id!, "not_delivered", key),
                  )}>Confirm not delivered</button>
              </div>
            </div>}
          </li>)}
        </ol>
        {delivery.status === "unknown" && <p className="approval-note">
          The send may have reached Telegram, but Nexus did not receive a confirmed result. Check the chat and reconcile the exact uncertain part above. Automatic resend is blocked.
        </p>}
        {(delivery.status === "ready" || delivery.status === "retryable") && <div className="approval-actions">
          <button type="button" className="accent" disabled={busy || !retryAllowed}
            onClick={() => act("retry." + delivery.id, { updated: delivery.updated_at, status: delivery.status },
              key => api.attemptDelivery(delivery, key))}>
            {delivery.status === "retryable" ? "Retry delivery" : "Continue delivery"}
          </button>
          {delivery.status === "retryable" && delivery.next_attempt_at && !retryAllowed &&
            <span className="approval-note">Retry available after <time dateTime={delivery.next_attempt_at}>{formatDate(delivery.next_attempt_at)}</time></span>}
        </div>}
      </article>
    })}
  </section>
}

function Review({ runId, nodeId, version, standup, localDay }: {
  runId: string; nodeId: string; version: number; standup: boolean; localDay?: string
}) {
  const [data, setData] = useState<ReviewData>()
  const [draft, setDraft] = useState<DraftProposal>()
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [deliveriesError, setDeliveriesError] = useState("")
  const [deliveriesReady, setDeliveriesReady] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [clock, setClock] = useState(Date.now)
  const inFlight = useRef(false)
  const updates = useRef<HTMLHeadingElement>(null)
  const recipientFocus = useRef<HTMLInputElement>(null)
  const latest = data?.approvals[0]
  const previous = data?.approvals.find(record => latest?.previous_id === record.id)
  const expires = latest ? Date.parse(latest.expires_at) : NaN
  const status = latest && ["pending", "approved"].includes(latest.status) && expires <= clock ? "expired" : latest?.status
  const telegram = data?.telegram
  const liveAvailable = telegram?.status === "enabled" && telegram.live_delivery_enabled && !!telegram.destination
  const deliveries = data?.deliveries ?? []
  const currentDelivery = latest ? deliveries.find(delivery => delivery.approval_id === latest.id) : undefined

  function reloadDeliveries() {
    setDeliveriesError("")
    setDeliveriesReady(false)
    api.deliveries(runId, nodeId)
      .then(list => {
        setData(prev => prev ? { ...prev, deliveries: list } : prev)
        setDeliveriesReady(true)
      })
      .catch(problem => setDeliveriesError(asProblem(problem).message))
  }

  useEffect(() => {
    let active = true
    setLoading(true)
    setError("")
    setDeliveriesError("")
    setDeliveriesReady(false)
    Promise.all([api.brief(runId, nodeId), api.approvals(runId, nodeId)])
      .then(([brief, approvals]) => {
        if (!active) return
        setData({ brief, approvals, deliveries: [] })
        setLoading(false)
        api.telegramStatus()
          .then(statusValue => { if (active) setData(prev => prev ? { ...prev, telegram: statusValue } : prev) })
          .catch(() => {})
        api.deliveries(runId, nodeId)
          .then(list => {
            if (active) {
              setData(prev => prev ? { ...prev, deliveries: list } : prev)
              setDeliveriesReady(true)
            }
          })
          .catch(problem => { if (active) setDeliveriesError(asProblem(problem).message) })
      })
      .catch(problem => {
        if (active) {
          setData(undefined)
          setError(asProblem(problem).message)
          setLoading(false)
        }
      })
    return () => { active = false }
  }, [nodeId, refresh, runId])

  useEffect(() => {
    const times = [expires, ...deliveries.map(delivery =>
      delivery.next_attempt_at ? Date.parse(delivery.next_attempt_at) : NaN)]
      .filter(Number.isFinite)
    const future = times.filter(value => value > Date.now()).sort((a, b) => a - b)[0]
    if (!Number.isFinite(future)) return
    const timer = setTimeout(() => setClock(Date.now()), Math.max(0, future - Date.now() + 50))
    return () => clearTimeout(timer)
  }, [clock, deliveries, expires])
  useEffect(() => { recipientFocus.current?.focus() }, [!!draft])

  function reload() {
    setDraft(undefined)
    setLoading(true)
    setError("")
    setRefresh(value => value + 1)
  }

  async function mutate(scope: string, values: object, send: (id: string) => Promise<unknown>, refreshOnConflict = true) {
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
      if (refreshOnConflict && problem instanceof RequestFailure && [403, 404, 409].includes(problem.status ?? 0)) {
        setNotice("Review refreshed after " + titleFor(problem.problem.code).toLowerCase())
        reload()
      } else {
        setError(asProblem(problem).message)
        if (scope.startsWith("delivery.") || scope.startsWith("retry.") || scope.startsWith("reconcile.")) {
          reloadDeliveries()
        }
      }
    } finally {
      setBusy(false)
      inFlight.current = false
    }
  }

  function act(scope: string, send: (key: string) => Promise<unknown>) {
    void mutate(scope, {}, send, false)
  }

  function telegramAct(scope: string, values: object, send: (key: string) => Promise<unknown>) {
    void mutate(scope, values, send, false)
  }

  function propose(payload: DraftProposal) {
    const previousId = latest?.id ?? null
    const body: ProposalPayload = { recipient: payload.recipient, text: payload.text }
    if (payload.channel === "telegram") {
      if (!telegram?.destination || telegram.status !== "enabled") {
        setError("Enable the Telegram connection before proposing live delivery")
        return
      }
      body.provider = "telegram"
      body.destination = telegram.destination.chat_id
      if (body.recipient !== "telegram:" + telegram.destination.chat_id) {
        setError("Telegram recipient must match the authorized destination")
        return
      }
    } else if (payload.recipient !== payload.recipient.trim()) {
      setError("Remove leading or trailing spaces from the recipient")
      return
    }
    void mutate("proposal." + runId + "." + nodeId, body, key =>
      api.proposeApproval(runId, nodeId, body, previousId, key))
  }

  function decide(decision: ApprovalDecision) {
    if (latest) void mutate(decision + "." + latest.id, { hash: latest.payload_hash },
      key => api.decideApproval(latest, decision, key))
  }

  function sendTelegram(approval: Approval) {
    void mutate("delivery." + approval.id, { hash: approval.payload_hash }, async key => {
      const created = await api.createDelivery(approval, key)
      return api.attemptDelivery(created, key + ".attempt")
    }, false)
  }

  const simulated = latest?.simulated_at
  const editable = !!status && ["pending", "approved", "returned", "expired"].includes(status)
  const disabled = busy || loading
  const latestChannel = latest?.provider === "telegram" ? "telegram" : "simulate"
  const channelChanged = !!latest && draft !== undefined && draft.channel !== latestChannel
  const contentChanged = !latest || status === "returned" || status === "expired" || channelChanged ||
    (draft !== undefined && fields.some(field => draft[field] !== latest[field]))
  const telegramFormValid = !draft || draft.channel !== "telegram" ||
    (!!liveAvailable && !!telegram?.destination && draft.recipient === "telegram:" + telegram.destination.chat_id)
  const canSave = !!draft && !!draft.text.trim() && telegramFormValid &&
    (draft.channel === "telegram" || !!draft.recipient.trim()) && contentChanged
  const brief = data?.brief
  return <div className="approval-review">
    <h4 ref={updates} tabIndex={-1}>{latest?.provider === "telegram" ? "Telegram delivery" : "Simulated delivery"}</h4>
    <p className="approval-note">Use synthetic recipients and text. Local simulation records no external effect</p>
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
          <div><dt>Channel</dt><dd>{latest.provider === "telegram" ? `Live Telegram · ${latest.destination}` : "Local simulation"}</dd></div>
          {latest.provider === "telegram" && <div><dt>Delivery</dt><dd>{currentDelivery ? titleFor(currentDelivery.status) : "Not started"}</dd></div>}
          <div><dt>Expires</dt><dd><time dateTime={latest.expires_at}>{formatDate(latest.expires_at)}</time></dd></div>
          {simulated && <div><dt>Simulated at</dt><dd><time dateTime={simulated}>{formatDate(simulated)}</time></dd></div>}
        </dl>
        <span className="run-status" data-status={status} role="status">{status && titleFor(status)}</span>
      </div>}
      {!latest && !draft && <p>No delivery proposal yet</p>}
      {status === "approved" && !draft && latest?.provider !== "telegram" && <p className="approval-note">This revision is ready for a separate simulated send</p>}
      {status === "approved" && !draft && latest?.provider === "telegram" && !currentDelivery && deliveriesReady && !deliveriesError && <p className="approval-note">
        {liveAvailable ? "Approved for one live Telegram delivery to the bound destination" : "Telegram live delivery is unavailable. The approval cannot be sent until the connection and server switch are enabled"}
      </p>}
      {status === "approved" && !draft && latest?.provider === "telegram" && !deliveriesReady && !deliveriesError &&
        <p className="approval-note" role="status">Checking delivery history before enabling a live send</p>}
      {status === "approved" && !draft && latest?.provider === "telegram" && currentDelivery && <p className="approval-note">
        This approval already has a live delivery in state {titleFor(currentDelivery.status)}. Use delivery history for valid retry or reconciliation actions.
      </p>}
      {status === "rejected" && <p className="approval-note">The original brief is still in your local Inbox</p>}
      {draft && <form className="proposal-form" onSubmit={event => {
        event.preventDefault()
        if (canSave) propose(draft)
      }}>
        {(liveAvailable || draft.channel === "telegram") && <label>Delivery channel<select value={draft.channel} disabled={disabled}
          onChange={event => {
            if (event.target.value === "telegram" && telegram?.destination) {
              setDraft({ ...draft, channel: "telegram", recipient: "telegram:" + telegram.destination.chat_id })
            } else {
              setDraft({ ...draft, channel: "simulate", recipient: "owner@example.test" })
            }
            setError("")
          }}>
          <option value="simulate">Local simulation</option>
          <option value="telegram" disabled={!liveAvailable}>Telegram · live to {telegram?.destination?.label ?? "unavailable"}</option>
        </select></label>}
        <label>Recipient<input ref={recipientFocus} required maxLength={160} value={draft.recipient} disabled={disabled}
          readOnly={draft.channel === "telegram"}
          aria-describedby={standup || draft.channel === "telegram" ? "standup-recipient-help" : undefined}
          autoComplete="off" onChange={event => setDraft({ ...draft, recipient: event.target.value })} /></label>
        {standup && draft.channel !== "telegram" && <p className="approval-note" id="standup-recipient-help">Use one team alias or address</p>}
        {draft.channel === "telegram" && <p className="approval-note" id="standup-recipient-help">Live Telegram destination {telegram?.destination?.chat_id}. Editing the text invalidates the previous approval</p>}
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
        {status === "approved" && latest && latest.provider !== "telegram" && <button className="accent" disabled={disabled}
          onClick={() => void mutate("simulate." + latest.id, { hash: latest.payload_hash },
            key => api.simulateApproval(latest, key))}>Simulate send</button>}
        {status === "approved" && latest && latest.provider === "telegram" && !currentDelivery &&
          deliveriesReady && !deliveriesError &&
          <button className="accent" disabled={disabled || !liveAvailable}
            onClick={() => sendTelegram(latest)}>Send via Telegram</button>}
        {(!latest || editable) && <button className={latest ? undefined : "accent"} disabled={disabled}
          onClick={() => {
            const payload = latest ? { recipient: latest.recipient, text: latest.text } : initialPayload(brief, standup, localDay)
            const channel: "simulate" | "telegram" = latest?.provider === "telegram" ? "telegram" : "simulate"
            const recipient = channel === "telegram" && telegram?.destination
              ? "telegram:" + telegram.destination.chat_id
              : payload.recipient
            setDraft({ ...payload, recipient, channel })
            setError("")
            setNotice("")
          }}>{latest ? "Edit proposal" : "Create proposal"}</button>}
        <button disabled={disabled} onClick={() => { setNotice(""); reload() }}><RefreshCw size={15} />Refresh review</button>
      </div>}
      <TelegramPanel telegram={telegram} busy={disabled}
        act={(scope, send) => act(scope, send)} />
      <DeliveryHistory deliveries={deliveries} error={deliveriesError} busy={disabled} now={clock}
        act={(scope, values, send) => telegramAct(scope, values, send)}
        reload={reloadDeliveries} />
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
