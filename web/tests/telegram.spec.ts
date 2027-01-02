import { expect, test } from "@playwright/test"

test.use({ reducedMotion: "reduce" })

const now = () => new Date().toISOString()

function statusBody() {
  return {
    provider: "telegram",
    configured: true,
    allowlist_configured: true,
    live_delivery_enabled: true,
    polling_enabled: false,
    webhook_secret_configured: true,
    input_mode: "webhook",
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
  }
}

function makeApproval(runId: string) {
  const stamp = now()
  return {
    id: crypto.randomUUID(),
    run_id: runId,
    node_id: "save",
    version_id: crypto.randomUUID(),
    revision: 1,
    previous_id: null,
    recipient: "telegram:424242",
    text: "Approved synthetic message",
    status: "approved",
    initiator: "owner",
    payload_hash: "a".repeat(64),
    created_at: stamp,
    expires_at: "2099-01-01T00:00:00Z",
    decided_at: stamp,
    simulated_at: null,
    changed_fields: [],
    provider: "telegram",
    destination: "424242",
  }
}

function makePart(status = "pending", extra: Record<string, unknown> = {}) {
  return {
    part_index: 1,
    text: "Approved synthetic message",
    status,
    error_code: null,
    http_status: null,
    provider_message_id: null,
    uncertainty_id: null,
    attempts: 0,
    sent_at: null,
    updated_at: now(),
    ...extra,
  }
}

function makeDelivery(approval: any, status: string, extra: Record<string, unknown> = {}) {
  const stamp = now()
  return {
    id: crypto.randomUUID(),
    approval_id: approval.id,
    run_id: approval.run_id,
    node_id: approval.node_id,
    version_id: approval.version_id,
    approval_revision: approval.revision,
    provider: "telegram",
    destination_chat_id: "424242",
    connection_generation: 2,
    payload_hash: approval.payload_hash,
    content_hash: "c".repeat(64),
    status,
    error_code: null,
    http_status: null,
    retry_after: null,
    attempts: 0,
    next_attempt_at: null,
    created_at: stamp,
    updated_at: stamp,
    completed_at: null,
    reconciled_at: null,
    parts: [makePart()],
    events: [],
    ...extra,
  }
}

async function createSampleRun(page: any) {
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  await page.goto("/")
  await button("Workflows").click()
  await page.getByLabel("Name", { exact: true }).fill("Telegram " + crypto.randomUUID().slice(0, 7))
  await page.getByLabel("Start with").selectOption("daily")
  await button("Create workflow").click()
  await button("Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
  await button("Run Inspector").click()
  const response = page.waitForResponse((item: any) => item.url().endsWith("/sample-inbox") && item.request().method() === "POST")
  await button("Create sample Inbox run").click()
  const result = await response
  expect(result.status()).toBe(202)
  const { run_id } = await result.json()
  await expect(button("Review Inbox item")).toBeVisible()
  return String(run_id)
}

async function routeReviewMocks(page: any, runId: string, approval: any, state: { delivery: any }, options: {
  failHistoryOnce?: boolean
  onAttempt?: (key: string) => any
  onReconcile?: (body: any, key: string) => any
} = {}) {
  let failHistory = options.failHistoryOnce === true
  const attemptKeys: string[] = []
  const reconcileBodies: any[] = []
  await page.route("**/api/v1/integrations/telegram/status", (route: any) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(statusBody()) }))
  await page.route(`**/api/v1/inbox/${runId}/save/approvals`, (route: any) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([approval]) }))
  await page.route(`**/api/v1/inbox/${runId}/save/deliveries`, (route: any) => {
    if (route.request().method() !== "GET") return route.continue()
    if (failHistory) {
      failHistory = false
      return route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ code: "storage_unavailable", message: "History temporarily unavailable", retryable: true, request_id: "r" }),
      })
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(state.delivery ? [state.delivery] : []),
    })
  })
  await page.route(`**/api/v1/approvals/${approval.id}/deliveries`, (route: any) => {
    if (route.request().method() !== "POST") return route.continue()
    if (!state.delivery) state.delivery = makeDelivery(approval, "ready")
    return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(state.delivery) })
  })
  const delivery = state.delivery
  if (delivery) {
    await page.route(`**/api/v1/deliveries/${delivery.id}/attempt`, (route: any) => {
      const body = route.request().postDataJSON()
      attemptKeys.push(body.idempotency_key)
      if (options.onAttempt) {
        const reply = options.onAttempt(body.idempotency_key)
        return route.fulfill({
          status: reply.status ?? 200,
          contentType: "application/json",
          body: JSON.stringify(reply.body),
        })
      }
      state.delivery = makeDelivery(approval, "delivered", {
        attempts: 1,
        http_status: 200,
        completed_at: now(),
        parts: [makePart("delivered", { provider_message_id: 9001, attempts: 1, http_status: 200, sent_at: now() })],
      })
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(state.delivery) })
    })
    await page.route(`**/api/v1/deliveries/${delivery.id}/reconcile`, (route: any) => {
      const body = route.request().postDataJSON()
      reconcileBodies.push(body)
      if (options.onReconcile) {
        const reply = options.onReconcile(body, body.idempotency_key)
        return route.fulfill({
          status: reply.status ?? 200,
          contentType: "application/json",
          body: JSON.stringify(reply.body),
        })
      }
      return route.continue()
    })
  }
  return { attemptKeys, reconcileBodies }
}

