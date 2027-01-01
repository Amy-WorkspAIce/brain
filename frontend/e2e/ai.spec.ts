import { expect, test } from "@playwright/test";
import { apiClient, signIn } from "amy-suite-testing/testing";

const fakeAi = process.env.AMY_FAKE_AI_URL ?? "";
const call = apiClient(process.env.AMY_URL ?? "http://127.0.0.1:8550");

type Entry = { id: string; title: string };

async function entries(q: string): Promise<Entry[]> {
  const out = (await call("GET", `/api/entries?q=${encodeURIComponent(q)}`)) as Entry[] | { entries: Entry[] };
  return Array.isArray(out) ? out : out.entries;
}

test.beforeEach(async ({}, info) => {
  test.skip(info.project.name !== "desktop", "once is enough");
  test.skip(!fakeAi, "needs the fake AI (e2e.yml fake-ai: true)");
});

test("talking an entry through with Amy proposes changes, and Save keeps them", async ({ page }) => {
  const sam = (await entries("Sam Rivera")).find((e) => e.title === "Sam Rivera");
  if (!sam) throw new Error("the seed's Sam Rivera is missing");
  await signIn(page);
  await page.goto(`/e/${sam.id}`);
  await page.getByRole("button", { name: "Something wrong? Tell Amy" }).click();
  const talk = page.locator(".talk-entry");
  await talk.locator("textarea").fill("Sam lives in Lisbon now.");
  await talk.getByRole("button", { name: "Send" }).click();
  await expect(talk.locator(".talk-msg.amy")).toContainText("Sam lives in Lisbon", { timeout: 15_000 });
  await expect(talk.locator(".talk-proposal")).toContainText("Lisbon");
  await talk.getByRole("button", { name: /Save/ }).click();
  await expect(talk.locator(".talk-proposal")).toHaveCount(0);
  await expect.poll(async () => (await entries("Lisbon")).some((e) => e.title === "Lisbon")).toBe(true);
});
