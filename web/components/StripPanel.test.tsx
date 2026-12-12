// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { StripModel } from "@/lib/board";
import { StripPanel } from "./StripPanel";

const labels = Array.from({ length: 20 }, (_, i) => `ep-${String(i + 1).padStart(2, "0")}`);
const sealed: StripModel = { mode: "sealed", roundId: 4, tiles: labels.map((label) => ({ label, state: "sealed" })) };
const fallback: StripModel = {
  mode: "revealed",
  roundId: 3,
  revealedAtMs: Date.now() - 3 * 3600_000,
  tiles: labels.map((label) => ({ label, state: "revealed", provider: "wafer/fp8", role: "plant", p: 0.9, status: "flagged", truth: "correct" })),
};

describe("StripPanel (client re-derivation, no fetch)", () => {
  it("a cached 'sealed' render whose reveal is 15+ min past becomes 'didn't reveal' and shows the latest revealed round", () => {
    const revealAtMs = Date.now() - 40 * 60_000;
    const { container } = render(
      <StripPanel
        clock={{ kind: "sealed", roundId: 4, revealAtMs }}
        strip={sealed}
        fallbackStrip={fallback}
        renderedAtMs={revealAtMs - 60_000}
        startedAt={new Date(revealAtMs - 5 * 60_000).toISOString()}
        updatedAt={new Date(Date.now() - 45 * 60_000).toISOString()}
        paused={false}
      />,
    );
    expect(container.textContent).toContain("Round 4 didn't reveal: the validator may be offline. Showing round 3.");
    expect(container.textContent).not.toMatch(/reveals in/);
    expect(container.querySelectorAll("[data-tile]")).toHaveLength(20);
    expect(container.textContent).toContain("wafer");
  });

  it("carries no stale chip of its own: staleness is the one banner under the header", () => {
    const { container } = render(
      <StripPanel
        clock={{ kind: "revealed", roundId: 3, startedAt: new Date(Date.now() - 5 * 3600_000).toISOString() }}
        strip={fallback}
        fallbackStrip={null}
        renderedAtMs={Date.now() - 3 * 3600_000}
        startedAt={new Date(Date.now() - 5 * 3600_000).toISOString()}
        updatedAt={new Date(Date.now() - 5 * 3600_000).toISOString()}
        paused={false}
      />,
    );
    expect(container.textContent).not.toContain("data stale");
    expect(container.textContent).toContain("started 5 h ago");
  });

  it("a paused newest round: the pill names the round shown, a separate chip and notice name the paused one (M14)", () => {
    const { container } = render(
      <StripPanel
        clock={{ kind: "paused", roundId: 4 }}
        strip={fallback}
        fallbackStrip={null}
        renderedAtMs={Date.now()}
        startedAt={new Date().toISOString()}
        updatedAt={new Date().toISOString()}
        paused
      />,
    );
    expect(container.querySelector("[aria-live]")!.textContent).toMatch(/^Round 3 · revealed/);
    expect(container.textContent).toContain("Round 4 paused");
    expect(container.textContent).toContain("Round 4 paused before reveal. Showing round 3.");
    expect(container.textContent).not.toContain("Round 4 · paused (audit credit)");
    expect(container.textContent).not.toContain("did not complete");
  });

  it("while every tile is sealed the verdict legend is hidden; revealed shows it with the control definition and a Full round link", () => {
    const now = Date.now();
    const sealedView = render(
      <StripPanel
        clock={{ kind: "sealed", roundId: 4, revealAtMs: now + 30 * 60_000 }}
        strip={sealed}
        fallbackStrip={fallback}
        renderedAtMs={now}
        updatedAt={new Date(now).toISOString()}
        paused={false}
      />,
    );
    const legend = sealedView.getByRole("list", { name: "Legend" });
    expect(legend.textContent).not.toContain("Flagged");
    expect(legend.textContent).toContain("sealed");
    expect(sealedView.queryByRole("link", { name: /Full round/ })).toBeNull();
    sealedView.unmount();

    const { getByRole, container } = render(
      <StripPanel
        clock={{ kind: "revealed", roundId: 3, startedAt: new Date(now).toISOString() }}
        strip={fallback}
        fallbackStrip={null}
        renderedAtMs={now}
        updatedAt={new Date(now).toISOString()}
        paused={false}
      />,
    );
    expect(getByRole("list", { name: "Legend" }).textContent).toContain("Flagged");
    expect(container.textContent).toContain("control = an fp16/fp8 endpoint, known to serve the reference-grade model");
    expect(getByRole("link", { name: "Full round 3 →" }).getAttribute("href")).toBe("/rounds/3");
    expect(container.textContent).not.toContain("just under");
  });

  it("explains a 3-decimal P when one is shown", () => {
    const now = Date.now();
    const odd: StripModel = {
      ...fallback,
      tiles: [{ label: "ep-04", state: "revealed", provider: "darkbloom/fp4", role: "plant", p: 0.599, status: "uncertain", truth: "wrong" }],
    };
    const { container } = render(
      <StripPanel
        clock={{ kind: "revealed", roundId: 3, startedAt: new Date(now).toISOString() }}
        strip={odd}
        fallbackStrip={null}
        renderedAtMs={now}
        updatedAt={new Date(now).toISOString()}
        paused={false}
      />,
    );
    expect(container.textContent).toContain("0.599 < 0.6");
  });
});
