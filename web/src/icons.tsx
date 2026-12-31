import {
  AlarmClock, CalendarDays, CirclePlay, CopyCheck, FileText, Funnel, GitBranch,
  GitMerge, Inbox, Layers, ListChecks, NotebookText, Settings, ClipboardList, type LucideIcon,
} from "lucide-react"

const icons: Record<string, LucideIcon> = {
  schedule: AlarmClock, manual: CirclePlay, read_notes: NotebookText, read_calendar: CalendarDays,
  extract_tasks: ListChecks, filter_waiting: Funnel, merge: GitMerge, deduplicate: Layers,
  compose_brief: FileText, inbox: Inbox, join: CopyCheck, condition: GitBranch, standup: ClipboardList,
}

export function StepIcon({ type, size = 22 }: { type: string; size?: number }) {
  const Icon = icons[type] ?? Settings
  return <Icon size={size} strokeWidth={1.5} aria-hidden />
}

export function titleFor(type: string) {
  return type.charAt(0).toUpperCase() + type.slice(1).replaceAll("_", " ")
}
