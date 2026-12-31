import { useEffect, useRef, useState } from "react"
import { ArrowLeft, Download, FileUp, Plus } from "lucide-react"
import { api, encode, RequestFailure } from "./api"
import type { Draft, Published, Source, WorkflowTemplate } from "./contracts"
import { StepIcon, titleFor } from "./icons"
import { asProblem } from "./session"
import { availableSources, bindingIssue, readTemplate } from "./template-records"
import "./templates.css"

type Props = {
  workflow?: string
  workflowName: string
  sources: Source[]
  onInstall: (draft: Draft, sources: Source[]) => void
  busy: boolean
  setBusy: (busy: boolean) => void
  back: () => void
}

function download(template: WorkflowTemplate, version: string) {
  const url = URL.createObjectURL(new Blob([encode(template) + "\n"], { type: "application/json" }))
  const anchor = document.createElement("a")
  anchor.href = url
  anchor.download = "nexus-template-v" + version + ".json"
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function Templates({ workflow, workflowName, sources, onInstall, busy, setBusy, back }: Props) {
  const [preview, setPreview] = useState<{ template: WorkflowTemplate; name: string }>()
  const [name, setName] = useState("")
  const [bindings, setBindings] = useState<Record<string, string>>({})
  const [localSources, setLocalSources] = useState(sources)
  const [sourceError, setSourceError] = useState("")
  const [sourceLoading, setSourceLoading] = useState(true)
  const [versions, setVersions] = useState<Published[]>()
  const [version, setVersion] = useState("")
  const [versionError, setVersionError] = useState("")
  const [load, setLoad] = useState(0)
  const [command, setCommand] = useState<{ message: string; preview?: boolean }>()
  const [error, setError] = useState<{ message: string; path?: string; repair?: boolean }>()
  const [notice, setNotice] = useState("")
  const active = useRef(true)
  const inFlight = useRef(false)
  const input = useRef<HTMLInputElement>(null)
  const previewTitle = useRef<HTMLHeadingElement>(null)
  const chosenVersion = versions?.find(item => item.id === version)
  const issue = preview ? bindingIssue(preview.template.slots, bindings) : ""
  const locked = busy || !!command

  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])

  useEffect(() => {
    let active = true
    api.sources().then(rows => { if (active) setLocalSources(rows) })
      .catch(error => { if (active) setSourceError(asProblem(error).message) })
      .finally(() => { if (active) setSourceLoading(false) })
    if (workflow) api.versions(workflow).then(rows => {
      if (!active) return
      setVersions(rows)
      setVersion(rows[0]?.id ?? "")
    }).catch(error => { if (active) setVersionError(asProblem(error).message) })
    return () => { active = false }
  }, [load, workflow])

  useEffect(() => { if (preview) previewTitle.current?.focus() }, [preview])

  function retry() {
    setVersionError("")
    setSourceError("")
    setSourceLoading(true)
    setLoad(previous => previous + 1)
  }

  async function perform(message: string, action: () => Promise<void>, scope?: "preview" | "import") {
    if (inFlight.current) return
    inFlight.current = true
    if (!scope) setBusy(true)
    setCommand({ message, preview: !!scope })
    setError(undefined)
    setNotice("")
    try { await action() }
    catch (error) {
      const problem = asProblem(error)
      const repair = scope === "import" && error instanceof RequestFailure && error.status === 422
      if (active.current) setError({
        message: problem.message || "Nexus could not process this template",
        path: repair ? problem.path : undefined,
        repair,
      })
    } finally {
      inFlight.current = false
      if (active.current) {
        setCommand(undefined)
        if (!scope) setBusy(false)
      }
    }
  }

  function inspect(template: WorkflowTemplate, title: string) {
    if (!active.current) return
    setPreview({ template, name: title })
    setName(title.slice(0, 128))
    setBindings({})
  }

  function importFile(file: File) {
    setPreview(undefined)
    void perform("Checking template file", async () => {
      const validated = await api.previewTemplate(await readTemplate(file))
      inspect(validated, file.name.replace(/\.json$/i, "").trim() || "Imported workflow")
    }, "import")
  }

  async function install(template: WorkflowTemplate, draftName: string) {
    const fingerprint = await crypto.subtle.digest("SHA-256",
      new TextEncoder().encode(encode({ template, name: draftName, bindings: Object.entries(bindings).sort() })))
    const storage = "nexus.templateInstall." + Array.from(new Uint8Array(fingerprint), value => value.toString(16).padStart(2, "0")).join("")
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID()
    sessionStorage.setItem(storage, key)
    try {
      const draft = await api.installTemplate(template, draftName, bindings, key)
      sessionStorage.removeItem(storage)
      onInstall(draft, localSources)
    } catch (error) {
      if (error instanceof RequestFailure && error.status && error.status < 500) sessionStorage.removeItem(storage)
      throw error
    }
  }

  return <div className="template-tools">
    <button className="template-back" disabled={busy} onClick={back}><ArrowLeft size={16} />Back to workflows</button>
    <div className="template-choices">
      <button disabled={locked} onClick={() => {
        setPreview(undefined)
        void perform("Loading Standup", async () => inspect(await api.standupTemplate(), "Standup"), "preview")
      }}><StepIcon type="standup" size={18} />Preview Standup</button>
      <button disabled={locked} onClick={() => input.current?.click()}><FileUp size={18} />Import JSON</button>
      <input type="file" accept=".json,application/json" aria-label="Template JSON file" ref={input}
        disabled={locked} hidden onChange={event => {
          const file = event.currentTarget.files?.[0]
          event.currentTarget.value = ""
          if (file) importFile(file)
        }} />
    </div>
    {command?.preview ? <div className="template-preview template-preview-loading">
      <p role="status">{command.message}</p>
      <div className="template-placeholder" aria-hidden="true">
        <span /><span /><span /><span />
      </div>
    </div> : command && <p className="template-message" role="status">{command.message}</p>}
    {notice && <p className="template-message" role="status">{notice}</p>}
    {error && <div className="template-message" role="alert">
      <p>{error.message}{error.path && <> · <code>{error.path}</code></>}</p>
      {error.repair && <p>Fix the JSON and choose the file again</p>}
    </div>}
    {preview && <section className="template-preview" aria-labelledby="template-preview-title">
      <header>
        <h3 id="template-preview-title" ref={previewTitle} tabIndex={-1}>{preview.name}</h3>
        <span>JSON format v{preview.template.version}</span>
      </header>
      <ul className="template-steps" aria-label="Node dependencies">
        {preview.template.graph.nodes.map(step => <li key={step.id}>
          <StepIcon type={step.type} size={16} />{titleFor(step.type)} <small>v{step.version}</small>
        </li>)}
      </ul>
      <form onSubmit={event => {
        event.preventDefault()
        if (!issue && name.trim()) void perform("Creating draft", () => install(preview.template, name.trim()))
      }}>
        <fieldset>
          <legend>Source slots</legend>
          {sourceLoading && !!preview.template.slots.length && <p role="status">Loading local sources</p>}
          {sourceError && !!preview.template.slots.length && <div role="alert">{sourceError}
            <button type="button" disabled={busy} onClick={retry}>Retry sources</button>
          </div>}
          {!preview.template.slots.length && <p>No source connections needed</p>}
          {preview.template.slots.map(slot => {
            const choices = availableSources(localSources, slot)
            return <label key={slot.id}><span>{titleFor(slot.kind)} <small>{slot.id}</small></span>
              <select value={Object.hasOwn(bindings, slot.id) ? bindings[slot.id] : ""} disabled={busy || sourceLoading}
                onChange={event => {
                  const source = event.target.value
                  setBindings(current => {
                    const next = { ...current, [slot.id]: source }
                    if (!source) delete next[slot.id]
                    return next
                  })
                }}>
                <option value="">{slot.required ? "Choose a local source" : "Sample input"}</option>
                {choices.map(source => <option key={source.id} value={source.id}>{source.id}</option>)}
              </select>
              {!choices.length && !sourceLoading && <small className="template-slot-note">No local {slot.kind} sources available</small>}
            </label>
          })}
          {issue && <p>{issue}</p>}
        </fieldset>
        <label>Draft name<input maxLength={128} required disabled={busy} value={name} onChange={event => setName(event.target.value)} /></label>
        <button className="accent" disabled={busy || !!issue || !name.trim()}><Plus size={18} />Create draft</button>
      </form>
    </section>}
    <section className="template-export" aria-labelledby="template-export-title">
      <h3 id="template-export-title">Export template</h3>
      {!workflow || versions?.length === 0 ? <p>Publish a workflow version to export it</p> :
        versionError ? <div role="alert">{versionError}<button disabled={locked} onClick={retry}>Retry versions</button></div> :
        !versions ? <p role="status">Loading published versions</p> : <>
          <p>{workflowName} · Workflow structure and settings only</p>
          <div className="template-export-controls">
            <label>Published version<select value={version} disabled={locked} onChange={event => setVersion(event.target.value)}>
              {versions.map(item => <option value={item.id} key={item.id}>{item.number}</option>)}
            </select></label>
            <button disabled={locked || !chosenVersion} onClick={() => {
              if (!chosenVersion) return
              void perform("Exporting template", async () => {
                download(await api.exportTemplate(chosenVersion.id), String(chosenVersion.number))
                setNotice("Template JSON downloaded")
              })
            }}><Download size={18} />Download JSON</button>
          </div>
        </>}
    </section>
  </div>
}
