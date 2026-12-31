import { useEffect, useRef, useState } from "react"
import { GitCompare, Inbox, Play, X } from "lucide-react"
import { api, RequestFailure } from "./api"
import type { Published, Run, VersionComparison } from "./contracts"
import { titleFor } from "./icons"
import { formatDate, RunDetails } from "./RunDetails"
import { asProblem } from "./session"
import "./run-inspector.css"

function VersionOptions({ versions }: { versions: Published[] }) {
  return versions.map(version => <option key={version.id} value={version.id}>
    Version {version.number} · Draft rev {version.draft_revision}
  </option>)
}

const sampleDays = Array.from({ length: 7 }, (_, index) => "2026-01-" + String(index + 5).padStart(2, "0"))

function VersionCompare({ versions }: { versions: Published[] }) {
  const [from, setFrom] = useState(versions[1]?.id ?? "")
  const [to, setTo] = useState(versions[0]?.id ?? "")
  const [result, setResult] = useState<VersionComparison>()
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  async function compare() {
    setError("")
    setResult(undefined)
    setBusy(true)
    try { setResult(await api.compare(from, to)) }
    catch (problem) { setError(asProblem(problem).message) }
    finally { setBusy(false) }
  }
  const changes = result && [
    ["Added steps", result.nodes_added],
    ["Removed steps", result.nodes_removed],
    ["Changed steps", result.nodes_changed],
    ["Added links", result.edges_added.map(pair => pair.join(" → "))],
    ["Removed links", result.edges_removed.map(pair => pair.join(" → "))],
  ] as const
  if (versions.length < 2) return <p className="run-message">Publish another version to compare changes</p>
  return <section className="run-comparison" aria-label="Version comparison">
    <div className="run-controls">
      <label>From version<select value={from} disabled={busy} onChange={event => {
        setFrom(event.target.value)
        setResult(undefined)
        setError("")
      }}><VersionOptions versions={versions} /></select></label>
      <label>To version<select value={to} disabled={busy} onChange={event => {
        setTo(event.target.value)
        setResult(undefined)
        setError("")
      }}><VersionOptions versions={versions} /></select></label>
      <button onClick={compare} disabled={busy || from === to}>{busy ? "Comparing" : "Compare"}</button>
    </div>
    {from === to && <p className="run-message">Select two different versions</p>}
    {error && <p className="run-message" role="alert">{error}</p>}
    {result && <div className="run-comparison-result">
      <dl className="run-definitions">
        <div><dt>Execution</dt><dd>{result.execution_changed ? "Changed" : "Identical"}</dd></div>
        <div><dt>Contracts</dt><dd>{result.contracts_changed ? "Changed" : "Identical"}</dd></div>
        <div><dt>Layout</dt><dd>{result.layout_changed ? "Changed" : "Identical"}</dd></div>
      </dl>
      {changes?.filter(([, values]) => values.length > 0).map(([label, values]) =>
        <div key={label}><h4>{label}</h4><ul>{values.map(value => <li key={value}>{value}</li>)}</ul></div>)}
    </div>}
  </section>
}

