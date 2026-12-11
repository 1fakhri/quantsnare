// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { KnownTruth } from "./KnownTruth";

describe("KnownTruth empty state", () => {
  it("says how many rounds were actually scanned", () => {
    const { container } = render(<KnownTruth kt={{ roundId: null, rows: [], scanned: 2 }} latestRoundId={2} />);
    expect(container.textContent).toContain("No declared-fp4 endpoint was sampled in the last 2 rounds");
  });
  it("one round, singular", () => {
    const { container } = render(<KnownTruth kt={{ roundId: null, rows: [], scanned: 1 }} latestRoundId={1} />);
    expect(container.textContent).toContain("in the last round");
  });
  it("nothing readable at all", () => {
    const { container } = render(<KnownTruth kt={{ roundId: null, rows: [], scanned: 0 }} latestRoundId={null} />);
    expect(container.textContent).toContain("No revealed round could be checked yet");
  });
});
