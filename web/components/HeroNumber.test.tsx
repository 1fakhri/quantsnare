// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { HeroNumber } from "./HeroNumber";

const hero = { roundId: 3, caughtPct: 90, falseAccusationPct: 25, nPlants: 10, nControls: 4 };

describe("HeroNumber", () => {
  it("renders caught %, false-accusation % and $ per verdict from props", () => {
    const { container } = render(
      <HeroNumber
        hero={hero}
        cost={{ perVerdict: 0.00612875, usd: 0.024515, verdicts: 4 }}
        pooled={null}
        fallbackFrom={null}
      />,
    );
    expect(screen.getByText("90%")).toBeTruthy();
    expect(screen.getByText("25%")).toBeTruthy();
    expect(screen.getByText("$0.006129")).toBeTruthy();
    expect(container.textContent).toContain("caught");
    expect(container.textContent).toContain("false accusations");
    expect(container.textContent).toContain("per verdict");
    // the formula is spelled out, not only hinted
    expect(container.textContent).toContain("$0.0245 audit cost ÷ 4 real-provider verdicts");
  });

  it("adds the pooled line over N rounds", () => {
    const { container } = render(
      <HeroNumber hero={hero} cost={null} pooled={{ caughtPct: 86.6667, falseAccusationPct: 16.6667, rounds: 2 }} fallbackFrom={null} />,
    );
    expect(container.textContent).toMatch(/86\.7%.*caught.*16\.7%.*over 2 rounds/);
  });

  it("says when it falls back from a round with no valid verdicts", () => {
    const { container } = render(<HeroNumber hero={hero} cost={null} pooled={null} fallbackFrom={4} />);
    expect(container.textContent).toContain("Round 4 opened no valid verdicts");
    expect(container.textContent).toContain("round 3");
    expect(container.textContent).not.toContain("0% caught");
  });

  it("without any valid round shows a dash, never 0%", () => {
    const { container } = render(<HeroNumber hero={null} cost={null} pooled={null} fallbackFrom={null} />);
    expect(container.textContent).not.toMatch(/\b0%/);
    expect(container.textContent).toContain("No round has produced valid verdicts yet");
  });
});
