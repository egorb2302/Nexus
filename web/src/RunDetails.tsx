import { useEffect, useRef, useState } from "react"
import { Link2 } from "lucide-react"
import { api } from "./api"
import { isSampleInboxRun, standupItems } from "./approval-records"
import type { InboxBrief, Run, RunAttempt, RunEvent, RunStep } from "./contracts"
import { StepIcon, titleFor } from "./icons"
import { InboxApproval } from "./InboxApproval"
import { isActive, mergeEvent, outputSources, pinnedSources, readEvent } from "./run-records"
import { asProblem } from "./session"

export function formatDate(value: string) {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" })
}

const clock = (value: string) => new Date(value).toLocaleTimeString()
const json = (value: unknown) => JSON.stringify(value, (_, item) => typeof item === "bigint" ? item.toString() : item, 2)

type Details = { run: Run; steps: RunStep[]; attempts: RunAttempt[] }
type Stream = "Connecting" | "Live" | "Reconnecting" | "Complete" | "Stream unavailable"

function StepSources({ step, run, inbox }: { step: RunStep; run: Run; inbox: boolean }) {
  const [picked, setPicked] = useState("")
  const [brief, setBrief] = useState<InboxBrief>()
  const [briefError, setBriefError] = useState("")
  const sources = outputSources(step.output)
  const pinned = pinnedSources(run.snapshot)
  const links = [...(brief?.brief.tasks ?? []), ...(brief?.brief.events ?? [])]
  useEffect(() => {
    if (!inbox || run.dry_run || run.mode !== "local" || step.status !== "succeeded") return
    let active = true
    api.brief(run.run_id, step.node_id).then(value => {
      if (active) setBrief(value)
    }).catch(error => {
      if (active) setBriefError(asProblem(error).message)
    })
    return () => { active = false }
  }, [inbox, run.dry_run, run.mode, run.run_id, step.node_id, step.status])
  if (!sources.size && !links.length && !briefError) return null
  return <section className="run-facts" aria-label="Source evidence">
    <h4>Sources</h4>
    {links.length > 0 && <ul className="provenance">{links.map(link =>
      <li key={link.source_url}><a href={link.source_url} target="_blank" rel="noreferrer"><Link2 size={16} />{link.title}</a></li>)}</ul>}
    {briefError && <p role="alert">{briefError}</p>}
    {sources.size > 0 && <ul className="provenance">{[...sources].map(([key, source]) => <li key={key}>
      <button type="button" aria-expanded={key === picked} onClick={() => setPicked(key === picked ? "" : key)}>
        <Link2 size={16} />{source.label}
      </button>
      {key === picked && <pre>{json(pinned.get(key) ?? source.ref)}</pre>}
    </li>)}</ul>}
  </section>
}

