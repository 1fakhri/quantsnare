// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import { revealedMatrix, sealedMatrix } from "@/lib/round";
import type { RevealedRound } from "@/lib/schema";
import { RevealMatrix } from "./RevealMatrix";

// whole-page / 20 x 11 matrix renders in jsdom take seconds under a fully parallel run (this file only)
vi.setConfig({ testTimeout: 20_000 });

const round = roundFixture as unknown as RevealedRound;
const bodyRows = () => within(screen.getByRole("table")).getAllByRole("row").filter((r) => r.closest("tbody"));

describe("RevealMatrix: sealed (before the reveal)", () => {
  it("hatched cells carry no lock icon each (one per column header is enough)", () => {
    const { container } = render(<RevealMatrix sealed={sealedMatrix(round.labels, round.sealed_sha256)} />);
    expect(container.querySelectorAll("tbody svg")).toHaveLength(0);
    expect(container.querySelectorAll("tbody .hatch").length).toBeGreaterThan(0);
  });

  it("shows 20 labels with hatched cells and leaks nothing: no provider, role, family or verdict", () => {
    const { container } = render(<RevealMatrix sealed={sealedMatrix(round.labels, round.sealed_sha256)} />);
    expect(bodyRows()).toHaveLength(20);
    expect(screen.getAllByText("sealed").length).toBeGreaterThan(0);
    const html = container.innerHTML;
    const secrets = [
      ...round.plan.endpoints.map((e) => e.provider_slug),
      ...round.plan.endpoints.flatMap((e) => (e.family ? [e.family] : [])),
      "target",
      "control",
      "plant",
      "withheld",
    ];
    for (const s of secrets) expect(html.toLowerCase()).not.toContain(s.toLowerCase());
    expect(html).not.toMatch(/0\.\d\d/); // no P values
    expect(screen.queryByRole("button", { name: /plants/i })).toBeNull();
  });
});

