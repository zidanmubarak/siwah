import { useKeyboard, usePaste } from "@opentui/solid"
import { createEffect, createMemo, createSignal, Show } from "solid-js"
import { bindingMatches, searchCommands } from "../commands"
import { loadTuiConfig } from "../config"
import { useDimensions, useStore } from "./context"
import { dockGeometry } from "./dock"
import { InlineMenu } from "./InlineMenu"

/** A modal keyboard scope without a full-screen visual backdrop. */
export function DockPalette(props: {
  bottom?: number
  left?: number
  width?: number
  onSelect: (value: string) => void
  onClose: () => void
}) {
  const store = useStore()
  const dimensions = useDimensions()
  const keybinds = loadTuiConfig().keybinds
  const [query, setQuery] = createSignal("")
  const [selected, setSelected] = createSignal(0)
  const items = createMemo(() =>
    searchCommands(
      query(),
      store.customCommands().map((command) => ({
        name: `/${command.name}`,
        description: command.description,
      })),
    ).map((command) => ({ label: command.name, detail: command.description, value: command.name })),
  )
  const bounds = () =>
    dockGeometry({
      columns: dimensions().width,
      lines: dimensions().height,
      bottom: props.bottom ?? store.promptHeight() + 4,
      left: props.left ?? 2,
      width: props.width ?? dimensions().width - 4,
      count: items().length,
      maxRows: 10,
    })
  const ownsInput = () => store.dialog()?.type === "palette"
  const last = () => Math.max(0, items().length - 1)
  const updateQuery = (value: string) => {
    setQuery(value)
    setSelected(0)
  }
  createEffect(() => {
    const end = last()
    setSelected((value) => Math.min(value, end))
  })
  useKeyboard((key) => {
    if (!ownsInput()) return
    if (key.name === "escape" || bindingMatches(key, keybinds.cancel)) {
      key.stopPropagation()
      props.onClose()
      return
    }
    if (
      key.name === "up" ||
      key.name === "down" ||
      key.name === "pageup" ||
      key.name === "pagedown"
    ) {
      key.stopPropagation()
      const delta =
        key.name === "up"
          ? -1
          : key.name === "down"
            ? 1
            : key.name === "pageup"
              ? -bounds().rows
              : bounds().rows
      setSelected((value) => Math.max(0, Math.min(last(), value + delta)))
    } else if (key.name === "home" || key.name === "end") {
      key.stopPropagation()
      setSelected(key.name === "home" ? 0 : last())
    } else if (key.name === "return") {
      key.stopPropagation()
      const item = items()[selected()]
      if (item) props.onSelect(item.value)
    } else if (key.name === "backspace" || key.name === "delete") {
      key.stopPropagation()
      updateQuery(Array.from(query()).slice(0, -1).join(""))
    } else if (!key.ctrl && !key.meta) {
      const text = key.sequence ?? ""
      if (
        text &&
        Array.from(text).every((ch) => ch.charCodeAt(0) >= 32 && ch.charCodeAt(0) !== 127)
      ) {
        key.stopPropagation()
        updateQuery(query() + text)
      }
    }
  })
  usePaste((event) => {
    if (!ownsInput() || event.metadata?.kind === "binary") return
    event.preventDefault()
    event.stopPropagation()
    updateQuery(query() + new TextDecoder().decode(event.bytes).replace(/[\r\n]/g, " "))
  })
  return (
    <Show when={bounds().height > 0}>
      <box
        id="dock-palette"
        position="absolute"
        left={bounds().left}
        bottom={bounds().bottom}
        width={bounds().width}
        height={bounds().height}
        zIndex={100}
      >
        <InlineMenu
          title="commands"
          search
          query={query()}
          items={items()}
          selected={selected()}
          maxRows={bounds().rows}
          chrome={bounds().chrome}
          width={bounds().width}
          hint="↑↓/wheel navigate · enter select · esc close"
          onMouseScroll={(direction, delta) => {
            if (!ownsInput()) return
            const step = Math.max(1, Math.abs(Math.round(delta)))
            const amount = direction === "up" ? -step : step
            setSelected((value) => Math.max(0, Math.min(last(), value + amount)))
          }}
          onSelect={(item) => {
            if (ownsInput()) props.onSelect(item.value)
          }}
        />
      </box>
    </Show>
  )
}
