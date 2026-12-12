// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SiteHeader } from "./SiteHeader";
import { SiteFooter } from "./SiteFooter";

describe("One stale treatment (UI gate 1 minor): a slim banner under the header, nowhere else", () => {
  it("re-derives the 4 h staleness on the client from updated_at (the cached render said fresh)", () => {
    const updatedAt = new Date(Date.now() - 5 * 3600_000).toISOString();
    const renderedAt = Date.now() - 2 * 3600_000; // an ISR render from when the data was 3 h old
    const { container } = render(<SiteHeader stale={{ updatedAt, renderedAtMs: renderedAt }} />);
    const banner = screen.getByTestId("stale-banner");
    expect(banner.textContent).toMatch(/Data may be stale: the validator hasn't published in over 4 h \(index updated 5 h ago\)/);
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

describe("SiteFooter: the repo link before go-public (UI gate 1 minor)", () => {
  it("a private repo is shown as STAGED text, never a link that 404s", () => {
    const { container } = render(<SiteFooter netuid={2} nowMs={Date.now()} />);
    expect(container.querySelector('a[href*="github.com"]')).toBeNull();
    expect(container.textContent).toMatch(/github\.com\/1fakhri\/quantsnare/);
    expect(container.textContent).toMatch(/STAGED/);
  });
});