test("shows Telegram connection state and binds a proposal to the authorized destination", async ({ page }) => {
  await page.route("**/api/v1/integrations/telegram/status", route => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(statusBody()),
  }))
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  const runId = await createSampleRun(page)
  await button("Review Inbox item").click()
  const dialog = page.getByRole("dialog", { name: "Run Inspector" })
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
  expect(runId).toBeTruthy()
})

test("surfaces history failure, handles a lost send response and hides the terminal send button", async ({ page }) => {
  const runId = await createSampleRun(page)
  const approval = makeApproval(runId)
  const state: { delivery: any } = { delivery: undefined }
  const { attemptKeys } = await routeReviewMocks(page, runId, approval, state, {
    failHistoryOnce: true,
    onAttempt: () => {
      state.delivery = makeDelivery(approval, "delivered", {
        attempts: 1,
        http_status: 200,
        completed_at: now(),
        parts: [makePart("delivered", { provider_message_id: 9001, attempts: 1, http_status: 200, sent_at: now() })],
      })
      return {
        status: 500,
        body: { code: "internal_error", message: "Response lost after delivery", retryable: true, request_id: "lost" },
      }
    },
  })
  // The delivery id is created only after the first send click, so install the attempt route dynamically.
  let attemptRouteInstalled = false
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  await page.route("**/api/v1/deliveries/*/attempt", route => {
    const body = route.request().postDataJSON()
    attemptKeys.push(body.idempotency_key)
    state.delivery = makeDelivery(approval, "delivered", {
      attempts: 1,
      http_status: 200,
      completed_at: now(),
      parts: [makePart("delivered", { provider_message_id: 9001, attempts: 1, http_status: 200, sent_at: now() })],
    })
    attemptRouteInstalled = true
    return route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ code: "internal_error", message: "Response lost after delivery", retryable: true, request_id: "lost" }),
    })
  })
  await button("Review Inbox item").click()
  const dialog = page.getByRole("dialog", { name: "Run Inspector" })
  const review = dialog.getByRole("region", { name: "Inbox approval" })
  await expect(review.getByRole("alert")).toContainText("History temporarily unavailable")
  await button("Retry history").click()
  await expect(review.getByRole("alert")).toHaveCount(0)
  await button("Send via Telegram").click()
  await expect(review.getByRole("alert")).toContainText("Response lost after delivery")
  await expect(review).toContainText("Delivered")
  await expect(review).toContainText("Telegram message 9001")
  await expect(button("Send via Telegram")).toHaveCount(0)
  expect(attemptRouteInstalled).toBe(true)
  expect(attemptKeys).toHaveLength(1)
})

