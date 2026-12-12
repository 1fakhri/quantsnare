// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { VerdictRow } from "@/lib/board";
import { VerdictTable } from "./VerdictTable";

const AUDITED = new Date(Date.now() - (3 * 3600_000 + 10 * 60_000)).toISOString();
const rows: VerdictRow[] = [
  {
    slug: "alibaba",
    p: 0.71,
    status: "flagged",
    declared: "unknown",
    agreement: { n: 1, of: 9 },
    auditedAt: AUDITED,
    miners: [
      { kind: "reference", hotkey: "5DDEhS4UpNtGcpQCC6Ae1uHibzeAahhX6fwHkducoP1gVTqc", p: 0.74, score: 0.743154 },
      { kind: "always_clean", hotkey: "5GHfhLeJ6cEwDrPc5Fu7JSAoF23xjeuLgdVfPUwVQFMrop1e", p: 0.05, score: 0 },
    ],
  },
  { slug: "nebius/fp4", p: 0.4084, status: "uncertain", declared: "fp4", agreement: { n: 6, of: 6 }, auditedAt: AUDITED, miners: [] },
  { slug: "parasail/fp8", p: 0.0659, status: "clean", declared: "fp8", agreement: null, auditedAt: null, miners: [] },
];

describe("VerdictTable", () => {
  it("is a real table; every status chip carries an icon and a text label", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58="5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm" />);
    const table = screen.getByRole("table");
    const body = within(table).getAllByRole("row").slice(1);
    expect(body.length).toBeGreaterThanOrEqual(3);
    for (const [label, slug] of [["Flagged", "alibaba"], ["Uncertain", "nebius/fp4"], ["Clean", "parasail/fp8"]]) {
      const row = within(table).getByText(slug).closest("tr")!;
      const chip = within(row).getByText(label).parentElement!;
      expect(chip.querySelector("svg")).not.toBeNull();
    }
  });

  it("shows declared precision, agreement and a relative last-audited time with the absolute in a tooltip", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58={null} />);
    const row = screen.getByText("alibaba").closest("tr")!;
    expect(row.textContent).toContain("unknown");
    // M2: of every miner queried (the count shown elsewhere), with the row's status word beside it
    expect(row.textContent).toContain("1 of 9 agree (flagged)");
    expect(screen.getByText("nebius/fp4").closest("tr")!.textContent).toContain("6 of 6 agree (uncertain)");
    expect(screen.getByRole("columnheader", { name: /Agreement/ }).getAttribute("title")).toMatch(/of every miner queried/);
    const when = within(row).getByText("3 h ago");
    expect(when.closest("[title]")?.getAttribute("title")).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC$/);
  });

  it("expands a row into per-miner P values", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58={null} />);
    const toggle = screen.getByRole("button", { name: "Miner verdicts for alibaba" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    // aria-controls always points at a row that exists (rendered hidden while collapsed)
    const panel = document.getElementById(toggle.getAttribute("aria-controls")!)!;
    expect(panel).not.toBeNull();
    expect(panel.hidden).toBe(true);
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    // the name stays stable; aria-expanded carries the state
    expect(toggle.getAttribute("aria-label")).toBe("Miner verdicts for alibaba");
    expect(panel.hidden).toBe(false);
    expect(panel.textContent).toContain("Reference detector");
    expect(panel.textContent).toContain("5DDEhS…Tqc");
    expect(panel.textContent).toContain("0.74");
  });

  it("detail ids never collide, even for slugs that differ only in punctuation", () => {
    const clash: VerdictRow[] = [
      { ...rows[0], slug: "a/b" },
      { ...rows[0], slug: "a.b" },
    ];
    render(<VerdictTable rows={clash} roundId={3} validatorSs58={null} />);
    const ids = screen.getAllByRole("button", { name: /Miner verdicts for/ }).map((b) => b.getAttribute("aria-controls"));
    expect(new Set(ids).size).toBe(2);
  });

  it("links the signature line to /judge", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58="5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm" />);
    const link = screen.getByRole("link", { name: /verify/i });
    expect(link.getAttribute("href")).toBe("/judge");
    expect(link.closest("p")?.textContent).toContain("Signed by validator 5DRtzz…5Qm");
  });

  it("names the round a signed list is from when it isn't the latest revealed one", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58={null} fromNote="from round 3: round 4 opened no valid verdicts" />);
    expect(screen.getByTestId("verdicts-from").textContent).toBe("from round 3: round 4 opened no valid verdicts");
  });

  it("has a composed empty state", () => {
    render(<VerdictTable rows={[]} roundId={null} validatorSs58={null} />);
    expect(screen.getByText(/No verdicts yet/)).toBeTruthy();
  });
});
