// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SiteFooter } from "./SiteFooter";

describe("SiteFooter freshness", () => {
  it("re-derives the 4 h staleness warning on the client from updated_at (the cached render said fresh)", () => {
    const updatedAt = new Date(Date.now() - 5 * 3600_000).toISOString();
    const renderedAt = Date.now() - 2 * 3600_000; // an ISR render from when the data was 3 h old
    const { container } = render(<SiteFooter netuid={2} updatedAt={updatedAt} nowMs={renderedAt} />);
    expect(container.textContent).toContain("index updated 5 h ago");
    expect(container.textContent).toMatch(/data may be stale/);
  });

  it("no warning for fresh data", () => {
    const updatedAt = new Date(Date.now() - 20 * 60_000).toISOString();
    const { container } = render(<SiteFooter netuid={2} updatedAt={updatedAt} nowMs={Date.now()} />);
    expect(container.textContent).toContain("index updated 20 min ago");
    expect(container.textContent).not.toMatch(/stale/);
  });
});
