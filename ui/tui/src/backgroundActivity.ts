import type { BackgroundActor, UiMessage } from "./state"
import { sanitizeTerminalText } from "./terminalText"
import { toolCallSummary } from "./util"

type ActiveWork = { order: number; label: string }

function clean(value: string): string {
  return sanitizeTerminalText(value).replace(/\s+/g, " ").trim()
}

function actorLabel(name: string, description?: string, activity?: string): string {
  const parts = [clean(name) || "background"]
  const detail = clean(description ?? "")
  const state = clean(activity ?? "")
  if (detail) parts.push(detail)
  if (state && state !== detail) parts.push(state)
  return parts.join(" · ")
}

function jobLabel(name: string, summary: string): string {
  const detail = clean(toolCallSummary(name, summary))
  return detail || clean(name) || "background job"
}

/**
 * Count active background work shown in the TUI: running background jobs and
 * running child subagents stay active regardless of their parent tool's status,
 * plus unlinked running background actors.
 */
export function backgroundWorkSummary(
  messages: UiMessage[],
  actors: BackgroundActor[],
): { count: number; label: string } | null {
  const active: ActiveWork[] = []
  for (const message of messages) {
    for (const tool of message.toolCalls) {
      if (tool.backgroundJob?.status === "running") {
        active.push({
          order: tool.backgroundJob.seq,
          label: jobLabel(tool.name, tool.summary),
        })
      }
      for (const child of tool.children ?? []) {
        if (child.status !== "running") continue
        active.push({
          order: child.startSeq ?? child.seq,
          label: actorLabel(child.name, child.description, child.activity),
        })
      }
    }
  }
  for (const actor of actors) {
    if (actor.status !== "running") continue
    active.push({
      order: actor.startSeq,
      label: actorLabel(actor.name, actor.description, actor.activity),
    })
  }
  if (active.length === 0) return null
  let latest: ActiveWork | null = null
  for (const item of active) {
    if (!latest || item.order >= latest.order) latest = item
  }
  if (!latest) return null
  const count = active.length
  return {
    count,
    label: `${count} background ${count === 1 ? "task" : "tasks"} · ${latest.label}`,
  }
}
