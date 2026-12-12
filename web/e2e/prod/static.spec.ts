import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { relTime } from "../../lib/format";
import { latestRevealedAtMs } from "../../lib/reveal";

/*
 * The static production page with real data. Fixtures are off. These checks assume the live
 * latest round revealed more than 15 min ago and has an ep-04 tile; otherwise they skip.
 */

/** Skips (with the reason) when the live data can't exercise an old reveal. */
async function requireOldReveal(request: APIRequestContext): Promise<string> {
  const html = await (await request.get("/?fixture=empty")).text();
  test.skip(!html.includes('data-tile="ep-04"'), "the live latest round has no ep-04 tile (no revealed round?)");
  const at = latestRevealedAtMs(html); // the newest reveal in the payload, not the first listed
  test.skip(!Number.isFinite(at), "no reveal time in the page payload");
  test.skip(Date.now() - at < 15 * 60_000, "the live latest reveal is under 15 min old, so a flip is expected");
  return html;
}

test("/ is prerendered as static, re-rendered at most every 5 min", () => {
  const manifest = JSON.parse(readFileSync(join(process.cwd(), ".next", "prerender-manifest.json"), "utf8"));
  expect(manifest.routes["/"]).toBeTruthy();
  expect(manifest.routes["/"].initialRevalidateSeconds).toBe(300);
});

test("server HTML: revealed faces for an old reveal, absolute times only, fixtures ignored", async ({ request }) => {
  const html = await requireOldReveal(request);
  expect(html).not.toContain("No verdicts yet");
  // the ep-04 tile's flip container is already at 180deg in the HTML (not sealed until hydration)
  expect(html).toMatch(/data-tile="ep-04"[\s\S]{0,400}?data-flip="true"[^>]*style="transform:rotateX\(180deg\)/);
  // relative times are never frozen into the cached HTML
  expect(html).not.toMatch(/\b(just now|\d+ (min|h|d) ago)\b/);
  expect(html).toMatch(/\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/);
});

test("browser: no flip on the old reveal, and relative times from the visitor's clock", async ({ page, request }) => {
  await requireOldReveal(request);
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
        if (performance.now() - t0 < 2000) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick); // from the first painted frame (CSS applied)
    });
  });
  await page.goto("/");
  await page.waitForTimeout(2200);
  const cos = await page.evaluate(() => (window as unknown as { __cos: number[] }).__cos);
  expect(cos.length).toBeGreaterThan(10);
  expect(cos.filter((c) => !(c < -0.99)), `samples ${JSON.stringify(cos.slice(0, 8))}`).toEqual([]);

  const updated = page.locator("footer time");
  const iso = (await updated.getAttribute("datetime"))!;
  await expect(updated).toHaveText(relTime(iso, Date.now()));
  await expect(updated).toHaveAttribute("title", /UTC$/);
});

test("/rounds/[id] is ISR (newest revealed ids prerendered, 5 min revalidate)", () => {
  const manifest = JSON.parse(readFileSync(join(process.cwd(), ".next", "prerender-manifest.json"), "utf8"));
  const rounds = Object.keys(manifest.routes).filter((r) => r.startsWith("/rounds/"));
  test.skip(rounds.length === 0, "the live index lists no revealed round");
  expect(rounds.length).toBeLessThanOrEqual(5);
  for (const r of rounds) expect(manifest.routes[r].initialRevalidateSeconds).toBe(300);
});

test("live /rounds/1: Verify plan hash → ✓ MATCH; ?fixture= is ignored", async ({ page, request }) => {
  const res = await request.get("/rounds/1");
  test.skip(res.status() !== 200 || !(await res.text()).includes("Verify plan hash"), "round 1 isn't revealed in the live store");
  const tampered = await (await request.get("/rounds/1?fixture=tampered")).text();
  expect(tampered).not.toContain("Round 3"); // the tampered fixture is round 3: never served here
  await page.goto("/rounds/1");
  await page.getByRole("button", { name: "Verify plan hash" }).click();
  await expect(page.getByTestId("verify-result")).toHaveAttribute("data-outcome", "match");
  await expect(page.getByRole("status")).toContainText("recorded in this document");
  await expect(page.getByText("Step 2 · the chain")).toBeVisible();
});

test("/miners is ISR (5 min) and renders the live incentive and miner table; ?fixture= is ignored", async ({ page, request }) => {
  const manifest = JSON.parse(readFileSync(join(process.cwd(), ".next", "prerender-manifest.json"), "utf8"));
  expect(manifest.routes["/miners"]?.initialRevalidateSeconds).toBe(300);
  const html = await (await request.get("/miners?fixture=incentive")).text();
  expect(html).not.toContain("synthetic data");
  await page.goto("/miners");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Incentive by miner kind");
  await expect(page.getByTestId("incentive-headline")).toContainText(/^(After round \d+, |Incentive shown is from the chain as of round \d+: )/);
  await expect(page.getByRole("table", { name: /per-miner/i })).toContainText(/over \d+ rounds?/);
});
