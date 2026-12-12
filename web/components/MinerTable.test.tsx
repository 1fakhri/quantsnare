// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { MinerStat } from "@/lib/miners";
import { MinerTable } from "./MinerTable";

const row = (over: Partial<MinerStat>): MinerStat => ({
  hotkey: "5Ref",
  uid: 1,
  kind: "reference",
  rounds: 10,
  meanScore: 0.4,
  lastScore: 0.5,
  ema: 0.45,
  weight: 0.6,
  weightRound: 19,
  plantAccuracy: 0.8,
  falseAccusationRate: 0.1,
  ...over,
});

const STATS: MinerStat[] = [
  row({}),
  row({ hotkey: "5Cop", uid: 2, kind: "copier", weight: 0.1, weightRound: 17, rounds: 3 }),
  row({ hotkey: "5New", uid: 3, kind: "external", weight: null, weightRound: null, rounds: 1 }),
];

const cells = (r: HTMLElement) => within(r).getAllByRole("cell");

describe("MinerTable", () => {
  it("'Last weight set' names its round; a row from an older set names its own; none reads —", () => {
    render(<MinerTable stats={STATS} rounds={10} />);
    const table = screen.getByRole("table", { name: /per-miner/i });
    const head = within(table).getByRole("columnheader", { name: /last weight set/i });
    expect(head.textContent).toMatch(/Last weight set\s*round 19/);
    const [, ref, cop, fresh] = within(table).getAllByRole("row");
    const w = (r: HTMLElement) => cells(r).find((c) => c.hasAttribute("data-weight"))!;
    expect(w(ref).textContent).toMatch(/^Last weight set( · round 19)?60(\.0)?%$/);
    expect(w(ref).getAttribute("title")).toBe("Weights set in round 19");
    expect(w(cop).textContent).toMatch(/10(\.0)?% · round 17$/);
    expect(w(fresh).textContent).toMatch(/—$/);
    expect(w(fresh).getAttribute("title")).toBe("Weights not set in these rounds");
  });

  it("a row over fewer rounds than the window shows n/N beside its mean", () => {
    render(<MinerTable stats={STATS} rounds={10} />);
    const [, ref, cop, fresh] = screen.getAllByRole("row");
    const mean = (r: HTMLElement) => cells(r).find((c) => c.hasAttribute("data-mean"))!;
    expect(within(mean(ref)).queryByTitle(/rounds/)).toBeNull();
    expect(within(mean(cop)).getByTitle("Mean over 3 of 10 rounds").textContent).toBe("3/10");
    expect(within(mean(fresh)).getByTitle("Mean over 1 of 10 rounds").textContent).toBe("1/10");
  });

  it("explicit table roles, so the stacked mobile layout (display:block) keeps its semantics", () => {
    const { container } = render(<MinerTable stats={STATS} rounds={10} />);
    expect(container.querySelector("table")!.getAttribute("role")).toBe("table");
    for (const tr of container.querySelectorAll("tr")) expect(tr.getAttribute("role")).toBe("row");
    for (const th of container.querySelectorAll("thead th")) expect(th.getAttribute("role")).toBe("columnheader");
    for (const th of container.querySelectorAll("tbody th")) expect(th.getAttribute("role")).toBe("rowheader");
    for (const td of container.querySelectorAll("td")) expect(td.getAttribute("role")).toBe("cell");
    for (const g of container.querySelectorAll("thead, tbody")) expect(g.getAttribute("role")).toBe("rowgroup");
  });
});
