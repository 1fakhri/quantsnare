// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SiteHeader } from "./SiteHeader";
import { SiteFooter } from "./SiteFooter";

describe("One stale treatment (UI gate 1 minor): a slim banner under the header, nowhere else", () => {
  it("re-derives the 12 h staleness on the client from updated_at (the cached render said fresh)", () => {
    const updatedAt = new Date(Date.now() - 13 * 3600_000).toISOString();
    const renderedAt = Date.now() - 2 * 3600_000; // an ISR render from when the data was 11 h old
    const { container } = render(<SiteHeader stale={{ updatedAt, renderedAtMs: renderedAt }} />);
    const banner = screen.getByTestId("stale-banner");
    expect(banner.textContent).toMatch(/Data may be stale: the validator hasn't published in over 12 h \(index updated 13 h ago\)/);
    // directly under the header
    expect(container.querySelector("header")!.nextElementSibling).toBe(banner);
  });

  it("no banner for fresh data", () => {
    const updatedAt = new Date(Date.now() - 20 * 60_000).toISOString();
    render(<SiteHeader stale={{ updatedAt, renderedAtMs: Date.now() }} />);
    expect(screen.queryByTestId("stale-banner")).toBeNull();
  });

  it("the footer keeps the plain freshness line and never warns on its own", () => {
    const updatedAt = new Date(Date.now() - 5 * 3600_000).toISOString();
    const { container } = render(<SiteFooter netuid={2} updatedAt={updatedAt} nowMs={Date.now()} />);
    expect(container.textContent).toContain("index updated 5 h ago");
    expect(container.textContent).not.toMatch(/stale/);
  });
});

describe("SiteFooter: the repo link (public since 2026-12-25)", () => {
  it("links the public repo and no longer marks it STAGED", () => {
    const { container } = render(<SiteFooter netuid={2} nowMs={Date.now()} />);
    expect(container.querySelector('a[href="https://github.com/1fakhri/quantsnare"]')).not.toBeNull();
    expect(container.textContent).not.toMatch(/STAGED/);
  });
});
