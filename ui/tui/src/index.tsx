import { appendFileSync, mkdirSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, join } from "node:path"
import { render } from "@opentui/solid"

import { loadTuiConfig, resolveLayout } from "./config"
import { TuiStore } from "./state"
import { resolveTheme } from "./theme"
import { App } from "./ui/App"

function installWarningLog(): void {
  const home = process.env.SIWAH_HOME ?? join(homedir(), ".siwah")
  const path = join(home, "logs", "tui-warnings.log")
  process.removeAllListeners("warning")
  process.on("warning", (warning: Error) => {
    try {
      mkdirSync(dirname(path), { recursive: true })
      appendFileSync(path, `${new Date().toISOString()} ${warning.stack ?? warning.message}\n`)
    } catch {
      // A warning log must never take down the TUI.
    }
  })
}

installWarningLog()

if (process.argv.includes("--version")) {
  console.log("siwah-tui 1.5.3")
  process.exit(0)
}

const config = loadTuiConfig()
const layout = resolveLayout(config)
const store = new TuiStore()
const themeName =
  config.theme ?? (layout === "next" ? (process.env.SIWAH_THEME ?? "obsidian-dark") : undefined)
store.theme(resolveTheme(themeName))

await render(() => <App store={store} layout={layout} />, {
  exitOnCtrlC: false,
  targetFps: 60,
  backgroundColor: store.theme().background,
})
