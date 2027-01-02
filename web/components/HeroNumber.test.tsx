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
        chain="testnet" pooled={null}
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
      <HeroNumber hero={{ ...hero, controlsUnavailable: 1 }} cost={null} chain="testnet" pooled={null} fallbackFrom={null} buyerList={null} />,
    );
    expect(container.textContent).toContain("4 known-clean controls (1 unavailable)");
  });

  it("the pooled figure is its own lead-size line, as a fraction over N rounds", () => {
    render(
      <HeroNumber
        hero={hero}
        cost={null}
        chain="testnet" pooled={{ caughtPct: 86.6667, falseAccusationPct: 16.6667, rounds: 2, caught: 13, plants: 15 }}
        fallbackFrom={null}
        buyerList={null}
      />,
    );
    const line = screen.getByTestId("hero-pooled");
    expect(line.className).toContain("text-lead");
    expect(line.textContent).toMatch(/Over 2 testnet rounds: 13\/15 caught at 16\.7% false accusations/);
  });

  it("states what this round's buyer list contains: empty, or what it skips", () => {
    const { rerender } = render(
      <HeroNumber hero={hero} cost={null} chain="testnet" pooled={null} fallbackFrom={null} buyerList={{ roundId: 1, flagged: [], checked: 4 }} />,
    );
    expect(screen.getByTestId("hero-buyer-list").textContent).toBe(
      "Buyer list, round 1: empty. No real provider flagged among the 4 checked.",
    );
    rerender(
      <HeroNumber
        hero={hero}
        cost={null}
        chain="testnet" pooled={null}
        fallbackFrom={null}
        buyerList={{ roundId: 3, flagged: ["darkbloom/fp4"], checked: 4 }}
      />,
    );
    expect(screen.getByTestId("hero-buyer-list").textContent).toBe(
      "Buyer list, round 3: ignore darkbloom/fp4 (1 of 4 real providers flagged).",
    );
  });

  it("says when it falls back from a round with no valid verdicts", () => {
    const { container } = render(<HeroNumber hero={hero} cost={null} chain="testnet" pooled={null} fallbackFrom={4} buyerList={null} />);
    expect(container.textContent).toContain("Round 4 opened no valid verdicts");
    expect(container.textContent).toContain("round 3");
    expect(container.textContent).not.toContain("0% caught");
  });

  it("no planted endpoint was available: says that instead", () => {
    const { container, rerender } = render(
      <HeroNumber hero={hero} cost={null} chain="testnet" pooled={null} fallbackFrom={4} fallbackNoPlants buyerList={null} />,
    );
    expect(container.textContent).toContain("No planted endpoint was available in round 4; these figures are from round 3.");
    expect(container.textContent).not.toMatch(/opened no/);
    rerender(<HeroNumber hero={null} cost={null} chain="testnet" pooled={null} fallbackFrom={4} fallbackNoPlants buyerList={null} />);
    expect(container.textContent).toContain("No round has a result yet: no planted endpoint was available in round 4.");
  });

  it("without any valid round shows a dash, never 0%", () => {
    const { container } = render(<HeroNumber hero={null} cost={null} chain="testnet" pooled={null} fallbackFrom={null} buyerList={null} />);
    expect(container.textContent).not.toMatch(/\b0%/);
    expect(container.textContent).toContain("No round has produced valid verdicts yet");
  });
});

describe("HeroNumber: the current chain's figure and the local history", () => {
  const history = { caughtPct: 75, falseAccusationPct: 0, rounds: 9, caught: 66, plants: 88 };
  const pooled = { caughtPct: 79, falseAccusationPct: 0, rounds: 3, caught: 22, plants: 28 };

  it("testnet pooled first, the local rounds on their own line, never summed", () => {
    render(<HeroNumber hero={hero} cost={null} chain="testnet" pooled={pooled} history={history} fallbackFrom={null} buyerList={null} />);
    expect(screen.getByTestId("hero-pooled").textContent).toBe("Over 3 testnet rounds: 22/28 caught at 0% false accusations.");
    expect(screen.getByTestId("hero-history").textContent).toBe("Plus 9 scored local-chain rounds: 66/88 caught at 0% false accusations.");
  });

  it("one testnet round still says its n when there is history beside it", () => {
    render(
      <HeroNumber hero={hero} cost={null} chain="testnet" pooled={{ ...pooled, rounds: 1 }} history={history} fallbackFrom={null} buyerList={null} />,
    );
    expect(screen.getByTestId("hero-pooled").textContent).toMatch(/^Over 1 testnet round: /);
  });

  it("no scored testnet round yet: says so, with the local history labelled", () => {
    const { container } = render(
      <HeroNumber hero={null} cost={null} chain="testnet" pooled={null} history={history} fallbackFrom={null} buyerList={null} />,
    );
    expect(container.textContent).toContain("No testnet round has produced valid verdicts yet.");
    expect(screen.getByTestId("hero-history").textContent).toBe("Earlier, 9 scored local-chain rounds: 66/88 caught at 0% false accusations.");
  });
});
