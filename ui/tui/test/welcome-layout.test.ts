import { expect, test } from "bun:test"
import { welcomeGeometry, welcomeSetup } from "../src/ui/welcomeLayout"

test("welcome geometry changes density without changing layout", () => {
  expect(welcomeGeometry(150, 40).width).toBe(76)
  expect(welcomeGeometry(80, 29).compact).toBe(true)
  expect(welcomeGeometry(40, 20).width).toBe(40)
  expect(welcomeGeometry(30, 14).showMark).toBe(false)
  expect(welcomeGeometry(80, 20).showMark).toBe(true)
})

test("first run guides provider setup, model selection, then resume", () => {
  expect(welcomeSetup("not configured", null, false).type).toBe("connect")
  expect(welcomeSetup("not configured", [], false).type).toBe("connect")
  expect(welcomeSetup("not configured", [{ provider: "local", scheme: "none" }], false).type).toBe(
    "models",
  )
  expect(
    welcomeSetup("remote/model", [{ provider: "remote", scheme: "bearer", env_set: false }], true)
      .type,
  ).toBe("connect")
  expect(welcomeSetup("remote/model", [{ provider: "remote", file_set: true }], true).type).toBe(
    "sessions",
  )
  expect(welcomeSetup("local/model", [{ provider: "local", scheme: "none" }], false).type).toBe(
    "help",
  )
})
