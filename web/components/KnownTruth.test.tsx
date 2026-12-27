// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { REFERENCE_SLUG } from "@/lib/board";
import { KnownTruth } from "./KnownTruth";

describe("KnownTruth empty state", () => {
  it("says how many rounds were actually scanned", () => {
    const { container } = render(<KnownTruth chain="testnet" kt={{ roundId: null, rows: [], scanned: 2 }} latestRoundId={2} />);
    expect(container.textContent).toContain("No declared-fp4 endpoint was sampled in the last 2 testnet rounds");
  });
  it("one round, singular", () => {
    const { container } = render(<KnownTruth chain="testnet" kt={{ roundId: null, rows: [], scanned: 1 }} latestRoundId={1} />);
    expect(container.textContent).toContain("in the last testnet round");
  });
  it("nothing readable at all", () => {
    const { container } = render(<KnownTruth chain="testnet" kt={{ roundId: null, rows: [], scanned: 0 }} latestRoundId={null} />);
    expect(container.textContent).toContain("No revealed testnet round could be checked yet");
  });
});

describe("KnownTruth names the round's reference (health-check review I1)", () => {
  const row = { slug: "darkbloom/fp4", declared: "fp4", p: 0.66, status: "flagged" as const, flagged: true };

  it("a stand-in round names the reference it actually used", () => {
    const { container } = render(
      <KnownTruth chain="testnet" kt={{ roundId: 5, rows: [row], scanned: 1, reference: "parasail/bf16" }} latestRoundId={5} />,
    );
    expect(container.textContent).toContain("(reference parasail/bf16)");
    expect(container.textContent).not.toContain("cerebras/fp16");
  });

  it("a round written before health.reference falls back to the standing reference", () => {
    const { container } = render(<KnownTruth chain="testnet" kt={{ roundId: 4, rows: [row], scanned: 1 }} latestRoundId={4} />);
    expect(container.textContent).toContain(`(reference ${REFERENCE_SLUG})`);
  });
});
