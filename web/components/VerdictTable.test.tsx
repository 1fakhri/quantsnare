// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { VerdictRow } from "@/lib/board";
import { VerdictTable } from "./VerdictTable";

const NOW = Date.parse("2026-12-11T10:13:31Z");
const rows: VerdictRow[] = [
  {
    slug: "alibaba",
    p: 0.71,
    status: "flagged",
    declared: "unknown",
    agreement: { n: 6, of: 6 },
    auditedAt: "2026-12-11T07:13:31Z",
    miners: [
      { kind: "reference", hotkey: "5DDEhS4UpNtGcpQCC6Ae1uHibzeAahhX6fwHkducoP1gVTqc", p: 0.74, score: 0.743154 },
      { kind: "always_clean", hotkey: "5GHfhLeJ6cEwDrPc5Fu7JSAoF23xjeuLgdVfPUwVQFMrop1e", p: 0.05, score: 0 },
    ],
  },
  { slug: "nebius/fp4", p: 0.4084, status: "uncertain", declared: "fp4", agreement: { n: 6, of: 6 }, auditedAt: "2026-12-11T07:13:31Z", miners: [] },
  { slug: "parasail/fp8", p: 0.0659, status: "clean", declared: "fp8", agreement: null, auditedAt: null, miners: [] },
];

describe("VerdictTable", () => {
  it("is a real table; every status chip carries an icon and a text label", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58="5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm" nowMs={NOW} />);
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
    render(<VerdictTable rows={rows} roundId={3} validatorSs58={null} nowMs={NOW} />);
    const row = screen.getByText("alibaba").closest("tr")!;
    expect(row.textContent).toContain("unknown");
    expect(row.textContent).toContain("6 of 6");
    const when = within(row).getByText("3 h ago");
    expect(when.closest("[title]")?.getAttribute("title")).toBe("2026-12-11 07:13 UTC");
  });

  it("expands a row into per-miner P values", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58={null} nowMs={NOW} />);
    const toggle = screen.getByRole("button", { name: /miner verdicts for alibaba/i });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const panel = document.getElementById(toggle.getAttribute("aria-controls")!)!;
    expect(panel.textContent).toContain("Reference detector");
    expect(panel.textContent).toContain("5DDEhS…Tqc");
    expect(panel.textContent).toContain("0.74");
  });

  it("links the signature line to /judge", () => {
    render(<VerdictTable rows={rows} roundId={3} validatorSs58="5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm" nowMs={NOW} />);
    const link = screen.getByRole("link", { name: /verify/i });
    expect(link.getAttribute("href")).toBe("/judge");
    expect(link.closest("p")?.textContent).toContain("Signed by validator 5DRtzz…5Qm");
  });

  it("has a composed empty state", () => {
    render(<VerdictTable rows={[]} roundId={null} validatorSs58={null} nowMs={NOW} />);
    expect(screen.getByText(/No verdicts yet/)).toBeTruthy();
  });
});
