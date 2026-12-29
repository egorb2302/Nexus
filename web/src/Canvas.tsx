import { useEffect, useMemo, useRef, useState } from "react"
import {
  Handle, MarkerType, Position, ReactFlow, type Node, type NodeProps, type ReactFlowInstance,
} from "@xyflow/react"
import { Maximize, Minus, Plus } from "lucide-react"
import type { Catalog, Link, NodeSpec, Port, Position as Point, Snapshot, Step } from "./contracts"
import { positions, specification } from "./graph"
import { StepIcon, titleFor } from "./icons"

const width = 166
type Block = Node<{ step: Step; spec: NodeSpec; vertical: boolean; active: boolean }, "block">

function BlockView({ data, isConnectable }: NodeProps<Block>) {
  const { step, spec, vertical, active } = data
  function ports(items: Port[], input: boolean) {
    return items.map((p, index) => {
      const offset = (index + 1) * 100 / (items.length + 1) + "%"
      const side = vertical ? (input ? Position.Top : Position.Bottom) : (input ? Position.Left : Position.Right)
      const label = (input ? "Input " : "Output ") + p.name + " · " + p.data_type
      return <Handle key={side + p.name} id={p.name} type={input ? "target" : "source"}
        position={side} title={label} aria-label={label} isConnectable={isConnectable}
        style={vertical ? { left: offset } : { top: offset }} />
    })
  }
  return <div className={"step-box" + (active ? " is-selected" : "") + (vertical ? " vertical" : "")} data-kind={step.type} title={step.id + " · v" + step.version}>
    {ports(spec.input_ports, true)}
    <StepIcon type={step.type} size={34} />
    <span>{titleFor(step.type)}</span>
    {ports(spec.output_ports, false)}
  </div>
}

const nodeTypes = { block: BlockView }

type Props = {
  doc: Snapshot
  catalog: Catalog
  selected?: string
  edge?: number
  faulty?: number
  disabled: boolean
  onMove: (id: string, point: Point) => void
  onConnect: (link: Link) => void
  onSelect: (id?: string, edge?: number) => void
  onDelete: (id?: string, edge?: number) => void
}

