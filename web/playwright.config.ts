import { defineConfig } from "@playwright/test"

const port = process.env.NEXUS_TEST_PORT
if (!port || !/^\d+$/.test(port)) throw new Error("Run uv run --locked python scripts/check_editor.py")

export default defineConfig({
  testDir: "./tests",
  testMatch: "**/*.spec.ts",
  workers: 1,
  reporter: "line",
  use: {
    baseURL: "http://127.0.0.1:" + port,
    channel: process.platform === "win32" ? "msedge" : "chromium",
    viewport: { width: 1440, height: 900 },
    screenshot: "only-on-failure",
  },
})
