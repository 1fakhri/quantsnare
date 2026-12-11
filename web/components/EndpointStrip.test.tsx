// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import indexFixture from "@/lib/fixtures/index.json";
import { roundClock, stripModel } from "@/lib/board";
import type { PublicIndex, RevealedRound, Scoreboard } from "@/lib/schema";
import { EndpointStrip } from "./EndpointStrip";

const labels = Array.from({ length: 20 }, (_, i) => `ep-${String(i + 1).padStart(2, "0")}`);

function revealedBoard(): Scoreboard {
  const index = indexFixture as unknown as PublicIndex;
  return {
    index,
    status: index.status,
    localChain: true,
    headline: index.headline,
    latestRevealed: roundFixture as unknown as RevealedRound,
    inProgress: null,
    noValidVerdicts: false,
    verdicts: null,
  };
}

describe("EndpointStrip", () => {
  it("shows a 'sealed' label on every unrevealed tile and no provider", () => {
    const { container } = render(
      <EndpointStrip strip={{ mode: "sealed", roundId: 2, tiles: labels.map((label) => ({ label, state: "sealed" })) }} />,
    );
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(20);
    for (const item of items) expect(within(item).getByText("sealed")).toBeTruthy();
    expect(container.textContent).not.toContain("nebius");
  });

  it("shows provider, role and the network verdict on revealed tiles", () => {
    const sb = revealedBoard();
    const strip = stripModel(sb, roundClock(sb, Date.parse("2026-12-11T08:00:00Z")));
    render(<EndpointStrip strip={strip} />);
    const ep4 = screen.getByRole("listitem", { name: /ep-04/ });
    expect(ep4.textContent).toContain("darkbloom/fp4");
    expect(ep4.textContent).toContain("plant");
    expect(ep4.getAttribute("aria-label")).toMatch(/darkbloom\/fp4, plant, (Flagged|Uncertain|Clean) 0\.\d{2,4}, (correct|wrong)/);
    const ep1 = screen.getByRole("listitem", { name: /ep-01/ });
    expect(ep1.textContent).toContain("unavailable");
  });

  it("the empty strip is 20 hatched tiles with a first-round note", () => {
    const { container } = render(
      <EndpointStrip strip={{ mode: "empty", roundId: null, tiles: labels.map((label) => ({ label, state: "sealed" })) }} />,
    );
    expect(screen.getAllByRole("listitem")).toHaveLength(20);
    expect(container.textContent).toContain("Waiting for the first round");
  });
});

describe("EndpointStrip numbers", () => {
  it("never shows a p that reads across a threshold from its label (0.5998 is not '0.60')", () => {
    render(
      <EndpointStrip
        strip={{
          mode: "revealed",
          roundId: 1,
          tiles: [{ label: "ep-04", state: "revealed", provider: "darkbloom/fp4", role: "plant", p: 0.59984, status: "uncertain", truth: "wrong" }],
        }}
      />,
    );
    const tile = screen.getByRole("listitem", { name: /ep-04/ });
    expect(tile.getAttribute("aria-label")).toContain("Uncertain 0.5998");
    expect(tile.textContent).toContain("0.5998");
    expect(tile.textContent).not.toContain("0.60");
  });
});
