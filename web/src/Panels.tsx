import { useId, useRef, useState, type ReactNode, type Ref } from "react"
import { ChevronDown, Minus, Plus, Trash2, X } from "lucide-react"
import type { Catalog, Link, NodeSpec, Property, Snapshot, Source, Step } from "./contracts"
import { linkIssue, properties, sourcesFor, specification } from "./graph"
import { StepIcon, titleFor } from "./icons"
import "./panels.css"

type PanelContext = {
  catalog: Catalog
  doc: Snapshot
  sources: Source[]
  disabled: boolean
  onClose: () => void
}

type PaletteProps = PanelContext & { onAdd: (spec: NodeSpec) => void }
type InspectorProps = PanelContext & {
  step: Step
  spec: NodeSpec
  onChange: (step: Step) => void
  onDelete: () => void
  onConnect: (link: Link) => void
  onUnlink: (edgeIndex: number) => void
  onInvalid: (invalid: boolean) => void
}

const paletteGroups = [
  { title: "Sources", types: ["read_notes", "read_calendar"] },
  { title: "Transform", types: ["extract_tasks", "filter_waiting", "merge", "deduplicate"] },
  { title: "Output", types: ["compose_brief", "inbox"] },
]

function Fold({ title, open, onToggle, toggleRef, children }: {
  title: string
  open: boolean
  onToggle: () => void
  toggleRef?: Ref<HTMLButtonElement>
  children: ReactNode
}) {
  const id = useId()
  return (
    <>
      <button ref={toggleRef} className="panel-fold-toggle" type="button" aria-expanded={open} aria-controls={id} onClick={onToggle}>
        {title}<ChevronDown size={16} aria-hidden="true" />
      </button>
      <div className="panel-fold" id={id} data-open={open} inert={!open}>
        <div className="panel-fold-clip">{children}</div>
      </div>
    </>
  )
}

export function Palette({ catalog, sources, doc, onAdd, onClose, disabled }: PaletteProps) {
  const [groups, setGroups] = useState<Record<string, boolean>>({ "More nodes": false })
  const available = [...catalog.nodes].sort((a, b) => b.version - a.version)
  const usedTrigger = doc.graph.nodes.some(step => specification(catalog, step)?.trigger)
  const full = doc.graph.nodes.length >= catalog.max_nodes
  const preferred = new Set<NodeSpec>()
  const titleId = useId()

  function row(spec: NodeSpec, showVersion = false) {
    const blocked = needsGrant(spec) && !sourcesFor(spec, sources).length ? "No active source grant" :
      spec.trigger && usedTrigger ? "One trigger per workflow" : undefined
    return (
      <li key={spec.type + ":" + spec.version}>
        <button className="palette-node" type="button" disabled={disabled || full || !!blocked} onClick={() => onAdd(spec)}>
          <StepIcon type={spec.type} size={26} />
          <span>
            {titleFor(spec.type)}
            {showVersion && <small> Version {spec.version}</small>}
            {blocked && <small>{blocked}</small>}
          </span>
        </button>
      </li>
    )
  }

  function group(title: string, rows: ReactNode[]) {
    if (!rows.length) return null
    return (
      <div className="palette-group" key={title}>
        <Fold title={title} open={groups[title] ?? true}
          onToggle={() => setGroups(current => ({ ...current, [title]: !(current[title] ?? true) }))}>
          <ul>{rows}</ul>
        </Fold>
      </div>
    )
  }

  const mainGroups = paletteGroups.map(({ title, types }) => group(title, types.flatMap(type => {
    const existing = doc.graph.nodes.find(step => step.type === type)
    const versions = available.filter(spec => spec.type === type)
    const supported = versions.find(spec => !needsGrant(spec) || sourcesFor(spec, sources).length)
    const upstream = doc.graph.nodes.flatMap(node => specification(catalog, node)?.output_ports ?? [])
    const compatible = versions.find(candidate => candidate.input_ports.some(input =>
      upstream.some(output => output.data_type === input.data_type)) &&
      (!needsGrant(candidate) || sourcesFor(candidate, sources).length > 0))
    const spec = versions.find(candidate => candidate.version === existing?.version) ?? compatible ?? supported ?? versions[0]
    if (!spec) return []
    preferred.add(spec)
    return [row(spec)]
  })))
  const more = available.filter(spec => !preferred.has(spec))
  return (
    <aside className="editor-palette" aria-labelledby={titleId}>
      <header className="palette-heading">
        <h2 id={titleId}>Add node</h2>
        <button className="palette-close" type="button" aria-label="Close palette" onClick={onClose}><X size={16} /></button>
      </header>
      <div className="palette-scroll">
        {full && <p className="panel-note">Maximum of {catalog.max_nodes} nodes</p>}
        {!available.length && <p className="panel-note">No node types available</p>}
        {mainGroups}
        {group("More nodes", more.map(spec => row(spec, available.some(other => other !== spec && other.type === spec.type))))}
      </div>
    </aside>
  )
}

