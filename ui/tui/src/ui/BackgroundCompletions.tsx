import { createMemo, For, Show } from "solid-js"
import { BackgroundResultCard } from "./BackgroundResultCard"
import { useStore } from "./context"

/**
 * Transient completion cards for unlinked background actors such as background
 * review. They live only in the TUI session state and never add a persisted
 * transcript message or alter the model-facing background envelope.
 */
export function BackgroundCompletions() {
  const store = useStore()
  const completed = createMemo(() =>
    store
      .backgroundActors()
      .filter((actor) => actor.status !== "running")
      .slice()
      .sort((left, right) => left.startSeq - right.startSeq),
  )
  return (
    <Show when={completed().length > 0}>
      <box
        id="background-completions"
        flexDirection="column"
        width="100%"
        flexShrink={0}
        marginTop={1}
        gap={1}
      >
        <For each={completed()}>
          {(actor) => (
            <BackgroundResultCard
              kind="subagent"
              status={actor.status}
              title={actor.description || actor.name || "background task"}
              actorId={actor.id}
              text={actor.text ?? ""}
              textTruncated={actor.textTruncated}
              error={actor.error}
              events={actor.events ?? []}
            />
          )}
        </For>
      </box>
    </Show>
  )
}