export function Canvas({ doc, catalog, selected, edge, faulty, disabled, onMove, onConnect, onSelect, onDelete }: Props) {
  const container = useRef<HTMLDivElement>(null)
  const [flow, setFlow] = useState<ReactFlowInstance<Block>>()
  const [zoom, setZoom] = useState(1)
  const [drag, setDrag] = useState<{ id: string; position: Point }>()
  const layout = useMemo(() => positions(doc), [doc])
  const [vertical] = useState(() => {
    const all = Object.values(layout)
    const xs = all.map(p => p.x), ys = all.map(p => p.y)
    return Math.max(...ys) - Math.min(...ys) > Math.max(...xs) - Math.min(...xs)
  })
  const height = vertical ? 64 : 82
  const nodes = useMemo(() => doc.graph.nodes.map((step): Block => ({
    id: step.id, type: "block", width, height,
    position: drag?.id === step.id ? drag.position : layout[step.id],
    ariaLabel: titleFor(step.type) + " " + step.id,
    data: { step, spec: specification(catalog, step)!, vertical, active: selected === step.id },
  })), [doc, catalog, selected, layout, drag, vertical])
  const edges = useMemo(() => doc.graph.edges.flatMap((link, index) => {
    const [source, sourceHandle] = link.from.split(".")
    const [target, targetHandle] = link.to.split(".")
    const from = doc.graph.nodes.find(n => n.id === source)
    const to = doc.graph.nodes.find(n => n.id === target)
    if (!from || !to || !specification(catalog, from)?.output_ports.some(p => p.name === sourceHandle)
      || !specification(catalog, to)?.input_ports.some(p => p.name === targetHandle)) return []
    const color = faulty === index ? "#a03821" : edge === index ? "#213b2d" : "#7c985c"
    return {
      id: String(index), source, sourceHandle, target, targetHandle, type: "smoothstep",
      ariaLabel: link.from + " to " + link.to,
      style: { stroke: color, strokeWidth: edge === index || faulty === index ? 5 : 3.4 },
      markerEnd: { type: MarkerType.Arrow, width: 6, height: 6, color, strokeWidth: 3 },
      interactionWidth: 24,
    }
  }), [doc.graph, catalog, edge, faulty])

  function fit() {
    if (!container.current || !flow) return
    const surface = container.current.querySelector(".react-flow") ?? container.current
    const w = surface.clientWidth, h = surface.clientHeight
    const points = Object.values(layout)
    const x = points.map(p => p.x), y = points.map(p => p.y)
    const left = Math.min(...x), top = Math.min(...y)
    const bw = Math.max(...x) - left + width, bh = Math.max(...y) - top + height
    const inset = window.innerWidth > 900 && !vertical ? Math.min(h * 0.16, 110) : 0
    const z = Math.max(0.06, Math.min(1, (w - 42) / bw, (h - inset - (vertical ? 22 : 48)) / bh))
    void flow.setViewport({ x: (w - bw * z) / 2 - left * z, y: (h + inset - bh * z) / 2 - top * z, zoom: z })
  }

  const fitLatest = useRef(fit)
  fitLatest.current = fit
  const count = doc.graph.nodes.length
  useEffect(() => {
    if (!flow) return
    const observer = new ResizeObserver(() => fitLatest.current())
    observer.observe(container.current!)
    fitLatest.current()
    return () => observer.disconnect()
  }, [flow, count])

  return <div className="canvas" ref={container} onKeyDownCapture={e => {
    const nodeId = (e.target as HTMLElement).closest<HTMLElement>(".react-flow__node")?.dataset.id
    const edgeId = (e.target as HTMLElement).closest<HTMLElement>(".react-flow__edge")?.dataset.id
    if (!nodeId && !edgeId) return
    const index = edgeId === undefined ? undefined : Number(edgeId)
    if (e.key === "Enter" || e.key === " ") onSelect(nodeId, index)
    else if (e.key === "Delete" || e.key === "Backspace") onDelete(nodeId, index)
    else if (nodeId && ["ArrowRight", "ArrowLeft", "ArrowUp", "ArrowDown"].includes(e.key)) {
      const amount = e.shiftKey ? 40 : 10
      const { x, y } = layout[nodeId]
      onMove(nodeId, {
        x: x + (e.key === "ArrowRight" ? amount : e.key === "ArrowLeft" ? -amount : 0),
        y: y + (e.key === "ArrowDown" ? amount : e.key === "ArrowUp" ? -amount : 0),
      })
    } else return
    e.preventDefault()
    e.stopPropagation()
  }}>
    <ReactFlow<Block> nodes={nodes} edges={edges} nodeTypes={nodeTypes} onInit={setFlow}
      deleteKeyCode={null} minZoom={0.06} maxZoom={2.2} nodesDraggable={!disabled}
      zoomOnScroll={false} zoomOnPinch zoomActivationKeyCode="Control"
      nodesConnectable={!disabled} elementsSelectable={false} edgesFocusable nodesFocusable
      onMove={(_, viewport) => setZoom(viewport.zoom)}
      onNodeClick={(_, node) => onSelect(node.id)}
      onEdgeClick={(_, item) => onSelect(undefined, Number(item.id))}
      onPaneClick={() => onSelect()}
      onNodesChange={changes => {
        for (const change of changes) {
          if (change.type === "position" && change.position && change.dragging) {
            setDrag({ id: change.id, position: change.position })
          }
        }
      }}
      onNodeDragStop={(_, node) => {
        setDrag(undefined)
        onMove(node.id, node.position)
      }}
      onConnect={c => onConnect({ from: c.source + "." + c.sourceHandle, to: c.target + "." + c.targetHandle })}
      attributionPosition="bottom-left" />
    <div className="scale">
      <button aria-label="Zoom out" onClick={() => flow?.zoomOut()}><Minus /></button>
      <button aria-label="Reset zoom" onClick={() => flow?.zoomTo(1)}>{Math.round(zoom * 100)}%</button>
      <button aria-label="Zoom in" onClick={() => flow?.zoomIn()}><Plus /></button>
      <button onClick={fit}><Maximize />Fit</button>
    </div>
  </div>
}
