// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CostFigures } from "@/lib/round";
import { CostPanel } from "./CostPanel";

const base: CostFigures = { usd: 0.0245, verdicts: 4, perVerdict: 0.006125, queried: 9, scored: 6, targetsUnavailable: 1, unprobed: 0, spend: null };

describe("CostPanel: the spend summary", () => {
  it("absent on a document without spend", () => {
    render(<CostPanel cost={base} roundId={1} />);
    expect(screen.queryByTestId("spend-summary")).toBeNull();
  });

  it("sets probed of total, the caps and refused calls, compact; unprobed miners named", () => {
    render(
      <CostPanel
        cost={{ ...base, queried: 8, unprobed: 2, spend: { per_set_cap: 0.18, round_cap: 0.54, sets_total: 4, sets_probed: 3, sets_refused_calls: 1 } }}
        roundId={5}
      />,
    );
    expect(screen.getByTestId("spend-summary").textContent).toBe(
      "Spend cap: 3 of 4 probe sets probed · $0.18 per set · $0.54 per round · 1 set had calls refused at its cap · 2 miners not probed (not scored)",
    );
    expect(screen.getByText("2 not probed")).toBeTruthy();
  });

  it("nothing refused, every set probed: says so plainly", () => {
    render(<CostPanel cost={{ ...base, spend: { per_set_cap: 0.18, round_cap: 0.54, sets_total: 3, sets_probed: 3, sets_refused_calls: 0 } }} roundId={5} />);
    expect(screen.getByTestId("spend-summary").textContent).toBe(
      "Spend cap: 3 of 3 probe sets probed · $0.18 per set · $0.54 per round · no call refused",
    );
  });
});
