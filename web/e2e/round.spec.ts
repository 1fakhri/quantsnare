import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

/*
 * The round view against `next build && next start` with the dev-only fixtures (see
 * playwright.config.ts: QS_FIXTURES=1, a dead Blob host). Screenshots for the UI gate go to
 * app/.superpowers/sdd/plan/t13-shots/ when SHOTS=1.
 */
const SHOTS = process.env.SHOTS === "1" ? join(process.cwd(), "..", ".superpowers", "sdd", "plan", "t13-shots") : null;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

async function open(page: Page, path: string) {
  await page.goto(path);
  await expect(page.locator("footer")).toBeVisible();
}

async function shot(page: Page, name: string, fullPage = false) {
  if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}.png`), fullPage });
}

async function noHorizontalScroll(page: Page) {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

test.describe("round view", () => {
  test("1440 px: Verify plan hash on the plan_canonical bytes → ✓ MATCH", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await open(page, "/rounds/3?fixture=revealed");
    await shot(page, "desktop-revealed");
    await page.getByRole("button", { name: "Verify plan hash" }).click();
    const result = page.getByTestId("verify-result");
    await expect(result).toHaveAttribute("data-outcome", "match");
    await expect(result).toContainText("✓ MATCH");
    // honest two-step story: step 1 is the document's recorded hash, step 2 (directly under it) is the chain
    await expect(page.getByRole("status")).toContainText("recorded in this document");
    const step2 = page.getByText("Step 2 · the chain");
    const gap = (await step2.boundingBox())!.y - ((await result.boundingBox())!.y + (await result.boundingBox())!.height);
    expect(gap).toBeLessThan(40);
    // computed equals committed, side by side
    const committed = (await page.getByTestId("hash-committed").textContent())!.replace(/\s/g, "");
    expect((await page.getByTestId("hash-computed").textContent())!.replace(/\s/g, "")).toBe(committed);
    // after a run the button says what it found and when, as a ghost (UI gate 1 minor)
    const again = page.getByRole("button", { name: /^Re-run \(matched \d\d:\d\d:\d\d\)$/ });
    await expect(again).toBeVisible();
    // verify panel left, timeline right
    const verify = await again.boundingBox();
    const timeline = await page.getByRole("list", { name: "Round timeline" }).boundingBox();
    expect(timeline!.x).toBeGreaterThan(verify!.x + 300);
    await noHorizontalScroll(page);
    // at 1440 the whole matrix fits: every miner column and the network column, no inner scroll
    const scroller = page.getByRole("table", { name: /reveal matrix/i }).locator("xpath=..");
    expect(await scroller.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    await shot(page, "desktop-revealed-match");
    await page.getByRole("heading", { name: "Reveal matrix" }).scrollIntoViewIfNeeded();
    await shot(page, "desktop-revealed-full", true);
  });

  test("fallback: a document without plan_canonical (live round 1) re-serializes → ✓ MATCH", async ({ page }) => {
    await open(page, "/rounds/1?fixture=local");
    await expect(page.getByText(/re-serialized in your browser/)).toBeVisible();
    await page.getByRole("button", { name: "Verify plan hash" }).click();
    await expect(page.getByTestId("verify-result")).toHaveAttribute("data-outcome", "match");
  });

  test("tampered: a published plan that isn't the committed one → ✗ MISMATCH", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await open(page, "/rounds/3?fixture=tampered");
    await page.getByRole("button", { name: "Verify plan hash" }).click();
    await expect(page.getByTestId("verify-result")).toHaveAttribute("data-outcome", "mismatch");
    // M11: the whole page reacts
    await expect(page.getByTestId("round-pill")).toHaveText("Hash mismatch");
    await expect(page.getByTestId("unverified-figures")).toBeVisible();
    await expect(page.getByTestId("matrix-mismatch")).toBeVisible();
    await shot(page, "desktop-tampered-mismatch");
  });

  test("390 px: no page-level horizontal scroll; the matrix scrolls inside with a sticky first column", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, "/rounds/3?fixture=revealed");
    await noHorizontalScroll(page);
    await shot(page, "mobile-revealed");
    const table = page.getByRole("table", { name: /reveal matrix/i });
    const scroller = table.locator("xpath=..");
    const overflow = await scroller.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(overflow).toBeGreaterThan(100);
    const firstHeader = table.locator("tbody th").first();
    const before = (await firstHeader.boundingBox())!.x;
    await scroller.evaluate((el) => (el.scrollLeft = 400));
    await expect.poll(async () => (await firstHeader.boundingBox())!.x).toBe(before); // sticky
    await noHorizontalScroll(page);
    await table.scrollIntoViewIfNeeded();
    await shot(page, "mobile-matrix-scrolled");
    // the primary action is a 44 px target
    const button = await page.getByRole("button", { name: "Verify plan hash" }).boundingBox();
    expect(button!.height).toBeGreaterThanOrEqual(44);
  });

  test("filter chips and keyboard navigation in the matrix", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await open(page, "/rounds/3?fixture=revealed");
    const rows = page.getByRole("table", { name: /reveal matrix/i }).locator("tbody tr");
    await expect(rows).toHaveCount(20);
    await page.getByRole("button", { name: /^Plants/ }).click();
    await expect(page.getByRole("button", { name: /^Plants/ })).toHaveAttribute("aria-pressed", "true");
    await expect(rows).toHaveCount(10);
    await page.getByRole("button", { name: /^All/ }).click();
    // one tab stop into the matrix, then arrows
    const first = page.locator('[data-cell][tabindex="0"]');
    await first.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.locator(":focus")).toHaveAttribute("data-col", "1");
    await expect(page.getByTestId("matrix-readout")).toContainText("Reference detector");
    const outline = await page.locator(":focus").evaluate((el) => getComputedStyle(el).outlineStyle);
    expect(outline).toBe("solid");
    await page.getByRole("heading", { name: "Reveal matrix" }).scrollIntoViewIfNeeded();
    await shot(page, "desktop-matrix-focus");
  });

  test("sealed: hatched matrix, Verify disabled until the reveal, countdown", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await open(page, "/rounds/4?fixture=sealed");
    await expect(page.getByRole("button", { name: "Verify plan hash" })).toBeDisabled();
    await expect(page.getByText(/reveals in \d\d:\d\d/)).toBeVisible();
    await noHorizontalScroll(page);
    await shot(page, "desktop-sealed");
    await page.setViewportSize({ width: 390, height: 844 });
    await noHorizontalScroll(page);
    await shot(page, "mobile-sealed");
  });

  for (const [path, title, name] of [
    ["/rounds/4?fixture=stale", /Round 4/, "stale"],
    ["/rounds/4?fixture=failed", /Round 4 failed/, "failed"],
    ["/rounds/4?fixture=paused", /Round 4 was paused/, "paused"],
    ["/rounds/99?fixture=revealed", /No round 99/, "not-found"],
    ["/rounds/12?fixture=window", /older than the 50-round window/, "older"],
    ["/rounds/2?fixture=unreadable", /can.t be read/, "unreadable"],
  ] as const) {
    test(`state ${name}`, async ({ page }) => {
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page, path);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(title);
      const robots = page.locator('meta[name="robots"]');
      if (["not-found", "older", "unreadable"].includes(name)) await expect(robots.first()).toHaveAttribute("content", /noindex/);
      else await expect(robots).toHaveCount(0);
      await shot(page, `desktop-${name}`);
      await page.setViewportSize({ width: 390, height: 844 });
      await noHorizontalScroll(page);
      if (name === "failed") await shot(page, "mobile-failed");
      if (name === "failed") await expect(page.getByText(/^It aborted after its plan was committed/)).toBeVisible();
    });
  }

  // a known reason is a sentence, an unknown one the general text; the raw string is not even in the HTML
  for (const [id, text, raw] of [
    [4, /^The drand beacon, .* so nobody was scored\.$/, "beacon_unreachable"],
    [5, /^The validator lost its own connection .* so nobody was scored\.$/, "validator_offline"],
    [6, /^OpenRouter, .* so nobody was scored\.$/, "provider_unreachable"],
    [7, /^It aborted after its plan was committed/, "disk_full"],
    [8, /^The round ran too long .* so nobody was scored\.$/, "too_late_to_seal"],
  ] as const) {
    test(`failed round, reason ${raw}`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page, `/rounds/${id}?fixture=failed-reasons`);
      await expect(page.getByText(text)).toBeVisible();
      await noHorizontalScroll(page);
      expect(await page.content()).not.toContain(raw);
    });
  }

  test("no planted endpoint available: never 'No sealed verdict opened'", async ({ page }) => {
    await open(page, "/rounds/4?fixture=no-plants");
    await expect(page.getByText(/No planted endpoint was available, so there was nothing to catch this round\./)).toBeVisible();
    await expect(page.locator("body")).not.toContainText("No sealed verdict opened");
  });

  test("non-integer ids are a 404", async ({ page }) => {
    const res = await page.goto("/rounds/abc");
    await expect(page.getByRole("heading", { name: "Nothing here" })).toBeVisible();
    // this fixture build renders on demand and streams (loading.tsx), which fixes a 200 before
    // notFound() runs; Next then marks the streamed 404 noindex. The ISR production build answers 404.
    if (res?.status() !== 404) {
      expect(res?.status()).toBe(200);
      expect(await page.locator('meta[name="robots"][content*="noindex"]').count()).toBeGreaterThan(0);
    }
  });

  test("the scoreboard links the round view", async ({ page }) => {
    await open(page, "/?fixture=revealed");
    await page.locator('a[data-link="clock"]').click();
    await expect(page).toHaveURL(/\/rounds\/3$/);
  });
});