function needsGrant(spec: NodeSpec) {
  return properties(spec).some(([field, rule]) => field === "sourceRef" && rule.const === undefined)
}

function readInteger(raw: string, rule: Property): bigint | undefined {
  if (!/^\d+$/.test(raw)) return
  const value = BigInt(raw)
  if (value >= 1n && value > BigInt(Math.floor(rule.exclusiveMinimum ?? 0))) return value
}

function fieldTitle(field: string) {
  if (field === "sourceRef") return "Source"
  const words = field.replace(/[A-Z]/g, letter => " " + letter.toLowerCase())
  return words[0].toUpperCase() + words.slice(1)
}

function IntegerField({ field, rule, value, disabled, invalid, onInput }: {
  field: string
  rule: Property
  value: Step["config"][string] | undefined
  disabled: boolean
  invalid: string | undefined
  onInput: (text: string) => void
}) {
  const id = useId()
  const name = fieldTitle(field)
  const integer = invalid === undefined ? readInteger(String(value ?? ""), rule) : undefined
  const hasError = invalid !== undefined || integer === undefined
  const min = Math.max(1, Math.floor(rule.exclusiveMinimum ?? 0) + 1)
  const canDecrease = integer !== undefined && integer > BigInt(min)

  function adjust(amount: bigint) {
    if (integer !== undefined && integer + amount >= BigInt(min)) onInput(String(integer + amount))
  }

  return (
    <div className="inspector-field">
      <label htmlFor={id}>{name}</label>
      <div className="parameter-number">
        <button type="button" aria-label={"Decrease " + name.toLowerCase()}
          disabled={disabled} aria-disabled={!canDecrease} onClick={() => adjust(-1n)}>
          <Minus size={17} />
        </button>
        <input id={id} value={invalid ?? String(value ?? "")} type="text" inputMode="numeric"
          disabled={disabled} aria-invalid={hasError} aria-describedby={hasError ? id + "-error" : undefined}
          onChange={event => onInput(event.target.value)} />
        <button type="button" aria-label={"Increase " + name.toLowerCase()}
          disabled={disabled} aria-disabled={integer === undefined} onClick={() => adjust(1n)}>
          <Plus size={17} />
        </button>
      </div>
      {hasError && <p className="panel-error" id={id + "-error"} role="alert">Enter a whole number of {min} or more</p>}
    </div>
  )
}

function SourceField({ spec, sources, value, disabled, onChange }: {
  spec: NodeSpec
  sources: Source[]
  value: Step["config"][string] | undefined
  disabled: boolean
  onChange: (id: string) => void
}) {
  const id = useId()
  const active = sourcesFor(spec, sources)
  const current = active.find(source => source.id === value)
  return (
    <div className="inspector-field">
      <label htmlFor={id}>Source</label>
      <select id={id} disabled={disabled || !active.length} value={current?.id ?? ""}
        aria-invalid={!current} aria-describedby={!current ? id + "-error" : undefined}
        onChange={event => {
          const source = active.find(grant => grant.id === event.target.value)
          if (source) onChange(source.id)
        }}>
        {!current && <option value="" disabled>{active.length ? "Choose an active grant" : "No active grants"}</option>}
        {active.map(source => <option key={source.id} value={source.id}>{source.id}</option>)}
      </select>
      {!current && <p className="panel-error" id={id + "-error"}>This step needs an active source grant</p>}
    </div>
  )
}

