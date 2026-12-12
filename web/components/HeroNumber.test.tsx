// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { HeroNumber } from "./HeroNumber";

const hero = { roundId: 3, caught: 9, nPlants: 10, falseAccusationPct: 25, nControls: 4, controlsUnavailable: 0 };

describe("HeroNumber", () => {
  it("a fraction of planted faults with its round, the false-accusation % and a compact $ per verdict", () => {
    const { container } = render(
      <HeroNumber
        hero={hero}
        cost={{ perVerdict: 0.00612875, usd: 0.024515, verdicts: 4, targetsUnavailable: 1 }}
        pooled={null}
        fallbackFrom={null}
        buyerList={null}
      />,
    );
    expect(screen.getByTestId("hero-fraction").textContent).toBe("9/10");
    expect(container.textContent).toContain("planted faults caught");
    expect(screen.getByRole("link", { name: "in round 3" }).getAttribute("href")).toBe("/rounds/3");
    expect(screen.getByText("25%")).toBeTruthy();
    // six decimals is precision theatre in the headline; the exact figure is in the footnote
    expect(screen.getByText("$0.0061")).toBeTruthy();
    expect(container.textContent).toContain("$0.0245 audit cost ÷ 4 real-provider verdicts (1 unavailable) = $0.006129");
    expect(container.textContent).not.toMatch(/\d%\s*caught/);
  });

  it("names the unavailable control wherever the 4 scored controls appear", () => {
    const { container } = render(
      <HeroNumber hero={{ ...hero, controlsUnavailable: 1 }} cost={null} pooled={null} fallbackFrom={null} buyerList={null} />,
    );
    expect(container.textContent).toContain("4 known-clean controls (1 unavailable)");
  });

  it("the pooled figure is its own lead-size line, as a fraction over N rounds", () => {
    render(
      <HeroNumber
        hero={hero}
        cost={null}
        pooled={{ caughtPct: 86.6667, falseAccusationPct: 16.6667, rounds: 2, caught: 13, plants: 15 }}
        fallbackFrom={null}
        buyerList={null}
      />,
    );
    const line = screen.getByTestId("hero-pooled");
    expect(line.className).toContain("text-lead");
    expect(line.textContent).toMatch(/Over 2 rounds: 13\/15 caught at 16\.7% false accusations/);
  });

  it("states what this round's buyer list contains: empty, or what it skips", () => {
    const { rerender } = render(
      <HeroNumber hero={hero} cost={null} pooled={null} fallbackFrom={null} buyerList={{ roundId: 1, flagged: [], checked: 4 }} />,
    );
    expect(screen.getByTestId("hero-buyer-list").textContent).toBe(
      "Buyer list, round 1: empty. No real provider flagged among the 4 checked.",
    );
    rerender(
      <HeroNumber
        hero={hero}
        cost={null}
        pooled={null}
        fallbackFrom={null}
        buyerList={{ roundId: 3, flagged: ["darkbloom/fp4"], checked: 4 }}
      />,
    );
    expect(screen.getByTestId("hero-buyer-list").textContent).toBe(
      "Buyer list, round 3: ignore darkbloom/fp4 (1 of 4 real providers flagged).",
    );
  });

  it("says when it falls back from a round with no valid verdicts", () => {
    const { container } = render(<HeroNumber hero={hero} cost={null} pooled={null} fallbackFrom={4} buyerList={null} />);
    expect(container.textContent).toContain("Round 4 opened no valid verdicts");
    expect(container.textContent).toContain("round 3");
    expect(container.textContent).not.toContain("0% caught");
  });

  it("without any valid round shows a dash, never 0%", () => {
    const { container } = render(<HeroNumber hero={null} cost={null} pooled={null} fallbackFrom={null} buyerList={null} />);
    expect(container.textContent).not.toMatch(/\b0%/);
    expect(container.textContent).toContain("No round has produced valid verdicts yet");
  });
});
