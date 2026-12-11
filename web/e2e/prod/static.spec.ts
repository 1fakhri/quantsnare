import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { relTime } from "../../lib/format";

/*
 * The static production page with real data (the live round revealed hours ago). Fixtures are off.
 */

test("/ is prerendered as static, re-rendered at most every 5 min", () => {
  const manifest = JSON.parse(readFileSync(join(process.cwd(), ".next", "prerender-manifest.json"), "utf8"));
  expect(manifest.routes["/"]).toBeTruthy();
  expect(manifest.routes["/"].initialRevalidateSeconds).toBe(300);
});

test("server HTML: revealed faces for an old reveal, absolute times only, fixtures ignored", async ({ request }) => {
  const html = await (await request.get("/?fixture=empty")).text();
  expect(html).not.toContain("No verdicts yet");
  // the ep-04 tile's flip container is already at 180deg in the HTML (not sealed until hydration)
  expect(html).toMatch(/data-tile="ep-04"[\s\S]{0,400}?data-flip="true"[^>]*style="transform:rotateX\(180deg\)/);
  // relative times are never frozen into the cached HTML
  expect(html).not.toMatch(/\b(just now|\d+ (min|h|d) ago)\b/);
  expect(html).toMatch(/\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/);
});

test("browser: no flip on the old reveal, and relative times from the visitor's clock", async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as { __cos: number[] };
    w.__cos = [];
    document.addEventListener("DOMContentLoaded", () => {
      const t0 = performance.now();
      const tick = () => {
        const el = document.querySelector('[data-tile="ep-04"] [data-flip]');
        if (el) {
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