export function RunDetails({ id, onRun, selectRun, replay, busy }: {
  id: string
  onRun: (run: Run) => void
  selectRun: (id: string) => void
  replay: () => void
  busy: boolean
}) {
  const [details, setDetails] = useState<Details>()
  const [error, setError] = useState("")
  const [events, setEvents] = useState<RunEvent[]>([])
  const [stream, setStream] = useState<Stream>("Connecting")
  const [selected, setSelected] = useState("")
  const [retry, setRetry] = useState(0)
  const records = useRef<RunEvent[]>([])
  const updateHistory = useRef(onRun)
  updateHistory.current = onRun
  useEffect(() => {
    let open = true
    let unavailable = false
    let loading = false
    let needsRefresh = false
    let timer: ReturnType<typeof setTimeout> | undefined
    async function refresh() {
      if (loading) {
        needsRefresh = true
        return
      }
      loading = true
      try {
        const [run, steps, attempts] = await Promise.all([api.run(id), api.steps(id), api.attempts(id)])
        if (open && !unavailable) {
          setDetails({ run, steps, attempts })
          setError("")
          updateHistory.current(run)
        }
      } catch (problem) {
        if (open && !unavailable) {
          setDetails(undefined)
          setError(asProblem(problem).message)
        }
      } finally {
        loading = false
        if (open && !unavailable && needsRefresh) {
          needsRefresh = false
          schedule()
        }
      }
    }
    function schedule() {
      if (unavailable || timer !== undefined) return
      timer = setTimeout(() => {
        timer = undefined
        void refresh()
      }, 120)
    }
    setStream("Connecting")
    void refresh()
    const source = api.runEvents(id, records.current.at(-1)?.sequence ?? 0)
    function invalidate() {
      source.close()
      unavailable = true
      clearTimeout(timer)
      records.current = []
      setEvents([])
      setDetails(undefined)
      setError("Run data is unavailable")
      setStream("Stream unavailable")
    }
    source.onopen = () => { if (open) setStream("Live") }
    source.onmessage = message => {
      if (!open) return
      const event = readEvent(message.data)
      if (!event) {
        invalidate()
        return
      }
      const merged = mergeEvent(records.current, event)
      if (records.current === merged) return
      records.current = merged
      setEvents(merged)
      schedule()
    }
    source.onerror = () => {
      if (!open) return
      if (source.readyState === EventSource.CLOSED) return invalidate()
      setStream("Reconnecting")
      schedule()
    }
    source.addEventListener("end", message => {
      if (!open) return
      if ((message as MessageEvent).data !== "complete") return invalidate()
      source.close()
      setStream("Complete")
      schedule()
    })
    return () => {
      open = false
      clearTimeout(timer)
      source.close()
    }
  }, [id, retry])

  const run = details?.run
  const latest = events.findLast(event => event.node_id == null)
  const status = run && !isActive(run.status) ? run.status : latest?.status ?? run?.status
  const rows = new Map(details?.steps.map(step => [step.node_id, step]))
  const standups = run ? standupItems(run.graph) : new Set<string>()
  const trigger = run?.snapshot.trigger as { local_day?: unknown } | undefined
  const localDay = typeof trigger?.local_day === "string" ? trigger.local_day : undefined
  const inboxNodes = run && run.mode === "local" && !run.dry_run && ["succeeded", "partial"].includes(run.status)
    ? run.graph.nodes.filter(item => item.type === "inbox" && rows.get(item.id)?.status === "succeeded" &&
      (standups.has(item.id) || isSampleInboxRun(run))).map(item => item.id)
    : []
  const node = run?.graph.nodes.find(item => item.id === (selected || details?.steps[0]?.node_id || run.graph.nodes[0]?.id))
  const step = node ? rows.get(node.id) : undefined
  const attempts = details?.attempts.filter(attempt => attempt.node_id === node?.id) ?? []
  const manual = step && run?.dispatch === "manual" && !attempts.length && !["skipped", "blocked"].includes(step.status)
  const started = events.find(event => event.node_id === node?.id && event.status === "running")
  const again = () => setRetry(value => value + 1)

  return <div className="run-details">
    {error && <div className="run-message" role="alert">{error}<button onClick={again}>Retry details</button></div>}
    {!details && !error && <p className="run-message" role="status">Loading run details</p>}
    {run && <>
      <div className="run-summary">
        <div>
          <strong>Version {run.number}</strong><span> · {run.dry_run ? "Dry run" : titleFor(run.mode)} · {id.slice(0, 8)}</span>
          <p><time dateTime={run.created_at}>{formatDate(run.created_at)}</time></p>
        </div>
        <div className="run-summary-actions">
          <span className="run-status" data-status={status} role="status">{status && titleFor(status)}</span>
          <button onClick={replay} disabled={busy || !status || isActive(status)}>Replay</button>
        </div>
        {run.replay_of && <button className="run-original" onClick={() => selectRun(run.replay_of!)}>
          <Link2 size={16} />Original run {run.replay_of.slice(0, 8)}
        </button>}
        {run.error_code && <p className="run-error">{titleFor(run.error_code)}</p>}
        {run.warnings.map(warning => <p key={warning} className="run-error">{warning}</p>)}
      </div>
      {inboxNodes.length > 0 && <InboxApproval runId={id} nodes={inboxNodes} version={run.number}
        standups={standups} localDay={localDay} />}
      <div className="run-step-grid">
        <section className="run-steps" aria-label="Steps">
          <h3>Steps</h3>
          <select className="run-step-picker" aria-label="Selected step" value={node?.id}
            onChange={event => setSelected(event.target.value)}>
            {run.graph.nodes.map(item => <option key={item.id} value={item.id}>
              {titleFor(item.type)} · {item.id} · {titleFor(rows.get(item.id)?.status ??
                (details?.attempts.some(a => a.node_id === item.id && a.status === "active") ? "running" : "pending"))}
            </option>)}
          </select>
          <ol>{run.graph.nodes.map(item => {
            const state = rows.get(item.id)?.status
              ?? (details?.attempts.some(attempt => attempt.node_id === item.id && attempt.status === "active") ? "running" : "pending")
            return <li key={item.id}><button aria-pressed={node?.id === item.id} onClick={() => setSelected(item.id)}>
              <StepIcon type={item.type} size={19} />
              <span>{titleFor(item.type)}<small>{item.id}</small></span>
              <small data-status={state}>{titleFor(state)}</small>
            </button></li>
          })}</ol>
        </section>
        {node && <section className="run-step-detail" aria-label="Step details">
          <h3>{titleFor(node.type)}</h3>
          <section className="run-facts" aria-label="Step output">
            <h4>Output{step?.port && <small>{step.port}</small>}</h4>
            {step?.error_code && <p className="run-error">{titleFor(step.error_code)}</p>}
            {step?.warnings.map(warning => <p key={warning} className="run-error">{warning}</p>)}
            {step?.narrative && <p>{step.narrative}</p>}
            {step?.output != null ? <pre>{json(step.output)}</pre> : <p>No output recorded</p>}
            {step && Object.entries(step.usage ?? {}).some(([, value]) => value != null && value !== 0) &&
              <dl className="run-definitions">{Object.entries(step.usage).filter(([, value]) => value != null)
                .map(([key, value]) => <div key={key}><dt>{titleFor(key)}</dt><dd>{value}</dd></div>)}</dl>}
          </section>
          {step && <StepSources key={step.node_id} step={step} run={run} inbox={node.type === "inbox"} />}
          <section className="run-facts" aria-label="Attempts">
            <h4>Attempts</h4>
            {!attempts.length && !manual && <p>No attempts recorded</p>}
            {manual && <div className="run-attempt">
              <strong>Attempt 1 · Manual · {titleFor(step.status)}</strong>
              <dl className="run-definitions">
                  {started && <div><dt>Started</dt><dd>{clock(started.created_at)}</dd></div>}
                  <div><dt>Finished</dt><dd>{clock(step.created_at)}</dd></div>
                <div><dt>Input digest</dt><dd><code>{step.input_digest}</code></dd></div>
              </dl>
            </div>}
            {attempts.map(attempt => <div className="run-attempt" key={attempt.number}>
              <strong>Attempt {attempt.number} · {titleFor(attempt.status)}</strong>
              {attempt.error_code && <p className="run-error">{titleFor(attempt.error_code)}</p>}
              <dl className="run-definitions">
                <div><dt>Started</dt><dd>{clock(attempt.started_at)}</dd></div>
                <div><dt>Heartbeat</dt><dd>{clock(attempt.heartbeat_at)}</dd></div>
                <div><dt>Lease until</dt><dd>{clock(attempt.lease_until)}</dd></div>
                <div><dt>Deadline</dt><dd>{clock(attempt.deadline_at)}</dd></div>
                {attempt.finished_at && <div><dt>Finished</dt><dd>{clock(attempt.finished_at)}</dd></div>}
                <div><dt>Input digest</dt><dd><code>{attempt.input_digest}</code></dd></div>
              </dl>
            </div>)}
          </section>
        </section>}
      </div>
    </>}
    <section className="run-timeline" aria-label="Run events">
      <header><h3>Run events</h3><span role="status">{stream}</span></header>
      {(stream === "Stream unavailable" || stream === "Reconnecting") && <button onClick={again}>Reconnect</button>}
      {!events.length && <p className="run-message">{stream === "Complete" ? "No events recorded" : "Waiting for events"}</p>}
      {events.length > 0 && <ol>{events.map(event => <li key={event.sequence} data-sequence={event.sequence}>
        <time dateTime={event.created_at}>{clock(event.created_at)}</time>
        <span>{event.node_id ?? "Run"} <strong>{titleFor(event.status)}</strong>
          {event.error_code && <small className="run-error">{titleFor(event.error_code)}</small>}
          {event.warnings.map(warning => <small key={warning}>{warning}</small>)}
        </span>
      </li>)}</ol>}
    </section>
  </div>
}
