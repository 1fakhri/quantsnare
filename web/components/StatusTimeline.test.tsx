// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import { revealedTimeline } from "@/lib/round";
import type { RevealedRound } from "@/lib/schema";
import { StatusTimeline } from "./StatusTimeline";

const round = roundFixture as unknown as RevealedRound;
const node = (title: RegExp) => screen.getByText(title).closest("li")!.querySelector("[data-node]") as HTMLElement;

describe("StatusTimeline: an inference is never drawn like a fact (UI gate 1, M1 + C2)", () => {
  it("computed weights: a hollow dashed node with no check, labelled 'Weights computed'", () => {
    render(<StatusTimeline steps={revealedTimeline(round)} network="local" />);
    const n = node(/^Weights computed/);
    expect(n.dataset.node).toBe("inferred");
    expect(n.className).toContain("border-dashed");
    expect(n.querySelector("svg")).toBeNull();
    expect(screen.getByRole("list", { name: /round timeline/i }).textContent).toContain("computed, not read from the chain");
    // the steps that happened keep the solid check
    expect(node(/^Revealed/).querySelector("svg")).not.toBeNull();
  });

  it("validator-reported weights: a solid ✓ 'Weights set (validator-reported)'", () => {
    const r = JSON.parse(JSON.stringify(round)) as RevealedRound;
    r.miners.forEach((m, i) => (m.weight = i === 0 ? 1 : 0));
    render(<StatusTimeline steps={revealedTimeline(r)} network="local" />);
    const n = node(/^Weights set \(validator-reported\)/);
    expect(n.dataset.node).toBe("done");
    expect(n.querySelector("svg")).not.toBeNull();
  });
});
