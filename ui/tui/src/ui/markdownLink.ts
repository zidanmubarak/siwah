import { realpathSync, statSync } from "node:fs"
import { isAbsolute, relative, resolve } from "node:path"
import { pathToFileURL } from "node:url"

// biome-ignore lint/suspicious/noControlCharactersInRegex: Terminal links must reject control codes.
const controlCodes = /[\x00-\x1f\x7f-\x9f]/

const cache = new Map<string, string | null>()
const cacheLimit = 1024

/** Clear resolved destinations when files or the active workspace may have changed. */
export function clearMarkdownLinkCache(): void {
  cache.clear()
}

function resolveMarkdownHref(value: string, cwd: string): string | null {
  if (!value || controlCodes.test(value) || value.length > 4096) return null
  if (/^https?:\/\//i.test(value)) {
    try {
      const url = new URL(value)
      return url.username || url.password ? null : url.href
    } catch {
      return null
    }
  }
  // Do not activate arbitrary URI schemes, UNC paths, or links outside the workspace.
  const hash = value.indexOf("#")
  const rawPath = hash < 0 ? value : value.slice(0, hash)
  const anchor = hash < 0 ? "" : value.slice(hash + 1)
  try {
    const decoded = decodeURIComponent(rawPath).replace(/\\/g, "/")
    if (
      !isAbsolute(cwd) ||
      !decoded ||
      controlCodes.test(decoded) ||
      decoded.startsWith("/") ||
      decoded.includes(":")
    )
      return null
    const root = realpathSync(cwd)
    const target = realpathSync(resolve(root, decoded))
    const inside = relative(root, target)
    if (
      !inside ||
      inside === ".." ||
      /^\.\.[\\/]/.test(inside) ||
      isAbsolute(inside) ||
      !statSync(target).isFile()
    )
      return null
    const url = pathToFileURL(target)
    if (anchor) url.hash = anchor
    return url.href
  } catch {
    return null
  }
}

/** Only activate HTTP(S) and existing files inside the active workspace. No shell. */
export function markdownHref(value: string, cwd: string): string | null {
  const key = `${cwd}\0${value}`
  if (cache.has(key)) return cache.get(key) ?? null
  const resolved = resolveMarkdownHref(value, cwd)
  if (cache.size >= cacheLimit) {
    const oldest = cache.keys().next().value
    if (oldest !== undefined) cache.delete(oldest)
  }
  cache.set(key, resolved)
  return resolved
}