describe("RevealMatrix: revealed", () => {
  it("is a real table: caption, column and row headers with scope", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const table = screen.getByRole("table");
    expect(table.querySelector("caption")?.textContent).toMatch(/round 1/i);
    // the Network header twice: second and sticky below md, last at md and up (only one is displayed)
    expect(table.querySelectorAll('th[scope="col"]').length).toBe(1 + round.miners.length + 2);
    // reference, sybil (×2: "Sybil ×5" below md, the 5-column group at md+), copier, lookup, always_clean
    expect(table.querySelectorAll('th[scope="colgroup"]').length).toBe(6);
    expect(table.querySelectorAll('tbody th[scope="row"]').length).toBe(20);
    expect(within(table).getByText(/5 copies/)).toBeTruthy();
  });

  it("shows provider and role after the reveal, with correctness icons against truth", () => {
    const { container } = render(<RevealMatrix revealed={revealedMatrix(round)} />);
    expect(screen.getByText("darkbloom/fp4")).toBeTruthy();
    expect(container.querySelectorAll('[data-truth="correct"]').length).toBeGreaterThan(0);
    expect(container.querySelectorAll('[data-truth="wrong"]').length).toBeGreaterThan(0);
    expect(container.querySelectorAll('[data-truth="hedged"]').length).toBeGreaterThan(0);
    // never colour alone: every truth mark has text for assistive tech
    for (const el of container.querySelectorAll("[data-truth]")) {
      expect(el.textContent).toMatch(/correct|wrong|uncertain/);
    }
    // targets carry no truth mark
    const target = bodyRows().find((r) => r.querySelector("th")?.textContent?.includes("target"))!;
    expect(target.querySelectorAll("[data-truth]")).toHaveLength(0);
  });

  it("tags the withheld family's row", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const tags = screen.getAllByText("withheld family");
    expect(tags).toHaveLength(1);
    expect(tags[0].closest("tr")?.querySelector("th")?.textContent).toContain("ep-04");
  });

  it("marks unavailable endpoints and shows a missing P as — (scored as 0.5)", () => {
    const r = JSON.parse(JSON.stringify(round)) as RevealedRound;
    r.miners.find((m) => m.kind === "copier")!.verdicts = {};
    render(<RevealMatrix revealed={revealedMatrix(r)} />);
    expect(screen.getAllByText("unavailable")).toHaveLength(round.unavailable.length);
    // the copier gave no P: its cells read — with the scorer's 0.5 spelled out
    const dashes = within(screen.getByRole("table")).getAllByText("—").map((d) => d.closest("td")!.textContent);
    expect(dashes.filter((t) => /no answer from Copier .* scored as 0\.5/.test(t ?? ""))).toHaveLength(18);
  });

  it("a — says the right thing per context: unavailable rows and the network column are never 'scored as 0.5'", () => {
    const r = JSON.parse(JSON.stringify(round)) as RevealedRound;
    // ep-03: no scoring miner answered, so the network has no verdict
    for (const m of r.miners) delete m.verdicts["ep-03"];
    render(<RevealMatrix revealed={revealedMatrix(r)} />);
    const table = screen.getByRole("table");
    const dashCells = within(table).getAllByText("—").map((d) => d.closest("td")!);
    const text = (row: string) => dashCells.filter((td) => td.closest("tr")!.querySelector("th")!.textContent!.startsWith(row));
    for (const td of text(round.unavailable[0])) {
      expect(td.textContent).toMatch(/unavailable this round, not scored/);
      expect(td.querySelector("[title]")!.getAttribute("title")).not.toMatch(/0\.5/);
    }
    const ep03 = text("ep-03");
    const network = ep03[ep03.length - 1];
    expect(network.textContent).toMatch(/no network verdict: no scoring miner answered/);
    expect(network.textContent).not.toMatch(/0\.5/);
    expect(network.querySelector("[title]")!.getAttribute("title")).not.toMatch(/0\.5/);
    const miner = ep03.find((td) => td.dataset.col === "1")!;
    expect(miner.querySelector("[title]")!.getAttribute("title")).toMatch(/P = 0\.5/);
  });

  it("filter chips are real buttons with aria-pressed and filter the rows", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const all = screen.getByRole("button", { name: /^All/ });
    const plants = screen.getByRole("button", { name: /^Plants/ });
    expect(all.getAttribute("aria-pressed")).toBe("true");
    expect(plants.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(plants);
    expect(plants.getAttribute("aria-pressed")).toBe("true");
    expect(all.getAttribute("aria-pressed")).toBe("false");
    expect(bodyRows()).toHaveLength(10);
    fireEvent.click(screen.getByRole("button", { name: /^Controls/ }));
    expect(bodyRows()).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: /^Targets/ }));
    expect(bodyRows()).toHaveLength(5);
    fireEvent.click(all);
    expect(bodyRows()).toHaveLength(20);
  });

  it("cells are keyboard-reachable; focusing one shows its full reading", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const cells = [...document.querySelectorAll<HTMLElement>("[data-cell]")];
    const first = cells.find((c) => c.tabIndex === 0)!;
    expect(first).toBeTruthy();
    expect(cells.filter((c) => c.tabIndex === 0)).toHaveLength(1); // one tab stop, arrows move within
    fireEvent.focus(first);
    expect(screen.getByTestId("matrix-readout").textContent).toMatch(/ep-01/);
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(document.activeElement?.getAttribute("data-col")).toBe("1");
    expect(screen.getByTestId("matrix-readout").textContent).toMatch(/Reference detector/);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement?.getAttribute("data-row")).toBe("1");
  });
});

