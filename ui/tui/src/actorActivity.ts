import { sanitizeTerminalText } from "./terminalText"
import { toolCallSummary } from "./util"

/** Bounded, read-only presentation of actual child/job events. */
export const ACTOR_TRACE_LIMIT = 8_000

export function actorText(value: unknown): string {
  return typeof value === "string" ? sanitizeTerminalText(value) : ""
}

export function boundedActorText(value: string): string {
  if (value.length <= ACTOR_TRACE_LIMIT) return value
  const prefix = "[earlier activity omitted]\n"
  return prefix + value.slice(-(ACTOR_TRACE_LIMIT - prefix.length)).replace(/^[\uDC00-\uDFFF]/, "")
}

export function appendActorTrace(previous: string, entry: string): string {
  if (!entry) return previous
  return boundedActorText(
    `${previous}${previous && !previous.endsWith("\n") ? "\n" : ""}${entry}\n`,
  )
}

export function childTrace(previous: string, type: string, data: Record<string, unknown>): string {
  let entry = ""
  if (type === "subagent.queued") entry = `[queued] ${actorText(data.description) || "Queued"}`
  else if (type === "subagent.start")
    entry = `[start] ${actorText(data.description) || "Subagent started"}`
  else if (type === "subagent.end") {
    entry = `[${actorText(data.status) || "finished"}] ${actorText(data.error)}`.trimEnd()
    const summary = actorText(data.text).trim()
    if (summary && !previous.trimEnd().endsWith(summary)) entry += `\n${summary}`
  } else if (type === "message.delta") {
    return boundedActorText(previous + actorText(data.text))
  } else if (type === "tool.progress") {
    const chunk = actorText(data.chunk)
    return chunk ? boundedActorText(previous + chunk) : previous
  } else if (type === "message.start" && data.role === "assistant") entry = "[working]"
  else if (type === "tool.start") {
    const name = actorText(data.name)
    const summary = sanitizeTerminalText(toolCallSummary(name, actorText(data.arguments_summary)))
    entry = `[tool] ${name} ${summary}`.trimEnd()
  } else if (type === "tool.end") {
    entry = `[${actorText(data.status) || "finished"}] ${actorText(data.name)}`
    const detail = actorText(data.error) || actorText(data.output_summary)
    if (detail) entry += `\n${detail.slice(0, 1_200)}`
  } else if (type === "job.started" || type === "job.progress" || type === "job.completed") {
    entry = `[job] ${actorText(data.status)} · ${Number(data.lines_read) || 0} lines`
    if (type === "job.completed" && data.output_tail)
      entry += `\n${actorText(data.output_tail).slice(-1_200)}`
  } else if (type === "error") entry = `[error] ${actorText(data.message) || actorText(data.code)}`
  else if (type === "budget.extended") entry = `[budget] ${Number(data.new_limit) || 0} steps`
  if (!entry) return previous
  return appendActorTrace(previous, entry)
}
