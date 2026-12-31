import { readFile } from "node:fs/promises"
import { expect, test } from "@playwright/test"

test.use({ reducedMotion: "reduce" })

test("preview, install, run, export, and reinstall a portable Standup draft", async ({ page, context, browser }) => {
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  const templates = page.getByRole("dialog", { name: "Templates" })
  const filename = templates.getByLabel("Template JSON file", { exact: true })
  const workspaceName = "Standup " + crypto.randomUUID().slice(0, 7)
  await page.goto("/")
  await button("Workflows").click()
  await button("Templates").click()
  await expect(templates).toHaveCSS("animation-name", "none")

  await filename.setInputFiles({ name: "broken.json", mimeType: "application/json", buffer: Buffer.from("{") })
  await expect(templates.getByRole("alert")).toHaveText("Choose a valid Nexus template JSON file")
  await expect(button("Create draft")).toHaveCount(0)
  const invalid = page.waitForResponse(item => item.url().endsWith("/templates/preview"))
  await filename.setInputFiles({ name: "empty.json", mimeType: "application/json", buffer: Buffer.from("{}") })
  expect((await invalid).status()).toBe(422)
  await expect(templates.getByRole("alert")).toContainText("template.version")
  await expect(templates.getByRole("alert")).toContainText("Fix the JSON and choose the file again")
  await expect(button("Create draft")).toHaveCount(0)
  if (process.env.NEXUS_SHOTS) await page.screenshot({ path: "../.impeccable/review/n13-template-error.png" })

  let releaseDismissed: () => void = () => {}
  const dismissed = new Promise<void>(resolve => { releaseDismissed = resolve })
  await page.route("**/api/v1/templates/standup", async route => {
    await dismissed
    await route.continue()
  }, { times: 1 })
  await button("Preview Standup").click()
  await expect(templates.getByText("Loading Standup", { exact: true })).toBeVisible()
  await button("Back to workflows").click()
  await button("Templates").click()
  const stale = page.waitForResponse(item => item.url().endsWith("/templates/standup"))
  releaseDismissed()
  expect((await stale).status()).toBe(200)
  await expect(button("Create draft")).toHaveCount(0)

  let releaseLoading: () => void = () => {}
  const hold = new Promise<void>(resolve => { releaseLoading = resolve })
  await page.route("**/api/v1/templates/standup", async route => {
    await hold
    await route.continue()
  }, { times: 1 })
  await button("Preview Standup").click()
  await expect(templates.getByText("Loading Standup", { exact: true })).toBeVisible()
  const loadingSize = (await templates.boundingBox())!.height
  if (process.env.NEXUS_SHOTS) await page.screenshot({ path: "../.impeccable/review/n13-template-loading.png" })
  releaseLoading()
  await expect(templates.getByRole("heading", { name: "Standup", exact: true })).toBeVisible()
  await expect(templates.getByText("JSON format v1")).toBeVisible()
  await expect(templates.getByRole("list", { name: "Node dependencies" }).getByRole("listitem")).toHaveCount(4)
  await expect(templates.getByLabel("Notes n2")).toHaveValue("")
  await expect(templates.getByText("No local notes sources available")).toBeVisible()
  expect(Math.abs((await templates.boundingBox())!.height - loadingSize)).toBeLessThanOrEqual(24)

  for (const width of [320, 375, 1280, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 })
    expect(await templates.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
    await expect(button("Create draft")).toBeInViewport()
    if (process.env.NEXUS_SHOTS) await page.screenshot({ path: "../.impeccable/review/n13-template-" + width + ".png" })
  }

  await templates.getByLabel("Draft name").fill(workspaceName)
  const installed = page.waitForResponse(item => item.url().endsWith("/templates/install"))
  await button("Create draft").click()
  const receipt = await installed
  expect(receipt.status()).toBe(201)
  const original = await receipt.json()
  await expect(page.getByRole("heading", { name: workspaceName })).toBeVisible()
  expect(await (await context.request.get("/api/v1/workflows/" + original.id + "/versions")).json()).toEqual([])
  await page.reload()
  await expect(page.getByRole("heading", { name: workspaceName })).toBeVisible()
  await expect(page.locator(".step-box[data-kind=standup]")).toHaveCount(1)
  await button("Workflows").click()
  await button("Templates").click()
  await expect(templates.getByText("Publish a workflow version to export it")).toBeVisible()
  await page.keyboard.press("Escape")

  await button("Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
  await button("Run Inspector").click()
  const inspector = page.getByRole("dialog", { name: "Run Inspector" })
  await inspector.getByLabel("Sample date").selectOption("2026-01-06")
  const sample = page.waitForResponse(item => item.url().endsWith("/sample-inbox") && item.request().method() === "POST")
  await button("Create sample Inbox run").click()
  expect((await sample).status()).toBe(202)
  await button("Review Inbox item").click()
  await button("Create proposal").click()
  const review = inspector.getByRole("region", { name: "Inbox approval" })
  await expect(review.getByLabel("Recipient", { exact: true })).toHaveValue("team@example.test")
  await expect(review.getByLabel("Message text")).toHaveValue(/Done\n[^\n]+release checklist[^\n]*\n\nBlockers\n[^\n]+staging access[^\n]*\n\nPlans\n[^\n]+onboarding tests/i)
  await button("Submit for approval").click()
  await expect(review.locator(".run-status")).toHaveText("Pending")
  if (process.env.NEXUS_SHOTS) {
    await review.locator(".approval-heading").evaluate(el => el.scrollIntoView({ block: "start" }))
    await page.screenshot({ path: "../.impeccable/review/n13-standup-review.png" })
    const viewport = page.viewportSize()!
    await page.setViewportSize({ width: 375, height: 900 })
    await review.locator(".approval-heading").evaluate(el => el.scrollIntoView({ block: "start" }))
    await page.screenshot({ path: "../.impeccable/review/n13-standup-review-375.png" })
    await page.setViewportSize(viewport)
  }
  await page.keyboard.press("Escape")

  await button("Workflows").click()
  await button("Templates").click()
  await expect(templates.getByLabel("Published version")).toBeVisible()
  const downloading = page.waitForEvent("download")
  await button("Download JSON").click()
  const download = await downloading
  expect(download.suggestedFilename()).toBe("nexus-template-v1.json")
  const file = await readFile(await download.path())
  const exported = JSON.parse(file.toString())
  expect(exported).toMatchObject({ version: 1, slots: [{ id: "n2", kind: "notes", required: false }] })
  expect(file.toString()).not.toContain("sourceRef")
  expect(file.toString()).not.toContain(workspaceName)
  expect(file.toString()).not.toContain("team@example.test")

  const clean = await browser.newContext({ baseURL: page.url(), viewport: { width: 375, height: 900 } })
  try {
    const copy = await clean.newPage()
    await copy.goto("/")
    await copy.getByRole("button", { name: "Workflows", exact: true }).click()
    await copy.getByRole("button", { name: "Templates", exact: true }).click()
    await copy.getByLabel("Template JSON file", { exact: true })
      .setInputFiles({ name: "Team standup.json", mimeType: "application/json", buffer: file })
    await expect(copy.getByRole("heading", { name: "Team standup", exact: true })).toBeVisible()
    const installing = copy.waitForResponse(item => item.url().endsWith("/templates/install"))
    await copy.getByRole("button", { name: "Create draft", exact: true }).click()
    const copyReceipt = await installing
    expect(copyReceipt.status()).toBe(201)
    const imported = await copyReceipt.json()
    expect(imported.id).not.toBe(original.id)
    expect(imported.graph).toEqual(original.graph)
    expect(imported.layout).toEqual(original.layout)
    await copy.reload()
    await expect(copy.getByRole("heading", { name: "Team standup", exact: true })).toBeVisible()
    await expect(copy.locator(".step-box[data-kind=standup]")).toHaveCount(1)
  } finally { await clean.close() }
})
