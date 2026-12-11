import type { Checkpoint } from "../api/client"
import type { UiMessage } from "../state"

export function isTurnCheckpoint(label?: string | null): boolean {
  return label === "initial" || Boolean(label?.startsWith("initial:msg_"))
}

export function checkpointForTurn(
  checkpoints: Checkpoint[],
  id: string | null,
): Checkpoint | undefined {
  if (!id?.startsWith("msg_")) return undefined
  const matches = checkpoints.filter((checkpoint) => checkpoint.label === `initial:${id}`)
  return matches.length === 1 ? matches[0] : undefined
}

export function checkpointCaption(checkpoint: Checkpoint, messages: UiMessage[]): string {
  if (isTurnCheckpoint(checkpoint.label)) {
    const turns = messages.filter((message) => message.role === "user" && !message.unapplied)
    const index = turns.findIndex((message) => checkpoint.label === `initial:${message.id}`)
    if (index >= 0)
      return `Before turn #${index + 1} · ${turns[index].content.replace(/\s+/g, " ").trim() || "(attachment)"}`
    return "Initial checkpoint · chat not linked"
  }
  return checkpoint.label ?? checkpoint.id
}

export function localCheckpointTime(value: string): string {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return value
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    timeZoneName: "short",
    hour12: false,
  }).format(date)
}
