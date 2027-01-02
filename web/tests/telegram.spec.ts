import { expect, test } from "@playwright/test"

test.use({ reducedMotion: "reduce" })

test("shows Telegram connection state and binds a proposal to the authorized destination", async ({ page }) => {
  await page.route("**/api/v1/integrations/telegram/status", route => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      provider: "telegram",
      configured: true,
      allowlist_configured: true,
      live_delivery_enabled: true,
      polling_enabled: false,
      webhook_secret_configured: true,
      status: "enabled",
      connection_id: "00000000-0000-0000-0000-000000000001",
      generation: 2,
      bot: { id: 1, username: "nexus_test_bot" },
      destination: { chat_id: "424242", label: "Telegram chat 424242" },
      verified_at: "2027-01-02T10:00:00Z",
      webhook_present: false,
      webhook_checked_at: "2027-01-02T10:00:00Z",
      enabled_at: "2027-01-02T10:00:00Z",
      disabled_at: null,
      revoked_at: null,
      last_error_code: null,
      last_error_at: null,
      updated_at: "2027-01-02T10:00:00Z",
    }),
  }))
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  await page.goto("/")
  await button("Workflows").click()
  await page.getByLabel("Name", { exact: true }).fill("Telegram UI " + crypto.randomUUID().slice(0, 7))
  await page.getByLabel("Start with").selectOption("daily")
  await button("Create workflow").click()
  await button("Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
  await button("Run Inspector").click()
  const dialog = page.getByRole("dialog", { name: "Run Inspector" })
  const response = page.waitForResponse(item => item.url().endsWith("/sample-inbox") && item.request().method() === "POST")
  await button("Create sample Inbox run").click()
  expect((await response).status()).toBe(202)
  await expect(button("Review Inbox item")).toBeVisible()
  await button("Review Inbox item").click()
  const review = dialog.getByRole("region", { name: "Inbox approval" })
  const connection = review.getByRole("region", { name: "Telegram connection" })
  await expect(connection).toContainText("Enabled")
  await expect(connection).toContainText("@nexus_test_bot")
  await expect(connection).toContainText("424242")
  await expect(connection.getByRole("button", { name: "Disable Telegram", exact: true })).toBeVisible()
  await button("Create proposal").click()
  const channel = review.getByLabel("Delivery channel")
  await expect(channel).toHaveValue("simulate")
  await channel.selectOption("telegram")
  const recipient = review.getByLabel("Recipient", { exact: true })
  await expect(recipient).toHaveValue("telegram:424242")
  await expect(recipient).toHaveAttribute("readonly", "")
  await expect(review).toContainText("Live Telegram destination 424242")
})
