// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Series } from "@/lib/schema";
import { IncentiveChart } from "./IncentiveChart";

const s = (kind: string, ...values: number[]): Series => ({
  kind,
  points: values.map((value, i) => ({ round_id: i + 1, value })),
});

/** Three rounds, all six slots, deliberately out of slot order. */
const SIX: Series[] = [
  s("lookup", 0.05, 0.02, 0.01),
  s("copier", 0.1, 0.06, 0.04),
  s("reference", 0.4, 0.5, 0.55),
  s("external", 0.05, 0.1, 0.12),
  s("always_clean", 0, 0, 0),
  s("sybil", 0.4, 0.32, 0.28),
];

const lineStroke = (container: HTMLElement, kind: string) =>
  container.querySelector(`[data-series="${kind}"] path[data-line]`)?.getAttribute("stroke");

describe("IncentiveChart", () => {
  it("colour follows the kind, not the rank: hiding a series keeps the others' colours", async () => {
    const user = userEvent.setup();
    const { container } = render(<IncentiveChart series={SIX} />);
    const before = Object.fromEntries(SIX.map((x) => [x.kind, lineStroke(container, x.kind)]));
    expect(before).toEqual({
      lookup: "var(--data-lookup)",
      copier: "var(--data-copier)",
      reference: "var(--data-reference)",
      external: "var(--data-external)",
      always_clean: "var(--data-always-clean)",
      sybil: "var(--data-sybil)",
    });
    const legend = screen.getByRole("group", { name: /legend/i });
    const ref = within(legend).getByRole("button", { name: /Reference detector/ });
    expect(ref.getAttribute("aria-pressed")).toBe("true");
    await user.click(ref);
    expect(ref.getAttribute("aria-pressed")).toBe("false");
    expect(container.querySelector('[data-series="reference"]')).toBeNull();
    for (const kind of ["lookup", "copier", "external", "always_clean", "sybil"]) {
      expect(lineStroke(container, kind)).toBe(before[kind]);
    }
    // the legend key keeps its slot colour while hidden too
    await user.click(within(legend).getByRole("button", { name: /Copier/ }));
    expect(lineStroke(container, "sybil")).toBe("var(--data-sybil)");
    expect(lineStroke(container, "lookup")).toBe("var(--data-lookup)");
  });

  it("legend lists the series in the direction's slot order, whatever the input order", () => {
    render(<IncentiveChart series={SIX} />);
    const legend = screen.getByRole("group", { name: /legend/i });
    expect(within(legend).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Reference detector",
      "Always-clean",
      "Copier",
      "Sybil ×5 (summed)",
      "Fingerprint lookup",
      "External miners",
    ]);
  });

  it("the table view lists every series, behind a real aria-pressed toggle", async () => {
    const user = userEvent.setup();
    render(<IncentiveChart series={SIX} />);
    const toggle = screen.getByRole("button", { name: "Table view" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(screen.queryByRole("table")).toBeNull();
    await user.click(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    const table = screen.getByRole("table", { name: /incentive per miner kind/i });
    const headers = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual([
      "Round",
      "Reference detector",
      "Always-clean",
      "Copier",
      "Sybil ×5 (summed)",
      "Fingerprint lookup",
      "External miners",
    ]);
    // one row per round, newest first, values in mono
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getByRole("rowheader").textContent)).toEqual(["3", "2", "1"]);
    expect(within(rows[0]).getAllByRole("cell").map((c) => c.textContent)).toEqual([
      "0.5500",
      "0.0000",
      "0.0400",
      "0.2800",
      "0.0100",
      "0.1200",
    ]);
    // the chart is gone while the table shows; toggling back restores it
    expect(screen.queryByRole("group", { name: /incentive by round chart/i })).toBeNull();
    await user.click(toggle);
    expect(screen.getByRole("group", { name: /incentive by round chart/i })).toBeTruthy();
  });

  it("an empty series list renders the empty state", () => {
    const { container } = render(<IncentiveChart series={[]} />);
    expect(screen.getByText("No incentive recorded yet")).toBeTruthy();
    expect(container.querySelector("svg path[data-line]")).toBeNull();
    expect(screen.queryByRole("button", { name: "Table view" })).toBeNull();
  });

  it("keyboard: focus puts the crosshair on the newest round; arrows, Home and End move it", () => {
    render(<IncentiveChart series={SIX} />);
    const chart = screen.getByRole("group", { name: /incentive by round chart/i });
    expect(chart.getAttribute("tabindex")).toBe("0");
    expect(screen.queryByTestId("chart-tooltip")).toBeNull();
    fireEvent.focus(chart);
    const tip = () => screen.getByTestId("chart-tooltip");
    expect(within(tip()).getByText("Round 3")).toBeTruthy();
    expect(screen.getByTestId("crosshair").getAttribute("data-round")).toBe("3");
    // every series at that round, sorted by value, values in mono
    const rows = within(tip()).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("data-kind"))).toEqual([
      "reference",
      "sybil",
      "external",
      "copier",
      "lookup",
      "always_clean",
    ]);
    expect(rows[0].textContent).toContain("0.5500");
    expect(rows[0].querySelector(".font-mono")?.textContent).toBe("0.5500");
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(within(tip()).getByText("Round 2")).toBeTruthy();
    fireEvent.keyDown(chart, { key: "Home" });
    expect(within(tip()).getByText("Round 1")).toBeTruthy();
    fireEvent.keyDown(chart, { key: "ArrowLeft" }); // clamps at the first round
    expect(within(tip()).getByText("Round 1")).toBeTruthy();
    fireEvent.keyDown(chart, { key: "End" });
    expect(within(tip()).getByText("Round 3")).toBeTruthy();
    fireEvent.keyDown(chart, { key: "ArrowRight" });
    expect(within(tip()).getByText("Round 3")).toBeTruthy();
    // a screen reader hears the same readout
    expect(screen.getByRole("status").textContent).toMatch(/Round 3: Reference detector 0\.5500/);
    fireEvent.keyDown(chart, { key: "Escape" });
    expect(screen.queryByTestId("chart-tooltip")).toBeNull();
    fireEvent.blur(chart);
    expect(screen.queryByTestId("chart-tooltip")).toBeNull();
  });

  it("the tooltip leaves out a hidden series", async () => {
    const user = userEvent.setup();
    render(<IncentiveChart series={SIX} />);
    await user.click(screen.getByRole("button", { name: /Copier/ }));
    const chart = screen.getByRole("group", { name: /incentive by round chart/i });
    fireEvent.focus(chart);
    const kinds = within(screen.getByTestId("chart-tooltip"))
      .getAllByRole("listitem")
      .map((r) => r.getAttribute("data-kind"));
    expect(kinds).not.toContain("copier");
    expect(kinds).toHaveLength(5);
  });

  it("a single round: dots, not lines, with a note", () => {
    const { container } = render(<IncentiveChart series={[s("reference", 0.7), s("copier", 0.3)]} />);
    expect(container.querySelector("path[data-line]")).toBeNull();
    expect(container.querySelectorAll("circle[data-dot]")).toHaveLength(2);
    expect(screen.getByText(/One round recorded so far/)).toBeTruthy();
  });

  it("all-zero series: still drawn, with the note", () => {
    const { container } = render(<IncentiveChart series={[s("reference", 0, 0), s("copier", 0, 0)]} />);
    expect(container.querySelectorAll("path[data-line]")).toHaveLength(2);
    expect(screen.getByText("Incentive 0: validator weights not yet applied.")).toBeTruthy();
  });

  it("always captions the lag; end labels only for <= 4 series, legend only for >= 2", () => {
    const { container, unmount } = render(<IncentiveChart series={SIX} />);
    expect(screen.getByText(/Incentive read at the start of the next round/)).toBeTruthy();
    expect(container.querySelectorAll("[data-end-label]")).toHaveLength(0);
    unmount();
    const two = render(<IncentiveChart series={[s("reference", 0.2, 0.7), s("copier", 0.6, 0.1)]} />);
    expect([...two.container.querySelectorAll("[data-end-label]")].map((t) => t.textContent)).toEqual([
      "Reference detector",
      "Copier",
    ]);
    // end labels wear text tokens, never the series colour
    for (const t of two.container.querySelectorAll("[data-end-label]")) expect(t.getAttribute("fill")).toBe("var(--text-2)");
    two.unmount();
    render(<IncentiveChart series={[s("reference", 0.2, 0.7)]} />);
    expect(screen.queryByRole("group", { name: /legend/i })).toBeNull();
  });

  it("colliding end labels drop (the legend carries identity)", () => {
    const { container } = render(<IncentiveChart series={[s("reference", 0.2, 0.5), s("copier", 0.6, 0.5)]} />);
    expect(container.querySelectorAll("[data-end-label]")).toHaveLength(0);
    expect(screen.getByRole("group", { name: /legend/i })).toBeTruthy();
  });
});
