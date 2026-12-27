/** Welcome layout density is independent of whether the session is empty. */
export function welcomeGeometry(columns: number, rows: number) {
  const width = Math.max(1, Math.min(76, Math.floor(columns)))
  return {
    width,
    compact: rows < 30 || width < 42,
    padding: rows >= 24 && width >= 32 ? 1 : 0,
    showMark: rows >= 18 && width >= 14,
    showMeta: rows >= 24 && width >= 44,
    showExtras: rows >= 30 && width >= 44,
  }
}

type Provider = { provider: string; scheme?: string; env_set?: boolean; file_set?: boolean }
type SetupAction = {
  command: string
  label: string
  type: "connect" | "models" | "sessions" | "help"
}

/** Use reported credentials only; do not infer authentication from model names. */
export function welcomeSetup(
  model: string,
  providers: readonly Provider[] | null,
  hasSessions: boolean,
): SetupAction {
  const configured = Boolean(model && model !== "not configured")
  const usable = (provider: Provider) =>
    provider.scheme === "none" || provider.env_set || provider.file_set
  const selected = providers?.find((provider) => provider.provider === model.split("/")[0])
  if (selected && !usable(selected))
    return { command: "/connect", label: "connect a provider", type: "connect" }
  if (!configured) {
    if (!providers?.some(usable))
      return { command: "/connect", label: "set up a provider", type: "connect" }
    return { command: "/models", label: "choose a model", type: "models" }
  }
  if (hasSessions) return { command: "/sessions", label: "resume", type: "sessions" }
  return { command: "/help", label: "explore", type: "help" }
}