describe("RevealMatrix: UI gate 1 (pass A)", () => {
  const cellsWith = (status: string) => [...document.querySelectorAll<HTMLElement>(`[data-status="${status}"]`)];

  it("a non-hue cue on every cell, targets included: flagged a solid left bar, uncertain dotted, clean none (M4 + C1)", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    expect(cellsWith("flagged").length).toBeGreaterThan(0);
    for (const el of cellsWith("flagged")) expect(el.dataset.bar).toBe("solid");
    for (const el of cellsWith("uncertain")) expect(el.dataset.bar).toBe("dotted");
    for (const el of cellsWith("clean")) expect(el.dataset.bar).toBeUndefined();
    const target = bodyRows().find((r) => r.querySelector("th")?.textContent?.includes("target") && r.querySelector("[data-bar]"));
    expect(target).toBeTruthy();
  });

  it("legend swatches have a 1 px border in the mark colour, and the legend defines a control (B2)", () => {
    const { container } = render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const legend = screen.getByRole("list", { name: "Legend" });
    expect(legend.querySelector("[data-swatch=flagged]")!.className).toContain("border-flagged");
    expect(legend.querySelector("[data-swatch=uncertain]")!.className).toContain("border-uncertain");
    expect(legend.querySelector("[data-swatch=clean]")!.className).toContain("border-clean");
    expect(container.textContent).toContain("control = an fp16/fp8 endpoint, known to serve the reference-grade model");
  });

  it("the withheld-family tag is a neutral dashed chip, never the accent", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const tag = screen.getByText("withheld family");
    expect(tag.className).not.toContain("accent");
    expect(tag.className).toContain("border-dashed");
  });

  it("column header numbers say what they are: score", () => {
    render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const head = screen.getByRole("table").querySelector("thead")!;
    expect(head.textContent).toContain("score 0.743");
  });

  it("below md: Network is the second sticky column, a scroll hint, and the 5 identical Sybils fold into one (M5)", () => {
    const { container } = render(<RevealMatrix revealed={revealedMatrix(round)} />);
    const firstRow = bodyRows()[0];
    const second = firstRow.children[1] as HTMLElement;
    expect(second.dataset.col).toBe(String(round.miners.length + 1)); // the network column
    expect(second.className).toMatch(/md:hidden/);
    expect(second.className).toMatch(/sticky/);
    const last = firstRow.lastElementChild as HTMLElement;
    expect(last.dataset.col).toBe(second.dataset.col);
    expect(last.className).toMatch(/max-md:hidden/);
    expect(screen.getByTestId("matrix-scroll-hint").textContent).toContain("Scroll for 9 miners →");
    expect(screen.getByText("Sybil ×5").closest("th")!.className).toMatch(/md:hidden/);
    const sybilCols = [...container.querySelectorAll<HTMLElement>("thead th[data-kind=sybil]")];
    expect(sybilCols).toHaveLength(5);
    expect(sybilCols.slice(1).every((th) => th.className.includes("max-md:hidden"))).toBe(true);
    expect(screen.getByTestId("matrix-scroll-hint").textContent).toMatch(/Sybil ×5.*identical/);
  });

  it("Sybils that answered differently keep their own columns at every width", () => {
    const r = JSON.parse(JSON.stringify(round)) as RevealedRound;
    r.miners.find((m) => m.kind === "sybil")!.verdicts["ep-03"] = 0.99;
    const { container } = render(<RevealMatrix revealed={revealedMatrix(r)} />);
    expect(screen.queryByText("Sybil ×5")).toBeNull();
    expect([...container.querySelectorAll("thead th[data-kind=sybil]")].some((th) => th.className.includes("max-md:hidden"))).toBe(false);
  });

  it("a 3-decimal P reads with its threshold in the readout", () => {
    const r = JSON.parse(JSON.stringify(round)) as RevealedRound;
    r.miners.find((m) => m.kind === "reference")!.verdicts["ep-03"] = 0.5996;
    render(<RevealMatrix revealed={revealedMatrix(r)} />);
    const cell = document.querySelector<HTMLElement>('[data-row="2"][data-col="1"]')!;
    fireEvent.focus(cell);
    expect(screen.getByTestId("matrix-readout").textContent).toContain("P 0.5996 (< 0.6)");
  });
});

describe("RevealMatrix: an unprobed miner (spend cap rotation)", () => {
  it("its header reads 'not probed' (no score) and its cells say so, never 'scored 0.5'", () => {
    const r = JSON.parse(JSON.stringify(round)) as RevealedRound;
    Object.assign(r.miners.find((m) => m.kind === "copier")!, { verdicts: {}, score: 0, unprobed: true });
    const { container } = render(<RevealMatrix revealed={revealedMatrix(r)} />);
    const head = container.querySelector('th[data-kind="copier"]')!;
    expect(head.querySelector("[data-unprobed]")!.textContent).toBe("not probed");
    expect(head.textContent).not.toMatch(/score/);
    expect(screen.getAllByTitle(/^Not probed this round/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/not probed this round$/).length).toBeGreaterThan(0); // sr text per cell
    expect(screen.getByRole("list", { name: "Legend" }).textContent).toMatch(/not probed/);
  });
});
