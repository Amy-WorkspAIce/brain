import { expect, test } from "@playwright/test";
import { apiClient, signIn } from "amy-suite-testing/testing";

const call = apiClient(process.env.AMY_URL ?? "http://127.0.0.1:8550");

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "desktop", "one person's saved layout is shared by every screen size, so once is enough");
});

test.afterEach(async () => {
  await call("PUT", "/api/me/settings", { map_layout: "grouped" });
});

test("the map's three layouts: Clustered draws a bubble per kind, Everything none, and the choice is kept", async ({ page }) => {
  await signIn(page);
  await page.goto("/graph");
  const layouts = page.getByRole("radiogroup", { name: "Map layout" });
  await expect(layouts.getByRole("radio")).toHaveCount(3);
  await expect(layouts.getByRole("radio", { name: "Grouped" })).toBeChecked();
  await expect(page.locator(".node.entry").first()).toBeVisible();
  await expect(page.locator("circle.bubble")).toHaveCount(0);

  await layouts.getByText("Clustered").click();
  await expect.poll(() => page.locator("circle.bubble").count()).toBeGreaterThanOrEqual(3);
  expect(await page.locator(".bubble-label").count()).toBe(await page.locator("circle.bubble").count());
  expect(await page.locator(".node.entry").count()).toBeGreaterThanOrEqual(3);
  await expect.poll(async () => ((await call("GET", "/api/me/settings")) as { map_layout: string }).map_layout).toBe("clustered");

  await page.getByRole("button", { name: /^Zoom to project/ }).focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".graph > g")).not.toHaveAttribute("transform", "translate(0 0) scale(1)");

  await page.reload();
  await expect(page.getByRole("radiogroup", { name: "Map layout" }).getByRole("radio", { name: "Clustered" })).toBeChecked();
  await expect.poll(() => page.locator("circle.bubble").count()).toBeGreaterThanOrEqual(3);

  await page.getByRole("radiogroup", { name: "Map layout" }).getByText("Everything").click();
  await expect(page.locator("circle.bubble")).toHaveCount(0);
  expect(await page.locator(".node.entry").count()).toBeGreaterThanOrEqual(3);
});
