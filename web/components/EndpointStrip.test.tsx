// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import indexFixture from "@/lib/fixtures/index.json";
import { roundClock, stripModel, type StripModel } from "@/lib/board";
import { drandRoundTimeMs } from "@/lib/drand";
import type { PublicIndex, RevealedRound, Scoreboard } from "@/lib/schema";
import { EndpointStrip } from "./EndpointStrip";

const labels = Array.from({ length: 20 }, (_, i) => `ep-${String(i + 1).padStart(2, "0")}`);
const REVEALED_AT = drandRoundTimeMs((roundFixture as { reveal_drand_round: number }).reveal_drand_round);
const HOURS_LATER = REVEALED_AT + 4 * 3600_000;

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
const revealedStrip = (): StripModel => {
  const sb = revealedBoard();
  return stripModel(sb, roundClock(sb, HOURS_LATER));
};
/** The tile's accessible sentence lives in an sr-only span, not an aria-label on the <li>. */
const tile = (label: string) => screen.getByText(new RegExp(`^${label}:`)).closest("li")!;
const flipTransform = (html: string, label: string) =>
  new RegExp(`data-tile="${label}"[^>]*>(?:<span[^>]*>[^<]*</span>)?<div[^>]*style="transform:([^"]*)"`).exec(html)?.[1] ?? "none";

describe("EndpointStrip", () => {
  it("shows a 'sealed' label on every unrevealed tile and no provider", () => {
    const { container } = render(
      <EndpointStrip
        nowMs={HOURS_LATER}
        strip={{ mode: "sealed", roundId: 2, tiles: labels.map((label) => ({ label, state: "sealed" })) }}
      />,
    );
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(20);
    for (const item of items) expect(within(item).getByText("sealed")).toBeTruthy();
    expect(container.textContent).not.toContain("nebius");
  });

  it("shows provider, role and the network verdict on revealed tiles, named by an sr-only sentence", () => {
    render(<EndpointStrip nowMs={HOURS_LATER} strip={revealedStrip()} />);
    const ep4 = tile("ep-04");
    expect(ep4.hasAttribute("aria-label")).toBe(false);
    expect(ep4.textContent).toContain("darkbloom/fp4");
    expect(within(ep4).getByText(/^ep-04:/).className).toContain("sr-only");
    expect(within(ep4).getByText(/^ep-04:/).textContent).toMatch(
      /darkbloom\/fp4, plant, (Flagged|Uncertain|Clean) 0\.\d{2,4}, (correct|wrong)/,
    );
    expect(tile("ep-01").textContent).toContain("unavailable");
  });

  it("an old reveal is server-rendered revealed (rotateX 180), never sealed", () => {
    const html = renderToString(<EndpointStrip nowMs={HOURS_LATER} strip={revealedStrip()} />);
    expect(flipTransform(html, "ep-04")).toContain("rotateX(180deg)");
  });

  it("a reveal under 15 min old is server-rendered sealed, to flip on hydration", () => {
    const html = renderToString(<EndpointStrip nowMs={REVEALED_AT + 2 * 60_000} strip={revealedStrip()} />);
    expect(flipTransform(html, "ep-04")).not.toContain("rotateX(180deg)");
  });

  it("a label the plan doesn't list reads 'no data', not sealed", () => {
    render(
      <EndpointStrip
        nowMs={HOURS_LATER}
        strip={{ mode: "revealed", roundId: 1, revealedAtMs: REVEALED_AT, tiles: [{ label: "ep-07", state: "nodata" }] }}
      />,
    );
    expect(tile("ep-07").textContent).toContain("no data");
    expect(within(tile("ep-07")).queryByText("sealed")).toBeNull();
  });

  it("the empty strip is 20 hatched tiles with a first-round note", () => {
    const { container } = render(
      <EndpointStrip nowMs={HOURS_LATER} strip={{ mode: "empty", roundId: null, tiles: labels.map((label) => ({ label, state: "sealed" })) }} />,
    );
    expect(screen.getAllByRole("listitem")).toHaveLength(20);
    expect(container.textContent).toContain("Waiting for the first round");
  });

  it("a listed revealed round whose document can't be read says so (not 'first round')", () => {
    const { container } = render(
      <EndpointStrip nowMs={HOURS_LATER} strip={{ mode: "missing", roundId: 3, tiles: labels.map((label) => ({ label, state: "sealed" })) }} />,
    );
    expect(container.textContent).toContain("Round 3's document is unavailable right now");
    expect(container.textContent).not.toContain("first round");
  });
});

describe("EndpointStrip numbers", () => {
  it("never shows a p that reads across a threshold from its label (0.5998 is not '0.60')", () => {
    render(
      <EndpointStrip
        nowMs={HOURS_LATER}
        strip={{
          mode: "revealed",
          roundId: 1,
          revealedAtMs: REVEALED_AT,
          tiles: [{ label: "ep-04", state: "revealed", provider: "darkbloom/fp4", role: "plant", p: 0.59984, status: "uncertain", truth: "wrong" }],
        }}
      />,
    );
    const ep4 = tile("ep-04");
    expect(within(ep4).getByText(/^ep-04:/).textContent).toContain("Uncertain 0.5998");
    expect(ep4.textContent).not.toContain("0.60");
  });
});
