import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

/*
 * /miners against `next build && next start` with the dev-only fixtures (see playwright.config.ts:
 * QS_FIXTURES=1, a dead Blob host). Screenshots for the UI gate go to
 * app/.superpowers/sdd/plan/t14-shots/ when SHOTS=1.
 */
const SHOTS = process.env.SHOTS === "1" ? join(process.cwd(), "..", ".superpowers", "sdd", "plan", "t14-shots") : null;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

async function open(page: Page, path: string) {
  await page.goto(path);
  await expect(page.locator("footer")).toBeVisible();
}

async function shot(page: Page, name: string, fullPage = false) {
  // finite animations (the 300 ms entrance fade) jump to their end state first
  if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}.png`), fullPage, animations: "disabled" });
}

async function noHorizontalScroll(page: Page) {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

const chart = (page: Page) => page.getByRole("group", { name: /incentive by round chart/i });

test.describe("/miners", () => {
  test("1440 px: 20-round chart, hover crosshair tooltip, legend filter keeps colours, table toggle", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await open(page, "/miners?fixture=incentive");
    await expect(page.getByText("FIXTURE · synthetic data")).toBeVisible();
    await expect(page.getByTestId("incentive-headline")).toContainText("After round 20, the reference detector earns");
    // the repo is public: the primary leads to the README quickstart
    await expect(page.getByRole("link", { name: "Run a miner" })).toHaveAttribute("href", "https://github.com/1fakhri/quantsnare#run-a-miner");
    // M6: the Sybil rule as numbers
    await expect(page.getByTestId("sybil-rule")).toContainText(/\d hotkeys × 0\.\d{3} = 0\.\d{3}: the same as one hotkey sending that answer/);
    await noHorizontalScroll(page);
    await shot(page, "desktop-incentive");

    // six series: legend carries identity (no end labels past 4)
    await expect(page.locator("path[data-line]")).toHaveCount(6);
    // every round of this fixture is on testnet: no chain switch to mark
    await expect(page.locator("[data-chain-switch]")).toHaveCount(0);
    await expect(page.locator("[data-end-label]")).toHaveCount(0);
    // M8: where kinds share a value, the run is one neutral dashed line naming the count
    await expect(page.locator("path[data-coincident-line]").first()).toHaveAttribute("stroke-dasharray", "4 4");
    await expect(page.locator("[data-coincident-line-label]").first()).toHaveText(/^\d kinds$/);

    // hover: the crosshair snaps to the nearest round and the tooltip lists every series at it
    await chart(page).scrollIntoViewIfNeeded();
    const svg = chart(page).locator("svg");
    const box = (await svg.boundingBox())!;
    await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5);
    const tip = page.getByTestId("chart-tooltip");
    await expect(tip).toBeVisible();
    await expect(tip.getByText(/^Round \d+$/)).toBeVisible();
    await expect(tip.getByRole("listitem")).toHaveCount(6);
    await shot(page, "desktop-chart-hover");
    await page.mouse.move(box.x + box.width - 30, box.y + box.height * 0.5);
    await expect(tip.getByText("Round 20")).toBeVisible();
    // the tooltip stays inside the chart frame near the right edge
    const tipBox = (await tip.boundingBox())!;
    expect(tipBox.x + tipBox.width).toBeLessThanOrEqual(box.x + box.width + 1);
    await page.mouse.move(0, 0);
    await expect(tip).toHaveCount(0);

    // legend filter: survivors keep their stroke
    const stroke = (kind: string) => page.locator(`[data-series="${kind}"] path[data-line]`).getAttribute("stroke");
    const copier = await stroke("copier");
    await page.getByRole("button", { name: "Reference detector" }).click();
    await expect(page.locator('[data-series="reference"]')).toHaveCount(0);
    expect(await stroke("copier")).toBe(copier);
    await shot(page, "desktop-legend-filtered");
    await page.getByRole("button", { name: "Reference detector" }).click();

    // keyboard: one tab stop, arrows move the crosshair, focus ring visible
    await chart(page).focus();
    await expect(page.getByTestId("crosshair")).toHaveAttribute("data-round", "20");
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("ArrowLeft");
    await expect(page.getByTestId("crosshair")).toHaveAttribute("data-round", "18");
    expect(await chart(page).evaluate((el) => getComputedStyle(el).outlineStyle)).toBe("solid");
    await shot(page, "desktop-chart-keyboard");

    // table toggle: a real aria-pressed button; every series and round in a <table>
    // the label switches with the view (UI gate 1 minor); the pressed state is the accent-soft fill
    await page.getByRole("button", { name: "Table view" }).click();
    const toggle = page.getByRole("button", { name: "Chart view" });
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(toggle).toHaveClass(/bg-accent-soft/);
    const table = page.getByRole("table", { name: /incentive per miner kind/i });
    await expect(table.getByRole("columnheader")).toHaveCount(7);
    await expect(table.locator("tbody tr")).toHaveCount(20);
    await shot(page, "desktop-table-view");
    await toggle.click();
    await expect(chart(page)).toBeVisible();

    // per-miner table over 10 rounds
    const miners = page.getByRole("table", { name: /per-miner/i });
    await expect(miners).toContainText("over 10 testnet rounds");
    await miners.scrollIntoViewIfNeeded();
    // M6: the 5 Sybil hotkeys are one summed row, expandable
    const group = miners.getByRole("button", { name: /5 hotkeys/ });
    await expect(group).toHaveAttribute("aria-expanded", "false");
    await expect(miners.locator("tbody tr")).toHaveCount(6);
    await shot(page, "desktop-miner-table");
    await group.click();
    await expect(group).toHaveAttribute("aria-expanded", "true");
    await expect(miners.locator("tbody tr")).toHaveCount(11);
    await shot(page, "desktop-miner-table-sybil-open");
    await group.click();
    await shot(page, "desktop-incentive-full", true);
  });

  test("390 px: the chart fits, end labels drop, the legend wraps; no page-level horizontal scroll", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, "/miners?fixture=incentive");
    await noHorizontalScroll(page);
    await shot(page, "mobile-incentive");
    await chart(page).scrollIntoViewIfNeeded();
    const frame = await chart(page).boundingBox();
    expect(frame!.x).toBeGreaterThanOrEqual(0);
    expect(frame!.x + frame!.width).toBeLessThanOrEqual(390);
    await expect(page.locator("[data-end-label]")).toHaveCount(0);
    const legend = page.getByRole("group", { name: /legend/i });
    expect((await legend.boundingBox())!.height).toBeGreaterThan(60); // wrapped onto several rows
    await shot(page, "mobile-chart");
    // the readout sits under the plot (never over it): the newest round until a tap picks another
    const box = (await chart(page).locator("svg").boundingBox())!;
    const readout = page.getByTestId("chart-tooltip");
    await expect(readout).toContainText("Round 20 · testnet · latest");
    expect((await readout.boundingBox())!.y).toBeGreaterThanOrEqual(box.y + box.height - 1);
    await page.mouse.click(box.x + box.width * 0.4, box.y + box.height * 0.5);
    await expect(readout.getByText(/^Round \d+$/)).toBeVisible();
    await expect(readout).not.toContainText("Round 20");
    await expect(page.getByTestId("crosshair")).not.toHaveAttribute("data-round", "20");
    await noHorizontalScroll(page);
    await shot(page, "mobile-chart-tap");
    await page.getByRole("button", { name: "Table view" }).click();
    await noHorizontalScroll(page);
    await shot(page, "mobile-table-view");
    await page.getByRole("button", { name: "Chart view" }).click();
    // below md the per-miner table is a list of cards: three numbers each, the rest under "More"
    const cards = page.getByRole("list", { name: /per-miner/i });
    await expect(page.getByRole("table", { name: /per-miner/i })).toBeHidden();
    await cards.scrollIntoViewIfNeeded();
    await expect(cards.locator("> li").first().locator("[data-metric]")).toHaveCount(3);
    await noHorizontalScroll(page);
    await shot(page, "mobile-miner-table");
    await cards.locator("> li").first().getByText("More").click();
    await expect(cards.locator("> li").first()).toContainText("EMA");
    await noHorizontalScroll(page);
    await shot(page, "mobile-miner-card-more");
    // touch targets
    expect((await page.getByRole("link", { name: "Run a miner" }).boundingBox())!.height).toBeGreaterThanOrEqual(44);
    expect((await page.getByRole("button", { name: "Table view" }).boundingBox())!.height).toBeGreaterThanOrEqual(44);
  });

  test("M7: the live-like single all-zero round gets a compact notice, the table first, at 1440 and 390", async ({ page }) => {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await open(page, "/miners?fixture=local");
      await expect(chart(page)).toHaveCount(0);
      const notice = page.getByTestId("chart-notice");
      await expect(notice).toContainText("Incentive from the chain is 0 for every kind as of round 1: no validator weights had reached it by then.");
      expect((await notice.boundingBox())!.height).toBeLessThan(160);
      const minersTop = (await page.locator("#miners").boundingBox())!.y;
      expect(minersTop).toBeLessThan((await notice.boundingBox())!.y);
      await noHorizontalScroll(page);
      await shot(page, `notice-${width}`, true);
    }
  });

  for (const [fixture, text, name] of [
    ["local", /Incentive from the chain is 0 for every kind as of round 1/, "live-like-one-round-zero"],
    ["incentive-one", /One round recorded so far/, "one-round"],
    ["incentive-zero", /Incentive from the chain is 0 for every kind in all \d+ recorded rounds/, "all-zero"],
    ["no-fp4", /No incentive recorded yet/, "no-series"],
    ["empty", /No incentive recorded yet/, "empty"],
    ["stale", /Data may be stale: the validator hasn't published in over 4 h/, "stale"],
    ["paused", /Rounds are paused/, "paused"],
    ["error", /Couldn't reach the round feed\./, "error"],
  ] as const) {
    test(`state ${name}`, async ({ page }) => {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.goto(`/miners?fixture=${fixture}`);
      await expect(page.locator("body")).toContainText(text);
      if (fixture === "local") await expect(page.getByText("LOCAL CHAIN", { exact: true }).first()).toBeVisible();
      await noHorizontalScroll(page);
      await shot(page, `desktop-${name}`, true);
      await page.setViewportSize({ width: 390, height: 844 });
      await noHorizontalScroll(page);
      if (["local", "empty", "error", "stale", "incentive-one"].includes(fixture)) await shot(page, `mobile-${name}`, true);
    });
  }

  test("loading: skeletons shaped like the page", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/miners?fixture=loading", { waitUntil: "commit" });
    await expect(page.getByRole("status").filter({ hasText: "Loading incentive" })).toBeAttached();
    await expect(page.locator("[data-skeleton='chart']")).toBeVisible();
    await shot(page, "desktop-loading");
  });

  test("the scoreboard's incentive card links here", async ({ page }) => {
    await open(page, "/?fixture=revealed");
    await page.getByRole("link", { name: "Incentive by round →" }).click();
    await expect(page).toHaveURL(/\/miners$/);
  });
});

test.describe("/miners on a touchscreen", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });

  test("a real tap (pointerdown, no pointermove) picks the tapped round, and a second tap moves it", async ({ page }) => {
    await open(page, "/miners?fixture=incentive");
    await chart(page).scrollIntoViewIfNeeded();
    const box = (await chart(page).locator("svg").boundingBox())!;
    const readout = page.getByTestId("chart-tooltip");
    await expect(readout).toContainText("Round 20 · testnet · latest");
    await page.touchscreen.tap(box.x + box.width * 0.25, box.y + box.height * 0.5);
    const crosshair = page.getByTestId("crosshair");
    await expect(crosshair).toHaveAttribute("data-round", /^[2-5]$/);
    const first = Number(await crosshair.getAttribute("data-round"));
    await expect(readout.getByText(`Round ${first}`, { exact: true })).toBeVisible();
    await page.touchscreen.tap(box.x + box.width * 0.75, box.y + box.height * 0.5);
    await expect(crosshair).toHaveAttribute("data-round", /^1[3-7]$/);
    await shot(page, "mobile-chart-touch-tap");
  });
});
