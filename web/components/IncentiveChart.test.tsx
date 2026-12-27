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
      "Sybil ×5 (one answer, split 5 ways)",
      "Fingerprint lookup",
      "External",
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
    // the label names what a press does next; pressed wears the accent-soft fill
    expect(toggle.textContent).toBe("Chart view");
    expect(toggle.className).toContain("bg-accent-soft");
    const table = screen.getByRole("table", { name: /incentive per miner kind/i });
    const headers = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual([
      "Round",
      "Reference detector",
      "Always-clean",
      "Copier",
      "Sybil ×5 (one answer, split 5 ways)",
      "Fingerprint lookup",
      "External",
    ]);
    // one row per round, newest first, values in mono
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getByRole("rowheader").textContent)).toEqual(["3", "2", "1"]);
    expect(within(rows[0]).getAllByRole("cell").map((c) => c.textContent)).toEqual([
      "55.0%",
      "0.0%",
      "4.0%",
      "28.0%",
      "1.0%",
      "12.0%",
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
    expect(rows[0].textContent).toContain("55.0%");
    expect(rows[0].querySelector(".font-mono")?.textContent).toBe("55.0%");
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
    expect(screen.getByRole("status").textContent).toMatch(/Round 3: Reference detector 55\.0%/);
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

  it("coincident single-round dots: one neutral marker with a count, never the colour painted last", () => {
    const five = [s("reference", 0), s("always_clean", 0), s("copier", 0), s("sybil", 0), s("lookup", 0)];
    const { container } = render(<IncentiveChart series={five} />);
    expect(container.querySelectorAll("circle[data-dot]")).toHaveLength(0);
    const groups = container.querySelectorAll("[data-coincident]");
    expect(groups).toHaveLength(1);
    expect(groups[0].getAttribute("data-coincident")).toBe("reference always_clean copier sybil lookup");
    expect(groups[0].querySelector("circle")!.getAttribute("fill")).toBe("var(--text-2)");
    expect(groups[0].querySelector("[data-coincident-label]")!.textContent).toBe("5 kinds · 0.0%");
    // no series-coloured marker anywhere
    for (const c of container.querySelectorAll("circle")) expect(c.getAttribute("fill")).not.toMatch(/--data-/);
  });

  it("hiding a coinciding series drops it from the group and the count (Task 14)", async () => {
    const user = userEvent.setup();
    const five = [s("reference", 0), s("always_clean", 0), s("copier", 0), s("sybil", 0), s("lookup", 0)];
    const { container } = render(<IncentiveChart series={five} />);
    const legend = screen.getByRole("group", { name: /legend/i });
    const label = () => container.querySelector("[data-coincident-label]")?.textContent;
    expect(label()).toBe("5 kinds · 0.0%");
    await user.click(within(legend).getByRole("button", { name: /Copier/ }));
    expect(container.querySelector("[data-coincident]")!.getAttribute("data-coincident")).toBe("reference always_clean sybil lookup");
    expect(label()).toBe("4 kinds · 0.0%");
    await user.click(within(legend).getByRole("button", { name: /Sybil/ }));
    await user.click(within(legend).getByRole("button", { name: /Fingerprint lookup/ }));
    expect(label()).toBe("2 kinds · 0.0%");
    // one visible kind left: no group, its own coloured dot
    await user.click(within(legend).getByRole("button", { name: /Always-clean/ }));
    expect(container.querySelector("[data-coincident]")).toBeNull();
    const dots = container.querySelectorAll("circle[data-dot]");
    expect(dots).toHaveLength(1);
    expect(dots[0].getAttribute("fill")).toBe("var(--data-reference)");
  });

  it("one phrasing for the incentive lag: 'one round later', never a tempo promise (review M3)", () => {
    const { container, unmount } = render(<IncentiveChart series={SIX} />);
    const caption = container.querySelector("figcaption")!.textContent!;
    expect(caption).toContain("round N's weights show up in incentive one round later");
    expect(caption).not.toMatch(/tempo|on-chain one round/);
    unmount();
    render(<IncentiveChart series={[]} />);
    const empty = screen.getByText(/one round later/).textContent!;
    expect(empty).toContain("round N's weights show up in incentive one round later");
    expect(empty).not.toMatch(/tempo|on-chain incentive at the start/);
  });

  it("only the coinciding markers merge; a distinct one keeps its colour", () => {
    const { container } = render(<IncentiveChart series={[s("reference", 0.5), s("copier", 0), s("lookup", 0)]} />);
    const dots = container.querySelectorAll("circle[data-dot]");
    expect(dots).toHaveLength(1);
    expect(dots[0].getAttribute("fill")).toBe("var(--data-reference)");
    expect(container.querySelector("[data-coincident]")!.getAttribute("data-coincident")).toBe("copier lookup");
    expect(container.querySelector("[data-coincident-label]")!.textContent).toBe("2 kinds · 0.0%");
  });

  it("coincident line ends get the neutral marker too (all-zero over several rounds)", () => {
    const { container } = render(<IncentiveChart series={[s("reference", 0, 0, 0), s("copier", 0, 0, 0), s("sybil", 0, 0, 0)]} />);
    // M8: every span coincides, so no series colour paints it: one neutral dashed line instead
    for (const p of container.querySelectorAll("path[data-line]")) expect(p.getAttribute("d")).toBe("");
    expect(container.querySelectorAll("path[data-coincident-line]")).toHaveLength(1);
    expect(container.querySelectorAll("circle[data-last]")).toHaveLength(0);
    expect(container.querySelector("[data-coincident-label]")!.textContent).toBe("3 kinds · 0.0%");
    // the crosshair highlight merges the same way
    fireEvent.focus(screen.getByRole("group", { name: /incentive by round chart/i }));
    expect(container.querySelectorAll("circle[data-coincident-active]")).toHaveLength(1);
  });

  it("M8: a span where kinds coincide (equal at display precision) is drawn once, neutral --text-2 dashed, labelled 'N kinds'", () => {
    const { container } = render(
      <IncentiveChart series={[s("reference", 0.5, 0.6, 0.6), s("copier", 0, 0, 0.1), s("lookup", 0, 0.0002, 0.2)]} />,
    );
    // copier and lookup read 0.0% at rounds 1 and 2: that span is one neutral dashed segment
    const merged = container.querySelectorAll("path[data-coincident-line]");
    expect(merged).toHaveLength(1);
    expect(merged[0].getAttribute("stroke")).toBe("var(--text-2)");
    expect(merged[0].getAttribute("stroke-dasharray")).toBeTruthy();
    expect(merged[0].getAttribute("data-kinds")).toBe("copier lookup");
    expect(container.querySelector("[data-coincident-line-label]")!.textContent).toBe("2 kinds");
    // each series draws only its own spans: copier's path starts at round 2, not round 1
    const d = (k: string) => container.querySelector(`[data-series="${k}"] path[data-line]`)!.getAttribute("d")!;
    expect(d("copier").match(/M/g)).toHaveLength(1);
    expect(d("reference").match(/L/g)).toHaveLength(2);
  });

  it("C4: markers merge only when equal at display precision; close but different ones are nudged apart", () => {
    // 35.3% vs 35.1%: about 1 px apart, never one grey dot standing for both
    const { container } = render(<IncentiveChart series={[s("reference", 0.3532), s("sybil", 0.3505)]} />);
    expect(container.querySelector("[data-coincident]")).toBeNull();
    const dots = [...container.querySelectorAll("circle[data-dot]")].map((c) => Number(c.getAttribute("cy")));
    expect(dots).toHaveLength(2);
    expect(Math.abs(dots[0] - dots[1])).toBeGreaterThanOrEqual(8);
  });

  it("labels on the plot wear a surface-coloured halo, so they never sit on a line", () => {
    const { container } = render(<IncentiveChart series={[s("reference", 0, 0), s("copier", 0, 0)]} />);
    const label = container.querySelector("[data-coincident-label]")!;
    expect(label.getAttribute("stroke")).toBe("var(--surface-1)");
    expect(label.getAttribute("paint-order")).toBe("stroke");
  });

  it("M10: the y axis reads percentages with 1 decimal", () => {
    const { container } = render(<IncentiveChart series={SIX} />);
    const ticks = [...container.querySelectorAll("[data-y-tick]")].map((t) => t.textContent);
    expect(ticks).toEqual(["0.0%", "20.0%", "40.0%", "60.0%"]);
  });

  it("a tap (pointerdown, no move) picks the nearest round; the status readout stays quiet for pointer moves", () => {
    const { container } = render(<IncentiveChart series={SIX} />);
    const hit = container.querySelector('rect[fill="transparent"]')!;
    hit.closest("svg")!.getBoundingClientRect = () => ({ left: 0, top: 0, width: 720, height: 320, right: 720, bottom: 320, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(hit, { clientX: 60, pointerType: "touch" });
    expect(screen.getByTestId("crosshair").getAttribute("data-round")).toBe("1");
    // a touch pointer leaving after the tap keeps the picked round
    fireEvent.pointerLeave(hit, { pointerType: "touch" });
    expect(screen.getByTestId("crosshair").getAttribute("data-round")).toBe("1");
    expect(screen.getByRole("status").textContent).toBe("");
    fireEvent.pointerMove(hit, { clientX: 700 });
    expect(screen.getByTestId("crosshair").getAttribute("data-round")).toBe("3");
    expect(screen.getByRole("status").textContent).toBe("");
    // keyboard speaks
    const chart = screen.getByRole("group", { name: /incentive by round chart/i });
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(screen.getByRole("status").textContent).toMatch(/^Round 2: /);
    // a mouse leaving clears it when the chart isn't focused
    fireEvent.pointerLeave(hit, { pointerType: "mouse" });
    expect(screen.queryByTestId("crosshair")).toBeNull();
  });
});

describe("IncentiveChart: the switch from the local chain to testnet", () => {
  const local = { network: "ws://chain:9944", netuid: 2 };
  const testnet = { network: "test", netuid: 803 };
  const TWO = [s("reference", 0.2, 0.3, 0.6, 0.7), s("copier", 0.5, 0.4, 0.2, 0.1)];
  const MIXED = { 1: local, 2: local, 3: testnet, 4: testnet };
  const chart = () => screen.getByRole("group", { name: /incentive by round chart/i });
  const moves = (d: string) => d.match(/M/g)?.length;

  it("marks the first testnet round with a recessive rule, both chains named in text tokens", () => {
    const { container } = render(<IncentiveChart series={TWO} chains={MIXED} />);
    const mark = container.querySelector("[data-chain-switch]")!;
    expect(mark.getAttribute("data-round")).toBe("3");
    expect([...mark.querySelectorAll("text")].map((t) => [t.textContent, t.getAttribute("fill")])).toEqual([
      ["testnet (netuid 803) →", "var(--text-2)"],
      ["local chain", "var(--text-3)"],
    ]);
    const rule = mark.querySelector("line")!;
    expect(rule.getAttribute("stroke")).toBe("var(--border-strong)");
    expect(rule.getAttribute("stroke-width")).toBe("1");
    expect(chart().getAttribute("aria-label")).toContain("local chain before round 3, testnet from it");
    // no line joins the two subnets: rounds 1-2 and 3-4 are separate strokes
    for (const path of container.querySelectorAll("path[data-line]")) expect(moves(path.getAttribute("d")!)).toBe(2);
  });

  it("the tooltip and the readout say which network a round ran on", () => {
    render(<IncentiveChart series={TWO} chains={MIXED} />);
    fireEvent.focus(chart());
    const tip = () => screen.getByTestId("chart-tooltip").textContent;
    expect(tip()).toContain("Round 4 · testnet");
    expect(screen.getByRole("status").textContent).toMatch(/^Round 4 \(testnet\): /);
    fireEvent.keyDown(chart(), { key: "Home" });
    expect(tip()).toContain("Round 1 · local chain");
  });

  it("the table view has a Network column; a round with no readable document reads —", async () => {
    render(<IncentiveChart series={TWO} chains={{ 1: local, 3: testnet, 4: testnet }} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Table view" }));
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader")[1].textContent).toBe("Network");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual([
      "testnet · netuid 803",
      "testnet · netuid 803",
      "—",
      "local chain · netuid 2",
    ]);
  });

  it.each([
    ["testnet", { 1: testnet, 2: testnet, 3: testnet, 4: testnet }],
    ["the local chain", { 1: local, 2: local, 3: local, 4: local }],
  ])("every round on %s: no marker, unbroken lines, no Network column", async (_name, chains) => {
    const { container } = render(<IncentiveChart series={TWO} chains={chains} />);
    expect(container.querySelector("[data-chain-switch]")).toBeNull();
    for (const path of container.querySelectorAll("path[data-line]")) expect(moves(path.getAttribute("d")!)).toBe(1);
    await userEvent.setup().click(screen.getByRole("button", { name: "Table view" }));
    expect(screen.queryByRole("columnheader", { name: "Network" })).toBeNull();
  });
});
