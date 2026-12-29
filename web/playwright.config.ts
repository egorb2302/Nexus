import { defineConfig } from "@playwright/test"

export default defineConfig({
  testDir: "./tests",
  testMatch: "**/*.spec.ts",
  workers: 1,
  reporter: "line",
  use: {
    baseURL: "http://127.0.0.1:3730",
    channel: process.platform === "win32" ? "msedge" : "chromium",
    viewport: { width: 1440, height: 900 },
    screenshot: "only-on-failure",
  },
})
