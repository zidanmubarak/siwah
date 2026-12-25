import { createMemo, Show } from "solid-js"
import { filterCommands, filterFiles } from "../commands"
import { useDimensions, useStore } from "./context"
import { dockGeometry } from "./dock"
import { type InlineItem, InlineMenu } from "./InlineMenu"

export function InlineHost(props: {
  selected: number
  bottom?: number
  left?: number
  width?: number
  onSelect: (item: InlineItem) => void
  onMouseScroll?: (direction: "up" | "down", delta: number) => void
}) {
  const store = useStore()
  const dimensions = useDimensions()
  const mention = createMemo(() => {
    const text = store.promptText()
    if (text.trimStart().startsWith("!")) return null
    const match = /(?:^|\s)@([^\s]*)$/.exec(text)
    if (!match) return null
    return { at: text.lastIndexOf("@"), query: match[1] ?? "" }
  })
  const slash = createMemo(() => {
    const text = store.promptText()
    if (!text.startsWith("/") || text.includes("\n") || /\s/.test(text.slice(1))) return null
    return text
  })
  const kind = () => (mention() ? "files" : slash() ? "commands" : null)
  const bottom = () => props.bottom ?? store.promptHeight() + (dimensions().width < 78 ? 5 : 4)
  const bounds = () =>
    dockGeometry({
      columns: dimensions().width,
      lines: dimensions().height,
      bottom: bottom(),
      left: props.left ?? 2,
      width: props.width ?? dimensions().width - 4,
      count: items().length,
      maxRows: store.messages().length === 0 ? 5 : 7,
    })
  const items = createMemo<InlineItem[]>(() => {
    if (mention()) {
      return filterFiles(mention()?.query ?? "", store.files()).map((file) => {
        const directory = /[\\/]$/.test(file)
        const parts = file.replace(/[\\/]+$/, "").split(/[\\/]/)
        const label = parts.pop() || file
        return {
          label: directory ? `${label}/` : label,
          detail: parts.join("/") || ".",
          value: file,
          icon: directory ? "▸" : /\.(png|jpe?g|webp|gif|bmp|svg)$/i.test(file) ? "▧" : "▤",
        }
      })
    }
    if (slash()) {
      const custom = store.customCommands().map((command) => ({
        name: `/${command.name}`,
        description: command.description,
      }))
      return filterCommands(slash() ?? "", custom).map((command) => ({
        label: command.name,
        detail: command.description,
        value: command.name,
      }))
    }
    return []
  })

  return (
    <Show
      when={
        items().length > 0 &&
        bounds().height > 0 &&
        !store.dialog() &&
        !store.permission() &&
        !store.question()
      }
    >
      <box
        position="absolute"
        left={bounds().left}
        bottom={bounds().bottom}
        width={bounds().width}
        height={bounds().height}
        zIndex={50}
      >
        <InlineMenu
          title={kind() === "files" ? "workspace files" : "commands"}
          items={items()}
          selected={props.selected}
          maxRows={bounds().rows}
          width={bounds().width}
          chrome={bounds().chrome}
          query={mention()?.query ?? slash() ?? ""}
          showCompactDetail={kind() === "files"}
          hint={
            kind() === "files"
              ? "↑↓ navigate · enter insert · esc dismiss"
              : "↑↓ navigate · enter select · esc dismiss"
          }
          onSelect={props.onSelect}
          onMouseScroll={props.onMouseScroll}
        />
      </box>
    </Show>
  )
}
