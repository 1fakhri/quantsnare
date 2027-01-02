import { expect, test, type Page } from "@playwright/test";

const at = (fixture: string) => `/?fixture=${fixture}`;

/** Fixture mode renders dynamically: wait until the streamed page replaced the loading skeleton. */
async function open(page: Page, fixture: string) {
  await page.goto(at(fixture));
  await expect(page.locator("footer")).toBeVisible();
}

/** Samples ep-04's flip transform (cos of rotateX, from the computed matrix) every frame for 2.5 s from the first painted frame. */
async function recordFlip(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __cos: number[] };
    w.__cos = [];
    document.addEventListener("DOMContentLoaded", () => {
      const t0 = performance.now();
      const tick = () => {
        const el = document.querySelector('[data-tile="ep-04"] [data-flip]');
        // only frames where the tile is actually rendered (not a streamed hidden segment or pre-CSS)
        if (el && el.getClientRects().length > 0 && getComputedStyle(el).display !== "none") {
          const m = getComputedStyle(el).transform;
          w.__cos.push(m === "none" ? 1 : Number(m.replace(/^matrix3d\(|\)$/g, "").split(",")[5]));
        }
        if (performance.now() - t0 < 2500) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick); // from the first painted frame (CSS applied)
    });
  });
}
async function flipSamples(page: Page): Promise<number[]> {
  await page.waitForTimeout(2700);
  return page.evaluate(() => (window as unknown as { __cos: number[] }).__cos);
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
    const hero = await page.getByTestId("hero-fraction").boundingBox();
    const strip = await page.getByRole("list", { name: /Round 3 endpoints/ }).boundingBox();
    expect(hero && strip).toBeTruthy();
    expect(strip!.x).toBeGreaterThan(hero!.x + 400);
    expect(Math.abs(strip!.y - hero!.y)).toBeLessThan(400);
    await noHorizontalScroll(page);
  });

  test("390 px: the hero stacks (number, CTA, strip) without horizontal scroll", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    for (const fixture of ["revealed", "sealed", "stale", "paused", "no-valid", "no-plants", "failed-reasons", "no-fp4", "empty", "local"]) {
      await open(page, fixture);
      await noHorizontalScroll(page);
    }
    await open(page, "revealed");
    const number = await page.getByTestId("hero-fraction").boundingBox();
    const cta = await page.getByRole("button", { name: "Copy OpenRouter ignore list" }).boundingBox();
    const strip = await page.getByRole("list", { name: /Round 3 endpoints/ }).boundingBox();
    expect(number!.y).toBeLessThan(cta!.y);
    expect(cta!.y).toBeLessThan(strip!.y);
    expect(cta!.height).toBeGreaterThanOrEqual(44);
    // the verdict table becomes stacked rows
    const firstRow = page.getByRole("table", { name: /real provider/i }).locator("tbody tr").first();
    expect((await firstRow.boundingBox())!.width).toBeLessThanOrEqual(390);
  });

  test("an old reveal never flips: the server already rendered revealed faces", async ({ browser }) => {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    await recordFlip(page);
    await page.goto(at("revealed")); // round 3 revealed ~42 min before the fixture's now
    const cos = await flipSamples(page);
    expect(cos.length).toBeGreaterThan(10);
    expect(cos.every((c) => c < -0.99)).toBe(true); // rotateX(180deg) from the first frame
    await ctx.close();
  });

  test("a fresh reveal flips once (animated); a second visit and reduced motion never reset or move", async ({ browser }) => {
    const ctx = await browser.newContext({ reducedMotion: "no-preference" });
    const page = await ctx.newPage();
    await recordFlip(page);
    await page.goto(at("just-revealed")); // round 3 revealed 2 min before the fixture's now
    let cos = await flipSamples(page);
    // the server rendered revealed faces; the client reset them to sealed, then flipped
    const sealedAt = cos.findIndex((c) => c > 0.99);
    expect(sealedAt).toBeGreaterThanOrEqual(0);
    expect(cos.slice(sealedAt).some((c) => c > -0.95 && c < 0.95)).toBe(true); // mid-flip frames: animated
    expect(cos.at(-1)!).toBeLessThan(-0.99);

    // "seen" is written when the last tile settles: a reload before that replays the flip by design
    await page.waitForFunction((key) => localStorage.getItem(key) !== null, "qs:reveal-seen");
    await page.reload(); // same browser: the reveal was seen
    cos = await flipSamples(page);
    expect(cos.every((c) => c < -0.99)).toBe(true); // no reset, no flip
    await ctx.close();

    const reduced = await browser.newContext({ reducedMotion: "reduce" });
    const rp = await reduced.newPage();
    await recordFlip(rp);
    await rp.goto(at("just-revealed"));
    cos = await flipSamples(rp);
    expect(cos.every((c) => c < -0.99)).toBe(true); // reduced motion: revealed faces, no reset
    await reduced.close();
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

    const toggle = page.getByRole("button", { name: "Miner verdicts for darkbloom/fp4" });
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByRole("table", { name: /Each miner's P\(degraded\) for darkbloom\/fp4/ })).toBeVisible();
  });
});

test.describe("every state renders", () => {
  const cases: [string, RegExp][] = [
    ["revealed", /Real-provider verdicts/],
    ["sealed", /Round 4 · verdicts sealed ·.*reveals in \d\d:\d\d/],
    ["local", /LOCAL CHAIN/],
    ["paused", /Rounds are paused: the audit credit ran out\./],
    ["failed", /Round 4 did not complete/],
    ["stale", /Round 4 didn't reveal: the validator may be offline/],
    ["no-valid", /Round 4 opened no valid verdicts/],
    ["failed-reasons", /Round 8 did not complete: it ran out of time to seal verdicts\. Showing round 3\./],
    ["no-plants", /No planted endpoint was available in round 4; these figures are from round 3\./],
    ["no-fp4", /No declared-fp4 endpoint was sampled in the last 5 testnet rounds/],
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
