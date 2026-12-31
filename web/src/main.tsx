import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import { createRoot } from "react-dom/client"
import { Activity, Check, ChevronDown, Menu, Plus, Redo2, Undo2, X } from "lucide-react"
import daily from "../../examples/daily.json"
import { api, RequestFailure } from "./api"
import { Canvas } from "./Canvas"
import type { Catalog, Draft, Graph, Link, NodeSpec, Position, Snapshot, Source, Workflow } from "./contracts"
import { createStep, linkIssue, positions, removeStep, specification } from "./graph"
import { Inspector, Palette } from "./Panels"
import { RunInspector } from "./RunInspector"
import { Templates } from "./Templates"
import { asProblem, DraftSession } from "./session"
import "@xyflow/react/style.css"
import "./style.css"
import "./motion.css"

const narrow = () => matchMedia("(max-width: 900px)").matches
const lastWorkflow = "nexus.lastWorkflow"
const library = () => Promise.all([api.catalog(), api.workflows(), api.sources()])

function template(kind: string): Snapshot {
  if (kind !== "daily") {
    const config: Record<string, string> = kind === "manual" ? { output: "NoteList" } : {}
    const graph: Graph = { schemaVersion: 1, nodes: [{ id: "start", type: kind, version: 1, config }], edges: [] }
    return { graph, layout: { start: { x: 0, y: 0 } } }
  }
  const compact = narrow()
  const grid = [[0, 1], [1, 0], [1, 2], [2, 0], [3, 0], [4, 1], [5, 1], [6, 1], [7, 1]]
  const layout = Object.fromEntries(daily.nodes.map(({ id }, index) => {
    const [col, row] = grid[index]
    return [id, compact ? { x: row * 110, y: col * 94 } : { x: col * 222, y: row * 135 }]
  }))
  return { graph: daily as Graph, layout }
}

type Workspace = { catalog: Catalog; sources: Source[]; session: DraftSession; openError?: string }

async function openWorkspace(id?: string, initial?: DraftSession): Promise<Workspace> {
  const [catalog, list, sources] = await library()
  if (initial) return { catalog, sources, session: initial }
  const choice = id ?? list.find(w => w.id === sessionStorage.getItem(lastWorkflow))?.id
    ?? list.find(w => w.id === localStorage.getItem(lastWorkflow))?.id ?? list[0]?.id
  const example = () => new DraftSession("Daily briefing", template("daily"))
  if (choice) {
    try {
      const draft = await api.draft(choice)
      return { catalog, sources, session: new DraftSession(draft.name, draft) }
    } catch (e) {
      if (id) throw e
      return {
        catalog, sources, session: example(),
        openError: asProblem(e).message,
      }
    }
  }
  return { catalog, session: example(), sources }
}

