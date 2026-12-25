import { For, Show } from "solid-js"
import type { ThemeColor } from "../theme"
import { clipCells } from "../util"
import { useDimensions, useStore, useTheme } from "./context"
import {
  connectionLabel,
  effortLabel,
  FOOTER_GAP,
  fitFooterFields,
  footerWidth,
  PulseFooter,
} from "./PulseFooter"

/** Footer telemetry. Monolith already renders the model, mode and permissions. */
export function NextFooter(props: { composerIdentity?: boolean } = {}) {
  return (
    <Show when={props.composerIdentity} fallback={<LegacyNextFooter />}>
      <PulseFooter />
    </Show>
  )
}

type Section = { text: string; color: ThemeColor; action?: () => void }

function LegacyNextFooter() {
  const store = useStore()
  const theme = useTheme()
  const dimensions = useDimensions()
  const mode = () => store.currentMode()
  const permission = () => store.permissionMode()
  const permissionText = () => (permission() === "yolo" ? "AUTO" : permission())
  const modelLimit = () => (dimensions().width < 100 ? 28 : 40)
  const fields = () => {
    const width = footerWidth(dimensions().width)
    const required = [mode(), permissionText()]
    const optional: Section[] = []
    const connection = connectionLabel(store.connection())
    if (connection) {
      optional.push({
        text: connection,
        color: store.connection() === "offline" ? theme.error : theme.warning,
      })
    }
    optional.push({ text: store.contextSummary(), color: theme.dim })
    optional.push({ text: effortLabel(store.effort()), color: theme.muted })
    if (store.usingChatGPTPlan()) {
      optional.push({
        text: "ChatGPT plan",
        color: theme.accent,
        action: () => store.openDialog({ type: "cost" }),
      })
    }
    const evolution = store.evolution()
    if (dimensions().width >= 120 && evolution?.tag) {
      optional.push({
        text: `${evolution.tag} ${evolution.status ?? "idle"}`,
        color: theme.dim,
      })
    }
    const model = store.currentModel()
    const modelMin = model.length > 0 ? Math.min(Bun.stringWidth(model), modelLimit(), 4) : 0
    const reservedModel = modelMin > 0 ? FOOTER_GAP + modelMin : 0
    const fitted = fitFooterFields(Math.max(0, width - reservedModel), required, optional)
    const modelBudget = Math.min(modelLimit(), fitted.remaining + modelMin)
    const sections: Section[] = []
    if (model.length > 0 && modelBudget >= 1) {
      sections.push({
        text: clipCells(model, modelBudget, true),
        color: theme.accent,
      })
    }
    sections.push({ text: mode(), color: theme.muted })
    sections.push({
      text: permissionText(),
      color: permission() === "yolo" ? theme.warning : theme.muted,
    })
    sections.push(...fitted.optional)
    return sections
  }
  return (
    <box flexDirection="column" width="100%" height={1} paddingX={2} flexShrink={0}>
      <box flexDirection="row" width="100%" height={1} gap={1} minWidth={0}>
        <For each={fields()}>
          {(field, index) => (
            <>
              <Show when={index() > 0}>
                <text fg={theme.dim} wrapMode="none" flexShrink={0}>
                  {"·"}
                </text>
              </Show>
              <text
                fg={field.color}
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
    </box>
  )
}
