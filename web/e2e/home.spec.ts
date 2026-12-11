import { expect, test, type Page } from "@playwright/test";

const at = (fixture: string) => `/?fixture=${fixture}`;

/** Fixture mode renders dynamically: wait until the streamed page replaced the loading skeleton. */
async function open(page: Page, fixture: string) {
  await page.goto(at(fixture));
  await expect(page.locator("footer")).toBeVisible();
}

async function noHorizontalScroll(page: Page) {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

test.describe("scoreboard", () => {
  test("the copy button copies the ignore-list snippet", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await open(page, "revealed");
    const snippet = (await page.getByLabel("OpenRouter request · provider").textContent())!;
    expect(JSON.parse(snippet)).toEqual({ provider: { ignore: ["darkbloom/fp4"] } });
    const button = page.getByRole("button", { name: "Copy OpenRouter ignore list" });
    await button.click();
    await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
    // the Windows clipboard stores CRLF line endings; the copied text is otherwise exact
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    expect(copied.replace(/\r\n/g, "\n")).toBe(snippet);
    // morphs back after 1.6 s
    await expect(button).toBeVisible({ timeout: 4000 });
  });

  test("1440 px: asymmetric split, strip right of the hero", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, "revealed");
    const hero = await page.getByText("caught", { exact: true }).boundingBox();
    const strip = await page.getByRole("list", { name: /Round 3 endpoints/ }).boundingBox();
    expect(hero && strip).toBeTruthy();
    expect(strip!.x).toBeGreaterThan(hero!.x + 400);
    expect(Math.abs(strip!.y - hero!.y)).toBeLessThan(400);
    await noHorizontalScroll(page);
  });

  test("390 px: the hero stacks (number, CTA, strip) without horizontal scroll", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    for (const fixture of ["revealed", "sealed", "stale", "paused", "no-valid", "no-fp4", "empty", "local"]) {
      await open(page, fixture);
      await noHorizontalScroll(page);
    }
    await open(page, "revealed");
    const number = await page.getByText("caught", { exact: true }).boundingBox();
    const cta = await page.getByRole("button", { name: "Copy OpenRouter ignore list" }).boundingBox();
    const strip = await page.getByRole("list", { name: /Round 3 endpoints/ }).boundingBox();
    expect(number!.y).toBeLessThan(cta!.y);
    expect(cta!.y).toBeLessThan(strip!.y);
    expect(cta!.height).toBeGreaterThanOrEqual(44);
    // the verdict table becomes stacked rows
    const firstRow = page.getByRole("table", { name: /real provider/i }).locator("tbody tr").first();
    expect((await firstRow.boundingBox())!.width).toBeLessThanOrEqual(390);
  });

  test("the reveal flips once, staggered; reduced motion swaps instantly", async ({ browser }) => {
    const tileTransform = (p: Page) =>
      p.evaluate(() => {
        const inner = document.querySelector('[aria-label^="ep-04"] > div') as HTMLElement | null;
        return inner?.style.transform ?? "";
      });

    const reduced = await browser.newContext({ reducedMotion: "reduce" });
    const rp = await reduced.newPage();
    await rp.goto(at("revealed"));
    await expect.poll(() => tileTransform(rp), { timeout: 3000 }).toContain("rotateX(180deg)");
    await reduced.close();

    const ctx = await browser.newContext({ reducedMotion: "no-preference" });
    const p = await ctx.newPage();
    await p.goto(at("revealed"));
    // mid-flip at some point, then settled at 180
    await expect.poll(() => tileTransform(p), { timeout: 5000 }).toContain("rotateX(180deg)");
    // second visit in the same browser: the round was seen, so it swaps instantly
    await p.reload();
    await expect.poll(() => tileTransform(p), { timeout: 1000 }).toContain("rotateX(180deg)");
    await ctx.close();
  });

  test("keyboard: copy, verify link and row expansion are reachable with visible focus", async ({ page }) => {
    await open(page, "revealed");
    const copy = page.getByRole("button", { name: "Copy OpenRouter ignore list" });
    await copy.focus();
    await page.keyboard.press("Tab");
    const verify = page.getByRole("link", { name: "Verify it yourself →" });
    await expect(verify).toBeFocused();
    const outline = await verify.evaluate((el) => getComputedStyle(el).outlineStyle);
    expect(outline).toBe("solid");

    const toggle = page.getByRole("button", { name: /Show miner verdicts for darkbloom\/fp4/ });
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: /Hide miner verdicts for darkbloom\/fp4/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    await expect(page.getByRole("table", { name: /Each miner's P\(degraded\) for darkbloom\/fp4/ })).toBeVisible();
  });
});

test.describe("every state renders", () => {
  const cases: [string, RegExp][] = [
    ["revealed", /Real-provider verdicts/],
    ["sealed", /Round 4 · verdicts sealed ·.*reveals in \d\d:\d\d/],
    ["local", /LOCAL CHAIN · testnet pending/],
    ["paused", /Rounds are paused: the audit credit ran out\./],
    ["failed", /Round 4 did not complete/],
    ["stale", /Round 4 didn't reveal: the validator may be offline/],
    ["no-valid", /Round 4 opened no valid verdicts/],
    ["no-fp4", /No declared-fp4 endpoint was sampled in the last 5 rounds/],
    ["empty", /No verdicts yet/],
    ["error", /Couldn't reach the round feed\./],
  ];
  for (const [fixture, text] of cases) {
    test(fixture, async ({ page }) => {
      await page.goto(at(fixture));
      await expect(page.locator("body")).toContainText(text);
    });
  }

  test("loading: skeletons shaped like the page", async ({ page }) => {
    await page.goto(at("loading"), { waitUntil: "commit" });
    await expect(page.getByRole("status").filter({ hasText: "Loading the latest round" })).toBeAttached();
    await expect(page.locator("[data-skeleton='tile']")).toHaveCount(20);
  });

  test("an unknown fixture name falls back to the (here unreachable) feed, never a file read", async ({ page }) => {
    await page.goto("/?fixture=../package");
    await expect(page.locator("body")).toContainText(/Couldn't reach the round feed\./);
  });
});
