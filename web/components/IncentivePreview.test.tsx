// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { IncentivePreview } from "./IncentivePreview";

describe("IncentivePreview (M10): one unit, one precision in the panel", () => {
  it("every share is a percentage with 1 decimal, whatever its size", () => {
    render(
      <IncentivePreview
        shares={{
          roundId: 3,
          rows: [
            { kind: "reference", label: "Reference detector", share: 0.61 },
            { kind: "copier", label: "Copier", share: 0.06 },
            { kind: "sybil", label: "Sybil ×5", share: 0.33 },
          ],
        }}
      />,
    );
    expect(screen.getAllByTestId("share").map((s) => s.textContent)).toEqual(["61.0%", "6.0%", "33.0%"]);
  });
});

describe("IncentivePreview lag copy (review M3): the /miners phrasing, no on-chain timing promise", () => {
  it("with shares", () => {
    const { container } = render(
      <IncentivePreview shares={{ roundId: 3, rows: [{ kind: "reference", label: "Reference detector", share: 1 }] }} />,
    );
    expect(container.textContent).toContain("round N's weights show up in incentive one round later");
    expect(container.textContent).not.toMatch(/on-chain at the start|tempo/);
  });

  it("without shares", () => {
    const { container } = render(<IncentivePreview shares={null} />);
    expect(container.textContent).toContain("round N's weights show up in incentive one round later");
    expect(container.textContent).not.toMatch(/on-chain at the start|tempo/);
  });
});

describe("IncentivePreview: recorded zero is not 'nothing recorded'", () => {
  it("states the recorded zero and its round, with no share bars and no claimed cause", () => {
    const { container } = render(<IncentivePreview shares={{ roundId: 12, rows: [] }} />);
    expect(screen.getByTestId("incentive-zero").textContent).toBe("Recorded as of round 12: 0.0% incentive for every miner kind.");
    expect(container.textContent).toContain("Incentive share · round 12");
    expect(container.textContent).not.toMatch(/No incentive recorded|because|emissions/);
    expect(screen.queryAllByTestId("share")).toHaveLength(0);
  });
});
