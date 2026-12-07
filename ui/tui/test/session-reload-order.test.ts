import { expect, test } from "bun:test"
import type { Session } from "../src/api/client"
import { TuiStore } from "../src/state"

function session(id: string): Session {
  return {
    id,
    title: id,
    cwd: "D:/work/siwah",
    model: "mock/model-a",
    mode: "build",
    status: "idle",
    created_at: "",
    updated_at: "",
    metadata: {},
    last_event_seq: 0,
  }
}

test("a slow background reload cannot overwrite a newer successful session list", async () => {
  const store = new TuiStore()
  const requests: Array<(value: { sessions: Session[] }) => void> = []
  const api = {
    sessions: () =>
      new Promise<{ sessions: Session[] }>((resolve) => {
        requests.push(resolve)
      }),
  }
  ;(store as unknown as { api: typeof api }).api = api
  const older = store.reloadSessions({ quiet: true })
  const newer = store.reloadSessions()
  expect(requests).toHaveLength(2)
  requests[1]?.({ sessions: [session("new")] })
  await newer
  requests[0]?.({ sessions: [session("old")] })
  await older
  expect(store.sessions().map((item) => item.id)).toEqual(["new"])
})
