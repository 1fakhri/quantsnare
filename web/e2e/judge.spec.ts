import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

/*
 * /judge against `next build && next start` with the dev-only fixtures (see playwright.config.ts:
 * QS_FIXTURES=1, a dead Blob host). Screenshots for the UI gate go to
 * app/.superpowers/sdd/plan/t15-shots/ when SHOTS=1.
 */
const SHOTS = process.env.SHOTS === "1" ? join(process.cwd(), "..", ".superpowers", "sdd", "plan", "t15-shots") : null;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

async function open(page: Page, path: string) {
  await page.goto(path);
  await expect(page.locator("footer")).toBeVisible();
}

async function shot(page: Page, name: string, fullPage = false) {
  if (SHOTS) await page.screenshot({ path: join(SHOTS, `${name}.png`), fullPage, animations: "disabled" });
}

async function noHorizontalScroll(page: Page) {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

for (const [name, width] of [
  ["desktop", 1440],
  ["mobile", 390],
] as const) {
  test.describe(`/judge at ${width} px`, () => {
    test.use({ viewport: { width, height: name === "desktop" ? 1000 : 844 } });

    test("revealed: testnet checklist, netuid and taostats link, API docs; the primary copy works", async ({ page, context }) => {
      await context.grantPermissions(["clipboard-read", "clipboard-write"]);
      await open(page, "/judge?fixture=revealed");
      // on testnet all five run; the netuid links to taostats and the CLI command can be copied
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Verify it yourself: five checks run now");
      await expect(page.locator("ol > li")).toHaveCount(5);
      await expect(page.locator("[data-readonly-command]")).toHaveCount(0);
      await expect(page.getByText("LOCAL CHAIN", { exact: true })).toHaveCount(0);
      // the fixture's netuid is synthetic (417): the page shows whatever the documents say
      await expect(page.getByRole("link", { name: /Open netuid 417 on taostats/ })).toHaveAttribute("href", "https://test.taostats.io/subnets/417");
      await expect(page.locator('pre[aria-label="quantsnare CLI"]')).toContainText("QS_NETWORK='test' uvx");
      // what it catches and misses: right under the hero, a real table that fits the screen
      const misses = page.getByRole("table", { name: /testnet rounds 11–21/i });
      await expect(misses).toBeVisible();
      await expect(misses.getByRole("row", { name: /4-bit mixed into part of a provider's calls.*0 of 14/ })).toBeVisible();
      const box = (await misses.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      expect(box.y).toBeLessThan((await page.getByRole("heading", { level: 2, name: "Five checks" }).boundingBox())!.y);
      // step 5 leads with testnet
      await expect(page.locator("#run-a-miner pre[aria-label]").first()).toContainText("cd quantsnare/subnet\nuv sync");
      await expect(page.locator("#run-a-miner")).toContainText("btcli -n test subnets register --netuid 803");
      // step badges sit above their titles
      for (let i = 0; i < 5; i++) {
        const li = page.locator("ol > li").nth(i);
        const tag = (await li.locator("[data-state-tag]").boundingBox())!;
        const h3 = (await li.locator("h3").boundingBox())!;
        expect(tag.y + tag.height).toBeLessThanOrEqual(h3.y + 1);
      }
      if (name === "mobile") {
        await expect(page.getByTestId("expected-pairs")).toBeVisible();
        await page.getByTestId("expected-pairs").scrollIntoViewIfNeeded();
        await shot(page, `${name}-step4-pairs`);
      } else {
        // C8: the API docs' heading, lede and mini TOC stay beside the long right column
        const toc = page.getByRole("navigation", { name: "Signed buyer API sections" });
        await page.locator("#api-errors").scrollIntoViewIfNeeded();
        await expect(toc).toBeInViewport();
        await shot(page, `${name}-api-sticky`);
      }
      await expect(page.getByRole("heading", { name: "Signed buyer API" })).toBeVisible();
      await noHorizontalScroll(page);
      await shot(page, `${name}-revealed`);
      await shot(page, `${name}-revealed-full`, true);

      // the primary action: the morph to "Copied" (retried until the client leaf has hydrated)
      const hero = page.locator("main > section").first();
      await expect(async () => {
        await hero.getByRole("button", { name: "Copy verify command" }).click();
        await expect(hero.getByRole("button", { name: "Copied" })).toBeVisible({ timeout: 500 });
      }).toPass();
      // the Windows clipboard stores CRLF line endings; the copied text is otherwise exact
      const copied = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");
      expect(copied).toContain("/rounds/3.json");
      expect(copied).toContain('MATCH" if h == d["plan_hash"]');
      await shot(page, `${name}-copied`);
      await expect(hero.getByRole("button", { name: "Copy verify command" })).toBeVisible({ timeout: 3000 });

      // a step's copy field, by keyboard
      const step4 = page.locator("ol > li").nth(3);
      await step4.getByRole("button", { name: "Copy" }).focus();
      await page.keyboard.press("Enter");
      await expect(step4.getByRole("button", { name: "Copied" })).toBeVisible();
      expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n")).toMatch(/^curl -fsSO https:\/\/quantsnare\.vercel\.app\/call_api\.py\nuv run call_api\.py --receiver '5/);
    });

    test("empty: no revealed round, placeholders, no crash", async ({ page }) => {
      await open(page, "/judge?fixture=empty");
      await expect(page.getByText("No round has been revealed yet.")).toBeVisible();
      await expect(page.locator("ol > li")).toHaveCount(5);
      // nothing dead to copy before the first reveal
      const hero = page.locator("main > section").first();
      await expect(hero.getByRole("button", { name: "Available after the first reveal" })).toBeDisabled();
      await noHorizontalScroll(page);
      await shot(page, `${name}-empty`);
    });

    test("local chain: the honest explorer state, never a dead link", async ({ page }) => {
      await open(page, "/judge?fixture=local");
      await expect(page.getByText(/This subnet runs on a local chain, which has no public explorer/)).toBeVisible();
      await expect(page.getByRole("link", { name: /taostats/i })).toHaveCount(0);
      // a local-chain round's chain check is read-only and says why
      const readonly = page.locator("[data-readonly-command]");
      await expect(readonly).toContainText("can't be checked against a public chain");
      await expect(readonly.getByRole("button")).toHaveCount(0);
      await expect(page.getByText("LOCAL CHAIN", { exact: true }).first()).toBeVisible();
      await noHorizontalScroll(page);
      await shot(page, `${name}-local`);
    });
  });
}

test("the landing's secondary link and the header both lead to /judge", async ({ page }) => {
  await open(page, "/?fixture=revealed");
  await expect(page.getByRole("link", { name: "Verify it yourself →" })).toHaveAttribute("href", "/judge");
  // (not followed: without ?fixture= the page would read the dead e2e Blob host)
  await expect(page.getByRole("navigation", { name: "Site" }).getByRole("link", { name: "Verify in 60 s" })).toHaveAttribute("href", "/judge");
});

test("/call_api.py is served for step 4", async ({ request }) => {
  const res = await request.get("/call_api.py");
  expect(res.status()).toBe(200);
  expect(await res.text()).toContain('DEMO_URI = "//QuantsnareJudgeDemo"');
});
