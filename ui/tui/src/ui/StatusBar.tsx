import { TextAttributes } from "@opentui/core"
import { createMemo, For, Show } from "solid-js"
import type { ThemeColor } from "../theme"
import { clipCells, gitBranch, projectName } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import {
  connectionLabel,
  effortLabel,
  FOOTER_GAP,
  footerFieldsWidth,
  footerWidth,
  PulseFooter,
} from "./PulseFooter"

export function StatusBar(props: { embedded?: boolean; composerIdentity?: boolean } = {}) {
  return (
    <Show when={props.composerIdentity} fallback={<LegacyStatusBar embedded={props.embedded} />}>
      <PulseFooter classic />
    </Show>
  )
}

type Section = { text: string; color: ThemeColor; emphasis?: boolean; action?: () => void }

function LegacyStatusBar(props: { embedded?: boolean; composerIdentity?: boolean } = {}) {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const cwd = () => store.session()?.cwd ?? process.env.SIWAH_WORKSPACE ?? process.cwd()
  const branch = createMemo(() => {
    const value = gitBranch(cwd())
    return value === "no-git" ? "" : value
  })
  const evolution = () =>
    dimensions().width >= 120 && store.evolution()?.tag
      ? `${store.evolution()?.tag} ${store.evolution()?.status ?? "idle"}`
      : ""
  const right = () =>
    [dimensions().width >= 100 ? cwd() : projectName(cwd()), branch()].filter(Boolean).join("  ")
  const layout = createMemo(() => {
    const width = footerWidth(dimensions().width, props.embedded ? 1 : 2)
    const connection = connectionLabel(store.connection())
    const leading: Section[] = []
    if (connection) leading.push({ text: connection, color: theme.warning })
    const trailing: Section[] = []
    if (dimensions().width >= 60) {
      trailing.push({ text: effortLabel(store.effort()), color: theme.muted, emphasis: true })
    }
    if (store.usingChatGPTPlan()) {
      trailing.push({
        text: "ChatGPT plan",
        color: theme.accent,
        action: () => store.openDialog({ type: "cost" }),
      })
    }
    if (evolution()) trailing.push({ text: evolution(), color: theme.dim })
    const fixedCount = leading.length + trailing.length
    const fixedWidth = footerFieldsWidth([...leading, ...trailing].map((field) => field.text))
    const model = store.currentModel()
    const modelCap = dimensions().width < 100 ? 22 : 34
    const rightText = right()
    const rightMin = rightText.length > 0 ? 1 + Math.min(Bun.stringWidth(rightText), 4) : 0
    const showModel = dimensions().width >= 60 && model.length > 0
    const modelRoom = width - fixedWidth - (fixedCount > 0 ? FOOTER_GAP : 0) - rightMin
    const modelBudget = showModel
      ? Math.min(Bun.stringWidth(model), modelCap, Math.max(0, modelRoom))
      : 0
    const sections: Section[] = [...leading]
    if (modelBudget >= 1) {
      sections.push({ text: clipCells(model, modelBudget, true), color: theme.muted })
    }
    sections.push(...trailing)
    const leftWidth =
      sections.length > 0 ? footerFieldsWidth(sections.map((field) => field.text)) : 0
    const rightBudget = rightText.length > 0 ? width - leftWidth - (leftWidth > 0 ? 1 : 0) : 0
    const rightLabel = rightBudget >= 4 ? clipCells(rightText, rightBudget, true) : ""
    return { sections, rightLabel }
  })
  return (
    <box
      flexDirection="row"
      justifyContent="space-between"
      width="100%"
      flexShrink={0}
      marginTop={props.embedded && dimensions().height < 24 ? 1 : 0}
      paddingX={props.embedded ? 1 : 2}
      gap={1}
    >
      <Show when={layout().sections.length > 0}>
        <box flexDirection="row" gap={1} minWidth={0}>
          <For each={layout().sections}>
            {(field, index) => (
              <>
                <Show when={index() > 0}>
                  <text fg={theme.dim} wrapMode="none" flexShrink={0}>
                    {"·"}
                  </text>
                </Show>
                <text
                  fg={field.color}
                  attributes={field.emphasis ? TextAttributes.BOLD : undefined}
                  wrapMode="none"
                  flexShrink={0}
                  onMouseDown={
                    field.action
                      ? (event) => {
                          event.stopPropagation()
                          if (event.button === 0) field.action?.()
                        }
                      : undefined
                  }
                >
                  {field.text}
                </text>
              </>
            )}
          </For>
        </box>
      </Show>
      <Show when={layout().rightLabel.length > 0}>
        <text fg={theme.dim} wrapMode="none" flexShrink={0}>
          {layout().rightLabel}
        </text>
      </Show>
    </box>
  )
}
