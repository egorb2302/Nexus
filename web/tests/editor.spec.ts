import { expect, test, type Page } from "@playwright/test"

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true })
const step = (page: Page, id: string) => page.locator('.react-flow__node[data-id="' + id + '"]')
const saved = (page: Page) => expect(button(page, "Save draft")).toHaveText("Saved")

async function create(page: Page, kind = "daily") {
  await page.goto("/")
  await expect(page).toHaveURL(/\/editor\/$/)
  await button(page, "Workflows").click()
  const name = "Test " + crypto.randomUUID().slice(0, 7)
  await page.getByLabel("Name", { exact: true }).fill(name)
  await page.getByLabel("Start with").selectOption(kind)
  await button(page, "Create workflow").click()
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible()
  await saved(page)
  const id = await page.evaluate(() => localStorage.getItem("nexus.lastWorkflow"))
  return "/api/v1/workflows/" + id + "/draft"
}

async function drag(page: Page, from: {x:number;y:number}, to: {x:number;y:number}) {
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move(to.x, to.y, { steps: 18 })
  await page.mouse.up()
}

test("change, drag, undo, reopen and publish a daily graph", async ({ page }) => {
  const errors: string[] = []
  page.on("pageerror", e => errors.push(e.message))
  const path = await create(page)
  await expect(page.locator(".react-flow__node")).toHaveCount(9)
  await expect(page.locator(".react-flow__edge")).toHaveCount(9)
  const input = page.getByLabel("Hours", { exact: true })
  const scale = button(page, "Reset zoom")
  const before = await scale.innerText()
  await page.mouse.move(660,500)
  await page.mouse.wheel(0,2400)
  await page.waitForTimeout(300)
  await expect(scale).toHaveText(before)
  await button(page, "Zoom in").click()
  await expect(scale).not.toHaveText(before)
  await button(page, "Fit").click()
  await expect(scale).toHaveText(before)
  await input.fill("-2")
  await expect(button(page, "Publish")).toBeDisabled()
  await expect(page.getByRole("alert")).toBeVisible()
  await input.fill("72")
  await button(page, "Undo").click()
  await expect(input).toHaveValue("48")
  await button(page, "Redo").click()
  await expect(input).toHaveValue("72")
  const pos = (await step(page, "waiting").boundingBox())!
  await drag(page, { x:pos.x + 46, y:pos.y + 24 }, { x:pos.x + 46, y:pos.y - 36 })
  await saved(page)
  const draft = await (await page.request.get(path)).json()
  expect(draft.layout.waiting.y).toBeLessThan(-30)
  expect(draft.graph.nodes.find((n: {id:string}) => n.id === "waiting").config).toEqual({ hours:72 })
  await page.reload()
  await expect(input).toHaveValue("72")
  await expect(page.locator(".react-flow__edge")).toHaveCount(9)
  await expect(step(page,"waiting")).toHaveCSS("transform", /matrix\(1, 0, 0, 1, 666, -/)
  await button(page, "Validate").click()
  await expect(page.locator(".notice")).toContainText("Valid · Revision")
  await button(page, "Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
  await page.reload()
  await button(page, "Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
  expect(errors).toEqual([])
})

test("connect ports by drag, explain a bad edge and repair from the keyboard", async ({ page }) => {
  await create(page)
  await button(page, "Connections").click()
  await button(page, "Disconnect extract.tasks from waiting.tasks").click()
  await expect(page.locator(".react-flow__edge")).toHaveCount(8)
  await button(page, "Publish").click()
  await expect(page.locator(".notice")).toContainText("unreachable")
  const center = async (id: string, type: string) => {
    const rect = (await step(page, id).locator(".react-flow__handle." + type).boundingBox())!
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 }
  }
  await drag(page, await center("calendar","source"), await center("waiting","target"))
  await expect(page.locator(".notice")).toContainText("TaskList")
  await expect(page.locator(".notice")).toContainText("EventList")
  await drag(page, await center("extract","source"), await center("waiting","target"))
  await expect(page.locator(".react-flow__edge")).toHaveCount(9)
  await step(page, "waiting").focus()
  await page.keyboard.press("Control+z")
  await expect(page.locator(".react-flow__edge")).toHaveCount(8)
  await page.getByLabel("Source port").selectOption("extract.tasks")
  await button(page, "Connect").click()
  await button(page, "Validate").click()
  await expect(page.locator(".notice")).toContainText("Valid · Revision")
  await saved(page)
})

test("create a working graph from the palette, delete and undo", async ({ page }) => {
  await create(page, "manual")
  for (const [label, input] of [["Extract tasks","start.out"],["Compose brief","extract_tasks.tasks"],["Inbox","compose_brief.brief"]]) {
    await button(page, label).click()
    await button(page, "Connections").click()
    await page.getByLabel("Source port").selectOption(input)
    await button(page, "Connect").click()
  }
  await button(page, "Delete node").click()
  await expect(page.locator(".react-flow__node")).toHaveCount(3)
  await button(page, "Undo").click()
  await expect(page.locator(".react-flow__node")).toHaveCount(4)
  await button(page, "Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
})

test("two tabs can keep both drafts after a conflict", async ({ page, context }) => {
  const path = await create(page)
  const other = await context.newPage()
  await other.goto("/editor/")
  await expect(other.getByLabel("Hours", {exact:true})).toHaveValue("48")
  await button(page, "Increase hours").click()
  await saved(page)
  await button(other, "Decrease hours").click()
  await expect(other.locator(".notice")).toContainText("Draft changed")
  await loseCreateResponse(other)
  await button(other, "Save a copy").click()
  await expect(other.locator(".notice")).toContainText("Cannot reach")
  await button(other, "Decrease hours").click()
  await button(other, "Save a copy").click()
  await expect(other.locator("h1")).toContainText("(copy)")
  await other.reload()
  await expect(other.getByLabel("Hours", {exact:true})).toHaveValue("46")
  const original = await (await page.request.get(path)).json()
  expect(original.graph.nodes.find((n:{id:string}) => n.id === "waiting").config.hours).toBe(49)
  const items = await (await page.request.get("/api/v1/workflows")).json()
  expect(items.filter((w: { name:string }) => w.name === original.name + " (copy)")).toHaveLength(1)
  await page.reload()
  await expect(page.locator("h1")).toHaveText(original.name)
  await expect(page.getByLabel("Hours", {exact:true})).toHaveValue("49")
})

async function loseCreateResponse(page: Page) {
  let lost = false
  await page.route("**/api/v1/workflows", async route => {
    if (lost || route.request().method() !== "POST") return route.continue()
    lost = true
    const response = await route.fetch()
    expect(response.status()).toBe(201)
    await route.abort("failed")
  })
}

test("retry a lost creation receipt without duplicating the draft", async ({ page }) => {
  await page.goto("/editor/")
  await loseCreateResponse(page)
  await button(page,"Workflows").click()
  const name = "Retry " + crypto.randomUUID().slice(0, 8)
  await page.getByLabel("Name", {exact:true}).fill(name)
  await button(page, "Create workflow").click()
  await expect(page.getByRole("alert")).toContainText("Cannot reach")
  await button(page, "Create workflow").click()
  await expect(page.locator("h1")).toHaveText(name)
  const items = await (await page.request.get("/api/v1/workflows")).json()
  expect(items.filter((w: { name:string }) => w.name === name)).toHaveLength(1)
})

test("repair an invisible draft edge even when both nodes are missing", async ({ page }) => {
  const path = await create(page)
  const { graph, revision } = await (await page.request.get(path)).json()
  graph.edges.push({ from:"absent.out", to:"gone.tasks" })
  const put = await page.request.put(path, { data: {
    graph, expected_revision: revision, idempotency_key: crypto.randomUUID(),
  } })
  expect(put.ok()).toBeTruthy()
  await page.reload()
  await button(page,"Validate").click()
  await expect(page.getByRole("alert")).toContainText("absent.out → gone.tasks")
  await button(page,"Disconnect").click()
  await button(page,"Publish").click()
  await expect(page.locator(".notice")).toHaveText("Published version 1")
})

test("a failed startup draft leaves the other workflows accessible", async ({ page }) => {
  await create(page)
  const name = await page.locator("h1").innerText()
  await page.route("**/workflows/*/draft", route => route.fulfill({
    status: 422, json: { code:"unsupported_number", message:"Cannot read this number exactly" },
  }), { times: 1 })
  await page.reload()
  await expect(page.getByRole("dialog")).toBeVisible()
  await expect(page.getByRole("alert")).toContainText("Cannot read this number")
  await page.getByRole("dialog").getByRole("button", {name: new RegExp(name)}).click()
  await expect(page.locator("h1")).toHaveText(name)
})

test("phone touch selection and narrow viewport fit", async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, hasTouch:true, viewport:{ width:375, height:812 } })
  await create(page)
  for (const [width, height] of [[320,667],[375,812],[768,980]]) {
    await page.setViewportSize({ width, height })
    await button(page,"Fit").click()
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
    await expect(step(page,"save")).toBeInViewport({ratio:0.99})
  }
  await page.setViewportSize({ width:375,height:812 })
  await step(page,"waiting").tap()
  await button(page,"Increase hours").tap()
  await saved(page)
  await button(page, "Close inspector").tap()
  await button(page, "Add node").tap()
  await button(page, "Filter waiting").tap()
  await expect(page.locator(".react-flow__node")).toHaveCount(10)
  await button(page, "Undo").tap()
  await saved(page)
  await page.reload()
  await step(page,"waiting").tap()
  await expect(page.getByLabel("Hours", {exact:true})).toHaveValue("49")
  await page.close()
})
