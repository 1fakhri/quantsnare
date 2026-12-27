// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MinerStat } from "@/lib/miners";
import { MinerTable } from "./MinerTable";

const row = (over: Partial<MinerStat>): MinerStat => ({
  hotkey: "5Ref",
  uid: 1,
  kind: "reference",
  rounds: 10,
  unprobed: 0,
  lastRound: 20,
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

const syb = (uid: number) =>
  row({ hotkey: `5Syb${uid}xxxxxxxx`, uid, kind: "sybil", meanScore: 0.125, lastScore: 0.136, ema: 0.129, weight: 0.068, plantAccuracy: 0.86, falseAccusationRate: 0.12 });
const WITH_SYBILS: MinerStat[] = [row({}), ...[6, 7, 8, 9, 10].map(syb), row({ hotkey: "5Ext", uid: 11, kind: "external" })];

const table = () => screen.getByRole("table", { name: /per-miner/i });
const bodyRows = () => within(table()).getAllByRole("row").slice(1);
const cells = (r: HTMLElement) => within(r).getAllByRole("cell");

describe("MinerTable (md and up)", () => {
  it("'Last weight set' names its round; a row from an older set names its own; none reads —", () => {
    render(<MinerTable chain="testnet" stats={STATS} rounds={10} />);
    const head = within(table()).getByRole("columnheader", { name: /last weight set/i });
    expect(head.textContent).toMatch(/Last weight set\s*round 19/);
    const [ref, cop, fresh] = bodyRows();
    const w = (r: HTMLElement) => cells(r).find((c) => c.hasAttribute("data-weight"))!;
    expect(w(ref).textContent).toBe("60.0%");
    expect(w(ref).getAttribute("title")).toBe("Weights set in round 19");
    expect(w(cop).textContent).toBe("10.0% · round 17");
    expect(w(fresh).textContent).toBe("—");
    expect(w(fresh).getAttribute("title")).toBe("Weights not set in these rounds");
  });

  it("M10: one precision in the panel: every percentage has 1 decimal", () => {
    render(<MinerTable chain="testnet" stats={STATS} rounds={10} />);
    const [ref] = bodyRows();
    expect(cells(ref).map((c) => c.textContent)).toContain("80.0%");
    expect(cells(ref).map((c) => c.textContent)).toContain("10.0%");
  });

  it("a row over fewer rounds than the window shows n/N beside its mean", () => {
    render(<MinerTable chain="testnet" stats={STATS} rounds={10} />);
    const [ref, cop, fresh] = bodyRows();
    const mean = (r: HTMLElement) => cells(r).find((c) => c.hasAttribute("data-mean"))!;
    expect(within(mean(ref)).queryByTitle(/rounds/)).toBeNull();
    expect(within(mean(cop)).getByTitle("Mean over 3 of 10 rounds").textContent).toBe("3/10");
    expect(within(mean(fresh)).getByTitle("Mean over 1 of 10 rounds").textContent).toBe("1/10");
  });

  it("unprobed rounds: n/N says why, and an unprobed newest round reads — (not probed), never 0.000", () => {
    render(<MinerTable chain="testnet" stats={[row({ rounds: 9, unprobed: 1, lastScore: null, lastRound: 20 })]} rounds={10} />);
    const [r] = bodyRows();
    expect(within(r).getByTitle("Mean over 9 of 10 rounds (1 not probed)").textContent).toBe("9/10");
    const last = cells(r).find((c) => c.hasAttribute("data-last"))!;
    expect(last.textContent).toBe("—");
    expect(last.getAttribute("title")).toBe("Not probed in round 20 (its probe set wasn't picked under the spend cap)");
  });

  it("M6: the Sybil hotkeys group under one expandable row with the summed score and weight", async () => {
    const user = userEvent.setup();
    render(<MinerTable chain="testnet" stats={WITH_SYBILS} rounds={10} />);
    expect(bodyRows()).toHaveLength(3); // reference, Sybil ×5, external
    const group = bodyRows()[1];
    const toggle = within(group).getByRole("button", { name: /Sybil ×5/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(group.textContent).toMatch(/5 hotkeys/);
    expect(cells(group).find((c) => c.hasAttribute("data-mean"))!.textContent).toBe("0.625");
    expect(cells(group).find((c) => c.hasAttribute("data-weight"))!.textContent).toMatch(/^34\.0%/);
    await user.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(bodyRows()).toHaveLength(8);
    expect(bodyRows()[2].textContent).toMatch(/5Syb6x/);
  });
});

describe("MinerTable below md: compact cards (M17)", () => {
  it("a header (hotkey + kind), three metrics and a More disclosure; the Sybils share one card", () => {
    render(<MinerTable chain="testnet" stats={WITH_SYBILS} rounds={10} />);
    const list = screen.getByRole("list", { name: /per-miner results/i });
    const cards = within(list).getAllByRole("listitem");
    expect(cards).toHaveLength(3);
    const [ref, sy] = cards;
    expect(ref.textContent).toMatch(/Reference detector/);
    const metrics = [...ref.querySelectorAll("[data-metric]")].map((m) => m.getAttribute("data-metric"));
    expect(metrics).toEqual(["mean", "plants", "false"]);
    const more = within(ref).getByText("More").closest("details")!;
    expect(more.textContent).toMatch(/UID/);
    expect(more.textContent).toMatch(/Last score/);
    expect(more.textContent).toMatch(/EMA/);
    expect(more.textContent).toMatch(/Last weight set/);
    expect(sy.textContent).toMatch(/Sybil ×5/);
    expect(sy.querySelector('[data-metric="mean"]')!.textContent).toMatch(/0\.625/);
  });
});
