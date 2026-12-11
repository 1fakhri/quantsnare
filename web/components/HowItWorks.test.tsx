// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { HowItWorks } from "./HowItWorks";

const base = { roundId: 1, planHash: "a".repeat(64), commitBlock: 1, answered: { n: 18, of: 20 }, sealedMiners: 9, revealDrandRound: 5 };

describe("HowItWorks", () => {
  it("a revealed round with no scoring miners says no weights were set", () => {
    const { container } = render(<HowItWorks values={{ ...base, weights: "none" }} />);
    expect(container.textContent).toContain("no weights (no scoring miners)");
    expect(container.textContent).not.toContain("after the reveal");
  });
  it("weights set", () => {
    const { container } = render(<HowItWorks values={{ ...base, weights: "set" }} />);
    expect(container.textContent).toContain("weights set");
  });
});
