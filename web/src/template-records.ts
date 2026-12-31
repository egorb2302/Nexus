import { decode, RequestFailure } from "./api.ts"
import type { Source, TemplateSlot } from "./contracts.ts"
import { sourcesFor } from "./graph.ts"

export async function readTemplate(file: Pick<File, "size" | "text">): Promise<object> {
  if (file.size > 256 * 1024) {
    throw new RequestFailure({ code: "template_size", message: "Choose a template under 256 KB" })
  }
  try {
    const data: unknown = decode(await file.text())
    if (data && typeof data === "object" && !Array.isArray(data)) return data
  } catch (error) {
    if (error instanceof RequestFailure) throw error
  }
  throw new RequestFailure({ code: "template_json", message: "Choose a valid Nexus template JSON file" })
}

export function bindingIssue(slots: TemplateSlot[], bindings: Record<string, string>) {
  const missing = slots.filter(slot => !Object.hasOwn(bindings, slot.id))
  if (missing.some(slot => slot.required)) return "Choose a source for every required slot"
  if (missing.length && missing.length < slots.length) return "Choose a local source for each slot, or use sample inputs for all slots"
  return ""
}

export function availableSources(sources: Source[], slot: TemplateSlot) {
  return sourcesFor({ type: "read_" + slot.kind }, sources)
}