function Connections({ step, spec, catalog, doc, disabled, onConnect, onUnlink }: InspectorProps) {
  const [open, setOpen] = useState(false)
  const [port, setPort] = useState("")
  const [from, setFrom] = useState("")
  const toggleRef = useRef<HTMLButtonElement>(null)
  const id = useId()
  const related = doc.graph.edges.flatMap((link, index) =>
    link.from.startsWith(step.id + ".") || link.to.startsWith(step.id + ".") ? [{ link, index }] : [],
  )
  const inputs = spec.input_ports.filter(input => !related.some(({ link }) =>
    link.to === step.id + "." + input.name || (spec.input_rule === "exactly_one" && link.to.startsWith(step.id + ".")),
  ))
  const input = inputs.find(candidate => candidate.name === port) ?? inputs[0]
  const to = input ? step.id + "." + input.name : ""
  const outputs = to ? doc.graph.nodes.flatMap(node =>
    (specification(catalog, node)?.output_ports ?? []).flatMap(output => {
      const endpoint = node.id + "." + output.name
      return linkIssue(doc.graph, { from: endpoint, to }, catalog) ? [] : [endpoint]
    }),
  ) : []
  const source = outputs.includes(from) ? from : ""

  return (
    <section className="inspector-connections">
      <Fold title="Connections" open={open} onToggle={() => setOpen(previous => !previous)} toggleRef={toggleRef}>
        {!related.length && <p className="panel-note">No connected ports</p>}
        <ul className="connection-list">
          {related.map(({ link, index }) => (
            <li key={link.from + ":" + link.to}>
              <span>{link.from}<br />→ {link.to}</span>
              <button type="button" disabled={disabled} onClick={() => {
                toggleRef.current?.focus()
                onUnlink(index)
              }}
                aria-label={"Disconnect " + link.from + " from " + link.to}><X size={15} /></button>
            </li>
          ))}
        </ul>
        {input && (
          <div className="connection-controls">
            <label htmlFor={id + "-input"}>Input port</label>
            <select id={id + "-input"} value={input.name} disabled={disabled} onChange={event => {
              setPort(event.target.value)
              setFrom("")
            }}>
              {inputs.map(candidate =>
                <option key={candidate.name} value={candidate.name}>{candidate.name} · {candidate.data_type}</option>,
              )}
            </select>
            <label htmlFor={id + "-output"}>Source port</label>
            <select id={id + "-output"} value={source} disabled={disabled || !outputs.length}
              onChange={event => setFrom(event.target.value)}>
              <option value="" disabled>{outputs.length ? "Choose an output" : "No compatible outputs"}</option>
              {outputs.map(endpoint => <option key={endpoint}>{endpoint}</option>)}
            </select>
            <button type="button" disabled={disabled || !source} onClick={() => {
              if (!linkIssue(doc.graph, { from: source, to }, catalog)) {
                toggleRef.current?.focus()
                onConnect({ from: source, to })
              }
              setFrom("")
            }}>Connect</button>
          </div>
        )}
      </Fold>
    </section>
  )
}

export function Inspector(props: InspectorProps) {
  return <StepInspector key={props.step.id + ":" + props.step.type + ":" + props.step.version} {...props} />
}

function StepInspector(props: InspectorProps) {
  const { step, spec, sources, doc, onChange, onDelete, onClose, disabled, onInvalid } = props
  const [invalid, setInvalid] = useState<Record<string, string | undefined>>({})
  const fields = properties(spec)
  const titleId = useId()

  function update(field: string, value: Step["config"][string]) {
    if (!disabled && value !== step.config[field]) onChange({ ...step, config: { ...step.config, [field]: value } })
  }

  function updateInteger(field: string, rule: Property, raw: string) {
    const integer = readInteger(raw, rule)
    const next = { ...invalid, [field]: integer === undefined ? raw : undefined }
    setInvalid(next)
    onInvalid(Object.values(next).some(value => value !== undefined))
    if (integer !== undefined) update(field, integer <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(integer) : integer)
  }

  return (
    <aside className="editor-inspector" aria-labelledby={titleId}>
      <button className="inspector-close" type="button" aria-label="Close inspector" onClick={onClose}><X size={14} /></button>
      <div className="inspector-scroll">
        <header className="inspector-heading">
          <StepIcon type={step.type} size={28} />
          <h2 id={titleId}>{titleFor(step.type)}</h2>
        </header>
        <section className="inspector-parameters" aria-label="Parameters">
          <h3>Parameters</h3>
          {fields.length === 0 && <p className="panel-note">No parameters for this node</p>}
          {fields.map(([field, rule]) => {
            if (rule.const !== undefined) {
              return <div key={field} className="inspector-field"><span>{fieldTitle(field)}</span><output>{rule.const}</output></div>
            }
            if (rule.type === "integer") {
              return <IntegerField key={field} field={field} rule={rule} value={step.config[field]}
                disabled={disabled} invalid={invalid[field]} onInput={raw => updateInteger(field, rule, raw)} />
            }
            if (field === "sourceRef" && rule.type === "string") {
              return <SourceField key={field} spec={spec} sources={sources} value={step.config[field]}
                disabled={disabled} onChange={value => update(field, value)} />
            }
            return <p className="panel-note" key={field}>{fieldTitle(field)} cannot be edited</p>
          })}
        </section>
        <Connections {...props} />
        <button className="inspector-delete" type="button" disabled={disabled || doc.graph.nodes.length < 2}
          onClick={onDelete}><Trash2 size={13} />Delete node</button>
      </div>
    </aside>
  )
}
