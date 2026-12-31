import { expect, test } from "@playwright/test"

test.use({ reducedMotion: "reduce" })

test("review local Inbox revisions, refresh conflicts and simulate only a current approval", async ({ page, context }) => {
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  await page.goto("/")
  await button("Workflows").click()
  const name = "Approval " + crypto.randomUUID().slice(0, 7)
  await page.getByLabel("Name", { exact: true }).fill(name)
  await page.getByLabel("Start with").selectOption("daily")
  await button("Create workflow").click()
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible()
  await button("Run Inspector").click()
  await expect(button("Create sample Inbox run")).toBeDisabled()
  await page.keyboard.press("Escape")
  await button("Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
  await button("Run Inspector").click()
  const dialog = page.getByRole("dialog", { name: "Run Inspector" })
  const review = dialog.getByRole("region", { name: "Inbox approval" })
  const payload = review.getByRole("region", { name: "Exact payload" })
  const approvalStatus = review.locator(".run-status")
  await expect(dialog).toHaveCSS("animation-name", "none")

  async function sample(day: string) {
    await dialog.getByLabel("Sample date").selectOption(day)
    const response = page.waitForResponse(item => item.url().endsWith("/sample-inbox") && item.request().method() === "POST")
    await button("Create sample Inbox run").click()
    const result = await response
    expect(result.status()).toBe(202)
    const { run_id } = await result.json()
    await expect(dialog.locator(".run-summary")).toContainText(run_id.slice(0, 8))
    await expect(button("Review Inbox item")).toBeVisible()
    return String(run_id)
  }

  const run = await sample("2026-01-06")
  const inbox = "/api/v1/inbox/" + run + "/save"
  const approvals = inbox + "/approvals"
  let releaseLoading: () => void = () => {}
  const hold = new Promise<void>(resolve => { releaseLoading = resolve })
  await page.route("**" + approvals, async route => {
    await hold
    await route.abort()
  }, { times: 1 })
  await button("Review Inbox item").click()
  await expect(review.getByText("Loading Inbox approval", { exact: true })).toBeVisible()
  releaseLoading()
  await expect(review.getByRole("alert")).toBeVisible()
  await button("Retry approval").click()
  await expect(review.getByText("No delivery proposal yet")).toBeVisible()
  await button("Create proposal").click()
  const text = "Daily  briefing\nReview\tat noon "
  await review.getByLabel("Message text").fill(text)
  await button("Submit for approval").click()
  await expect(approvalStatus).toHaveText("Pending")
  await expect(payload).toContainText("Daily␠␠briefing↵")
  await expect(payload).toContainText("Review⇥at␠noon␠")
  await expect(review).toContainText("Initiator")
  await expect(review).toContainText("Expires")
  await expect(review).toContainText("1 · Proposal 1")
  await button("Approve").click()
  await expect(approvalStatus).toHaveText("Approved")
  const original = (await (await context.request.get(approvals)).json())[0]
  expect(original.simulated_at).toBeNull()
  await button("Edit proposal").click()
  await expect(review).toContainText("Saving an edit invalidates this approval")
  await review.getByLabel("Recipient", { exact: true }).fill("reviewer@example.test")
  await expect(payload).toContainText("owner@example.test")
  await expect(payload).toContainText("reviewer@example.test")
  await button("Submit for approval").click()
  await expect(approvalStatus).toHaveText("Pending")
  await expect(button("Simulate send")).toHaveCount(0)
  const [revised, prior] = await (await context.request.get(approvals)).json()
  expect(prior.status).toBe("superseded")
  expect(revised.recipient).toBe("reviewer@example.test")
  expect(revised.text).toBe(text)

  for (const width of [1920, 1440, 1280, 375, 320]) {
    await page.setViewportSize({ width, height: 900 })
    await review.locator(".approval-heading").evaluate(element => element.scrollIntoView({ block: "start" }))
    expect(await dialog.locator(".run-inspector-body").evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
    if (process.env.NEXUS_SHOTS) await page.screenshot({ path: "../.impeccable/review/n12-approval-" + width + ".png" })
    await expect(review.getByRole("group", { name: "Decision" })).toBeInViewport({ ratio: 0.99 })
    if (width <= 660) await expect(button("Approve")).toHaveCSS("white-space", "nowrap")
    expect(await button("Approve").evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  }

  const external = await context.request.post(approvals, {
    data: { recipient: revised.recipient, text: text + "\nNext revision", previous_id: revised.id, idempotency_key: crypto.randomUUID() },
  })
  expect(external.status()).toBe(200)
  await button("Approve").click()
  await expect(review.getByText(/review refreshed/i)).toBeVisible()
  await expect(payload).toContainText("Next␠revision")
  await button("Reject").click()
  await expect(review.getByText("Rejected", { exact: true })).toBeVisible()
  expect((await context.request.get(inbox)).status()).toBe(200)

  const nextRun = await sample("2026-01-07")
  await button("Review Inbox item").click()
  await button("Create proposal").click()
  await button("Submit for approval").click()
  await button("Return for edits").click()
  await expect(approvalStatus).toHaveText("Returned")
  await button("Edit proposal").click()
  await review.getByLabel("Message text").fill("Revised after return\u034f\u2800")
  await expect(payload).toContainText("\\u{34F}\\u{2800}")
  await button("Submit for approval").click()
  await button("Approve").click()
  await button("Simulate send").click()
  await expect(approvalStatus).toHaveText("Simulated")
  const result = await context.request.get("/api/v1/inbox/" + nextRun + "/save/approvals")
  expect((await result.json())[0].simulated_at).toBeTruthy()
})