export function RunInspector({ workflow, name, close }: { workflow?: string; name: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [versions, setVersions] = useState<Published[]>()
  const [runs, setRuns] = useState<Run[]>()
  const [version, setVersion] = useState("")
  const [sampleDay, setSampleDay] = useState(sampleDays[1])
  const [selected, setSelected] = useState("")
  const [loadError, setLoadError] = useState("")
  const [actionError, setActionError] = useState("")
  const [command, setCommand] = useState<"dry-run" | "replay" | "sample-inbox">()
  const runningCommand = useRef(false)
  const busy = command !== undefined
  const [comparing, setComparing] = useState(false)
  const [reload, setReload] = useState(0)
  const preference = "nexus.lastRun." + workflow

  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    if (!workflow) return
    let active = true
    setLoadError("")
    Promise.all([api.versions(workflow), api.runs(workflow)]).then(([published, history]) => {
      if (!active) return
      setVersions(published)
      setRuns(history)
      setVersion(current => current || published[0]?.id || "")
      const last = sessionStorage.getItem(preference)
      setSelected(current => current || (history.some(run => run.run_id === last) ? last! : history[0]?.run_id ?? ""))
    }).catch(problem => { if (active) setLoadError(asProblem(problem).message) })
    return () => { active = false }
  }, [workflow, preference, reload])

  function choose(id: string) {
    setSelected(id)
    setActionError("")
    sessionStorage.setItem(preference, id)
  }

  function updateRun(run: Run) {
    setRuns(previous => {
      const list = previous ?? []
      if (list.some(item => item.run_id === run.run_id)) return list.map(item => item.run_id === run.run_id ? run : item)
      return [...list, run].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    })
  }

  async function launch(action: NonNullable<typeof command>) {
    const target = action === "replay" ? selected : version
    if (!target || runningCommand.current) return
    const keyName = "nexus.runCommand." + action + "." + target + (action === "sample-inbox" ? "." + sampleDay : "")
    const key = sessionStorage.getItem(keyName) ?? crypto.randomUUID()
    sessionStorage.setItem(keyName, key)
    runningCommand.current = true
    setCommand(action)
    setActionError("")
    try {
      const receipt = await (action === "sample-inbox" ? api.sampleInbox(target, sampleDay, key) :
        action === "dry-run" ? api.dryRun(target, key) : api.replay(target, key))
      sessionStorage.removeItem(keyName)
      choose(receipt.run_id)
    } catch (problem) {
      if (problem instanceof RequestFailure && problem.status && problem.status < 500) sessionStorage.removeItem(keyName)
      setActionError(asProblem(problem).message)
    } finally {
      runningCommand.current = false
      setCommand(undefined)
    }
  }

  return <dialog className="run-inspector" ref={dialog} onClose={close} aria-labelledby="run-inspector-title">
    <header className="run-inspector-heading">
      <div><h2 id="run-inspector-title">Run Inspector</h2><p>{name}</p></div>
      <button type="button" aria-label="Close Run Inspector" onClick={() => dialog.current?.close()}><X size={21} /></button>
    </header>
    <div className="run-inspector-body">
      {!workflow && <p className="run-message">Publish this workflow to run it</p>}
      {workflow && !versions && !loadError && <p className="run-message" role="status">Loading run history</p>}
      {loadError && <div className="run-message" role="alert">{loadError}
        <button onClick={() => setReload(value => value + 1)}>Retry history</button>
      </div>}
      {versions?.length === 0 && <p className="run-message">Publish this workflow to run it</p>}
      {!!versions?.length && <>
        <div className="run-controls">
          <label>Published version<select disabled={busy} value={version} onChange={event => {
            setVersion(event.target.value)
            setActionError("")
          }}><VersionOptions versions={versions} /></select></label>
          <button className="accent" onClick={() => void launch("dry-run")} disabled={busy || !version}><Play size={16} />Dry run</button>
          <button aria-expanded={comparing} onClick={() => setComparing(!comparing)}><GitCompare size={17} />Compare versions</button>
        </div>
        {comparing && <VersionCompare versions={versions} />}
      </>}
      {(!workflow || versions) && <section className="sample-inbox" aria-label="Sample Inbox">
        <div><h3>Sample Inbox</h3><p>Run the selected version with synthetic data and save the result to your local Inbox</p></div>
        <div className="run-controls">
          <label>Sample date<select disabled={busy || !version} value={sampleDay} onChange={event => {
            setSampleDay(event.target.value)
            setActionError("")
          }}>
            {sampleDays.map(day => <option value={day} key={day}>January {Number(day.slice(-2))}, 2026</option>)}
          </select></label>
          <button onClick={() => void launch("sample-inbox")} disabled={busy || !version}><Inbox size={17} />Create sample Inbox run</button>
        </div>
      </section>}
      {busy && <p className="run-message" role="status">{command === "sample-inbox" ? "Starting sample Inbox run" : "Starting run"}</p>}
      {actionError && <p className="run-message" role="alert">{actionError}</p>}
      {!!runs?.length && <label className="run-history">Run history
        <select value={selected} disabled={busy} onChange={event => choose(event.target.value)}>
          {selected && !runs.some(run => run.run_id === selected) &&
            <option value={selected}>Run {selected.slice(0, 8)}</option>}
          {runs.map(run => <option value={run.run_id} key={run.run_id}>
            {run.replay_of ? "Replay" : run.dry_run ? "Dry run" : "Run"} {run.run_id.slice(0, 8)} · v{run.number} · {titleFor(run.status)} · {formatDate(run.created_at)}
          </option>)}
        </select>
      </label>}
      {versions?.length && runs?.length === 0 && !selected ? <p className="run-message">No runs yet</p> : null}
      {selected && <RunDetails key={selected} id={selected} selectRun={choose} onRun={updateRun} busy={busy} replay={() => void launch("replay")} />}
    </div>
  </dialog>
}