test("retries a retryable delivery only when available and shows terminal state", async ({ page }) => {
  const runId = await createSampleRun(page)
  const approval = makeApproval(runId)
  const retryable = makeDelivery(approval, "retryable", {
    attempts: 1,
    error_code: "rate_limited",
    http_status: 429,
    retry_after: 1,
    next_attempt_at: new Date(Date.now() - 1000).toISOString(),
    parts: [makePart("pending", { error_code: "rate_limited", http_status: 429, attempts: 1 })],
  })
  const state: { delivery: any } = { delivery: retryable }
  const { attemptKeys } = await routeReviewMocks(page, runId, approval, state, {
    onAttempt: () => {
      state.delivery = makeDelivery(approval, "delivered", {
        attempts: 2,
        http_status: 200,
        completed_at: now(),
        parts: [makePart("delivered", { provider_message_id: 9002, attempts: 2, http_status: 200, sent_at: now() })],
      })
      return { status: 200, body: state.delivery }
    },
  })
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  await button("Review Inbox item").click()
  const dialog = page.getByRole("dialog", { name: "Run Inspector" })
  const review = dialog.getByRole("region", { name: "Inbox approval" })
  await expect(review.getByRole("button", { name: "Retry delivery", exact: true })).toBeEnabled()
  await expect(button("Send via Telegram")).toHaveCount(0)
  await button("Retry delivery").click()
  await expect(review).toContainText("Delivered")
  await expect(review).toContainText("Telegram message 9002")
  await expect(review.getByRole("button", { name: "Retry delivery", exact: true })).toHaveCount(0)
  expect(attemptKeys).toHaveLength(1)
})

test("shows the exact uncertain part and rejects stale reconciliation", async ({ page }) => {
  const runId = await createSampleRun(page)
  const approval = makeApproval(runId)
  const unknown = makeDelivery(approval, "unknown", {
    attempts: 1,
    error_code: "request_timeout",
    parts: [makePart("unknown", {
      text: "Exact uncertain 😀 payload",
      error_code: "request_timeout",
      uncertainty_id: "unc-1",
      attempts: 1,
    })],
  })
  const state: { delivery: any } = { delivery: unknown }
  const { reconcileBodies } = await routeReviewMocks(page, runId, approval, state, {
    onReconcile: body => {
      if (body.uncertainty_id === "unc-1") {
        state.delivery = {
          ...unknown,
          parts: [{ ...unknown.parts[0], uncertainty_id: "unc-2" }],
        }
        return {
          status: 409,
          body: { code: "stale_uncertainty", message: "This uncertainty was already resolved or replaced", retryable: false, request_id: "stale" },
        }
      }
      state.delivery = {
        ...unknown,
        status: "delivered",
        error_code: null,
        reconciled_at: now(),
        completed_at: now(),
        parts: [{ ...unknown.parts[0], status: "delivered", uncertainty_id: null, provider_message_id: 9003, sent_at: now() }],
      }
      return { status: 200, body: state.delivery }
    },
  })
  const button = (name: string) => page.getByRole("button", { name, exact: true })
  await button("Review Inbox item").click()
  const dialog = page.getByRole("dialog", { name: "Run Inspector" })
  const review = dialog.getByRole("region", { name: "Inbox approval" })
  await expect(review).toContainText("Exact uncertain part 1")
  await expect(review).toContainText("unc-1")
  await expect(review.locator("pre").filter({ hasText: "Exact uncertain 😀 payload" })).toBeVisible()
  await expect(button("Send via Telegram")).toHaveCount(0)
  await button("Mark delivered").click()
  await expect(review.getByRole("alert")).toContainText("already resolved or replaced")
  await expect(review).toContainText("unc-2")
  await button("Mark delivered").click()
  await expect(review).toContainText("Delivered")
  await expect(review.getByRole("button", { name: "Mark delivered", exact: true })).toHaveCount(0)
  expect(reconcileBodies.map(body => body.uncertainty_id)).toEqual(["unc-1", "unc-2"])
  expect(reconcileBodies.every(body => body.part_index === 1 && body.outcome === "delivered")).toBe(true)
})