function WorkflowDialog({ onPick, onInstall, sources, workflow, workflowName, close, initialMessage }: {
  onPick: (id?: string, create?: { name: string; kind: string }) => Promise<void>
  onInstall: (draft: Draft, sources: Source[]) => void
  sources: Source[]
  workflow: string | undefined
  workflowName: string
  close: () => void
  initialMessage?: string
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [items, setItems] = useState<Workflow[]>()
  const [message, setMessage] = useState(initialMessage ?? "")
  const [busy, setBusy] = useState(false)
  const [templates, setTemplates] = useState(false)
  const templateEntry = useRef<HTMLButtonElement>(null)
  const title = useRef<HTMLHeadingElement>(null)
  const [name, setName] = useState("")
  const [kind, setKind] = useState("schedule")
  useEffect(() => {
    dialog.current?.showModal()
    api.workflows().then(setItems).catch(e => setMessage(asProblem(e).message))
  }, [])
  async function pick(id?: string) {
    setBusy(true)
    try {
      await onPick(id, id ? undefined : { name: name.trim(), kind })
    } catch (e) {
      setMessage(asProblem(e).message)
      setBusy(false)
    }
  }
  return <dialog className={templates ? "templates-dialog" : undefined} ref={dialog}
    onCancel={event => { if (busy) event.preventDefault() }} onClose={close} aria-labelledby="workflow-dialog-title">
    <div className="dialog-heading"><h2 id="workflow-dialog-title" tabIndex={-1} ref={title}>{templates ? "Templates" : "Workflows"}</h2>
      <button aria-label="Close" disabled={busy} onClick={() => dialog.current?.close()}><X /></button></div>
    {templates ? <Templates workflow={workflow} workflowName={workflowName} onInstall={onInstall} sources={sources}
      busy={busy} setBusy={setBusy}
      back={() => { setTemplates(false); requestAnimationFrame(() => templateEntry.current?.focus()) }} /> : <>
    {message && <p role="alert">{message}</p>}
    <div className="library">
      {items?.map(w => <button key={w.id} disabled={busy} onClick={() => pick(w.id)}>
        <span>{w.name}</span><small>Rev {w.revision} · {w.id.slice(0, 6)}</small>
      </button>)}
      {!items?.length && !message && <p>{items ? "No saved workflows yet" : "Loading workflows"}</p>}
    </div>
    <form onSubmit={event => { event.preventDefault(); if (!busy && name.trim()) void pick() }}>
      <h3>New workflow</h3>
      <label>Name<input value={name} onChange={event => setName(event.target.value)} required maxLength={128} /></label>
      <label>Start with<select value={kind} onChange={event => setKind(event.target.value)}>
        <option value="schedule">Schedule</option><option value="manual">Manual trigger</option>
        <option value="daily">Daily briefing</option>
      </select></label>
      <button className="accent" disabled={busy || !name.trim()}><Plus />Create workflow</button>
    </form>
    <button className="templates-entry" ref={templateEntry} disabled={busy}
      onClick={() => { setTemplates(true); requestAnimationFrame(() => title.current?.focus()) }}>Templates <ChevronDown size={16} /></button>
    </>}
  </dialog>
}

function Editor({ catalog, session, sources, replace, openError }: Workspace & { replace: (value: Workspace) => void }) {
  const state = useSyncExternalStore(session.subscribe, session.read)
  const { doc, identity, saving, pending, dirty, result, error } = state
  const { graph } = doc
  const [selected, setSelected] = useState<string | undefined>(() => narrow() ? undefined : graph.nodes.find(n => n.id === "waiting")?.id)
  const [edge, setEdge] = useState<number>()
  const [palette, setPalette] = useState(!narrow())
  const [dialog, setDialog] = useState(!!openError)
  const [showRuns, setShowRuns] = useState(false)
  const [busy, setBusy] = useState(false)
  const [invalid, setInvalid] = useState(false)
  const [warning, setWarning] = useState("")
  const provisional = useRef<{ key: string; session: DraftSession } | null>(null)
  const active = graph.nodes.find(n => n.id === selected)
  const issue = warning || error?.message
  const conflict = error?.code === "stale_revision"
  const disabled = busy || !!pending || dialog
  const blocked = disabled || invalid
  const coords = positions(doc)
  const faulty = error?.edge_index
  const rejected = faulty === undefined ? undefined : graph.edges[faulty]
  const currentEdge = edge === undefined ? undefined : graph.edges[edge]
  const status = saving ? "Saving" : dirty ? "Unsaved" : identity ? "Saved" : "Save"

  useEffect(() => {
    if (identity) {
      sessionStorage.setItem(lastWorkflow, identity.id)
      localStorage.setItem(lastWorkflow, identity.id)
    }
  }, [identity?.id])
  useEffect(() => {
    document.title = session.name + " · Nexus"
    document.documentElement.classList.add("is-ready")
    const media = matchMedia("(max-width: 900px)")
    function resize() { setPalette(!media.matches) }
    media.addEventListener("change", resize)
    return () => media.removeEventListener("change", resize)
  }, [session])
  useEffect(() => {
    function protect(e: BeforeUnloadEvent) {
      if (session.read().dirty || session.read().saving || session.read().pending || invalid || busy) {
        e.preventDefault()
        e.returnValue = true
      }
    }
    function saveHidden() {
      if (document.hidden && session.read().dirty && !session.read().error) void session.flush()
    }
    window.addEventListener("beforeunload", protect)
    document.addEventListener("visibilitychange", saveHidden)
    return () => {
      window.removeEventListener("beforeunload", protect)
      document.removeEventListener("visibilitychange", saveHidden)
    }
  }, [session, invalid, busy])

  function select(id?: string, index?: number) {
    if (blocked) return
    setSelected(id)
    setEdge(index)
    setWarning("")
    if (narrow()) setPalette(false)
  }

  function history(redo: boolean) {
    if (blocked) return
    setWarning("")
    setEdge(undefined)
    if (redo) session.redo()
    else session.undo()
  }

  function update(next: Snapshot) {
    try {
      session.edit(next)
      setWarning("")
      setEdge(undefined)
    } catch (e) {
      setWarning(asProblem(e).message)
    }
  }

  function move(id: string, point: Position) {
    if (blocked || !coords[id] || (coords[id].x === point.x && coords[id].y === point.y)) return
    update({ graph, layout: { ...coords, [id]: point } })
  }

  function connect(link: Link) {
    if (blocked) return
    const reason = linkIssue(graph, link, catalog)
    if (reason) return setWarning(reason)
    update({ layout: coords, graph: { ...graph, edges: [...graph.edges, link] } })
  }

  function add(spec: NodeSpec) {
    if (blocked) return
    if (graph.nodes.length >= catalog.max_nodes) return setWarning("Node limit reached")
    try {
      const step = createStep(spec, graph, sources)
      const next = { ...graph, nodes: [...graph.nodes, step] }
      const anchor = coords[selected ?? graph.nodes.at(-1)!.id] ?? { x: 0, y: 0 }
      const point = { x: anchor.x + 222, y: anchor.y }
      while (Object.values(coords).some(p => Math.abs(p.x - point.x) < 190 && Math.abs(p.y - point.y) < 105)) {
        point.y += 136
      }
      update({ graph: next, layout: { ...coords, [step.id]: point } })
      select(step.id)
    } catch (e) {
      setWarning((e as Error).message)
    }
  }

  function remove(id?: string, index?: number) {
    if (blocked) return
    if (index !== undefined) {
      update({ layout: coords, graph: { ...graph, edges: graph.edges.filter((_, i) => i !== index) } })
    } else if (id) {
      try {
        update(removeStep(doc, id))
        select()
      } catch (e) { setWarning((e as Error).message) }
    }
  }

  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (dialog || showRuns || e.defaultPrevented || (e.target as HTMLElement)?.closest("input,select,textarea,[contenteditable]")) return
      const key = e.key.toLowerCase()
      if (key === "escape") select()
      else if ((e.ctrlKey || e.metaKey) && (key === "z" || key === "y")) history(e.shiftKey || key === "y")
      else if (key === "delete" && (active || currentEdge)) remove(active?.id, edge)
      else return
      e.preventDefault()
    }
    window.addEventListener("keydown", keys)
    return () => window.removeEventListener("keydown", keys)
  })

  async function browse() {
    setBusy(true)
    try {
      if (!dirty && !saving || await session.flush()) setDialog(true)
    } finally { setBusy(false) }
  }

  async function open(id?: string, create?: { name: string; kind: string }) {
    let initial: DraftSession | undefined
    if (create) {
      const { name, kind } = create
      const key = kind + ":" + name
      const copy = kind === "copy"
      const previous = provisional.current
      if (!previous || previous.key !== key) {
        provisional.current = { key, session: new DraftSession(name, copy ? doc : template(kind)) }
      }
      initial = provisional.current!.session
    }
    const next = await openWorkspace(id, initial)
    if (initial && create?.kind === "copy") {
      const previous = initial.read().doc
      if (previous.graph !== doc.graph || previous.layout !== doc.layout) initial.edit(doc)
    }
    if (initial && !(await initial.flush())) {
      throw new RequestFailure(initial.read().error ?? { code: "create_failed", message: "Cannot create workflow" })
    }
    replace(next)
  }

  async function resolveConflict(copy: boolean) {
    if (!identity || busy) return
    if (!copy && dirty && !confirm("Discard local changes and load the saved revision?")) return
    setBusy(true)
    try {
      if (copy) await open(undefined, { name: session.name.slice(0, 118) + " (copy)", kind: "copy" })
      else await open(identity.id)
    } catch (e) { setWarning(asProblem(e).message) }
    finally { setBusy(false) }
  }

  function submit(action: "publish" | "validate") {
    setWarning("")
    setEdge(undefined)
    void session.submit(action)
  }

  return <main className={"sheet" + (palette ? " with-palette" : "")}>
    <header className="sheet-header"><div className="command-bar">
      <div className="brand"><img src="/editor/mark.svg" alt="" />Nexus</div>
      <button className="switch" aria-label="Workflows" onClick={browse} disabled={blocked || conflict}>
        <Menu className="menu-icon" /><span>{session.name}</span><ChevronDown className="chevron" />
      </button>
      <span className="draft">Draft</span>
      <button className="save" aria-label="Save draft" title="Save draft" disabled={blocked || saving || conflict}
        onClick={() => void session.flush()}>{status === "Saved" && <Check />}{status}</button>
      <div className="history">
        <button aria-label="Undo" title="Undo" disabled={blocked || !state.canUndo} onClick={() => history(false)}><Undo2 /></button>
        <button aria-label="Redo" title="Redo" disabled={blocked || !state.canRedo} onClick={() => history(true)}><Redo2 /></button>
      </div>
      <button className="validate" onClick={() => submit("validate")} disabled={blocked || conflict}>
        {pending === "validate" ? "Checking" : "Validate"}
      </button>
      <button className="accent" onClick={() => submit("publish")} disabled={blocked || conflict}>
        {pending === "publish" ? "Publishing" : "Publish"}
      </button>
    </div></header>
    <div className="title-row">
      <h1 title={session.name}>{session.name}</h1>
      <div className="title-actions">
        {(!palette || narrow()) && <button className="add-button" disabled={blocked} onClick={() => {
          if (narrow()) select()
          setPalette(!palette)
        }}><Plus />Add node</button>}
        <button className="run-inspector-open" type="button" aria-label="Run Inspector" aria-haspopup="dialog"
          disabled={disabled} onClick={() => setShowRuns(true)}><Activity /><span>Run Inspector</span></button>
      </div>
    </div>
    <div className="workspace">
      <Canvas doc={doc} catalog={catalog} selected={selected} edge={edge} faulty={faulty} disabled={blocked}
        onMove={move} onSelect={select} onConnect={connect} onDelete={remove} />
      {palette && <aside className="palette-slot" aria-label="Node palette">
        <Palette catalog={catalog} sources={sources} doc={doc} onAdd={add} onClose={() => setPalette(false)} disabled={blocked} />
      </aside>}
      {active && <aside className="inspector-slot" aria-label="Node settings">
        <Inspector key={active.id} step={active} spec={specification(catalog, active)!} sources={sources}
          doc={doc} catalog={catalog} disabled={disabled} onInvalid={setInvalid}
          onChange={step => update({ layout: coords, graph: { ...graph, nodes: graph.nodes.map(n => n.id === step.id ? step : n) } })}
          onDelete={() => remove(active.id)} onConnect={connect} onUnlink={i => remove(undefined, i)}
          onClose={() => { setInvalid(false); setSelected(undefined); setWarning("") }} />
      </aside>}
      {currentEdge && <div className="edge-info">
        <span>{currentEdge.from} → {currentEdge.to}</span>
        <button disabled={blocked} onClick={() => remove(undefined, edge)}>Disconnect</button>
        <button aria-label="Close connection" onClick={() => select()}><X /></button>
      </div>}
      {(issue || result) && <div role={issue ? "alert" : "status"} className={"notice" + (issue ? " problem" : "")}>
        <span>
          {!warning && error?.node_id && !rejected && <strong>{error.node_id} · </strong>}
          {issue || result?.text}
          {!warning && rejected && <small className="bad-link">{rejected.from} → {rejected.to}</small>}
        </span>
        {!warning && rejected && <button disabled={blocked} onClick={() => remove(undefined, faulty)}>Disconnect</button>}
        {conflict ? <>
          <button onClick={() => resolveConflict(true)} disabled={blocked}>Save a copy</button>
          <button onClick={() => resolveConflict(false)} disabled={blocked}>Reload</button>
        </> : error && dirty ? <button disabled={blocked} onClick={() => void session.flush()}>Retry</button> : null}
        {warning && <button aria-label="Dismiss" onClick={() => setWarning("")}><X /></button>}
      </div>}
    </div>
    {dialog && <WorkflowDialog initialMessage={openError && !identity ? "Could not open the saved draft. " + openError : undefined}
      workflow={identity?.id} workflowName={session.name} sources={sources}
      onInstall={(draft, freshSources) => replace({ catalog, sources: freshSources, session: new DraftSession(draft.name, draft) })}
      onPick={open} close={() => setDialog(false)} />}
    {showRuns && <RunInspector workflow={identity?.id} name={session.name} close={() => setShowRuns(false)} />}
  </main>
}

function App() {
  const [workspace, setWorkspace] = useState<Workspace>()
  const [message, setMessage] = useState("")
  const [serial, setSerial] = useState(0)
  function replace(next: Workspace) {
    setSerial(n => n + 1)
    setWorkspace(next)
  }
  useEffect(() => { openWorkspace().then(replace).catch(e => setMessage(asProblem(e).message)) }, [])
  if (message) return <main className="opening"><h1>Nexus</h1><p role="alert">{message}</p>
    <button onClick={() => location.reload()}>Retry</button></main>
  if (!workspace) return <div className="opening" role="status">Nexus</div>
  return <Editor key={serial} {...workspace} replace={replace} />
}

createRoot(document.getElementById("root")!).render(<App />)
