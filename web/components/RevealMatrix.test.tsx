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
    expect(table.querySelectorAll('th[scope="col"]').length).toBe(1 + round.miners.length + 1);
    expect(table.querySelectorAll('th[scope="colgroup"]').length).toBe(5); // reference, sybil, copier, lookup, always_clean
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
    expect(ep03[0].querySelector("[title]")!.getAttribute("title")).toMatch(/P = 0\.5/);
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
