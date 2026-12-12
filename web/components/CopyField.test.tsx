// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CopyField } from "./CopyField";

describe("CopyField: nothing is clipped without a cue (UI gate 1, M13)", () => {
  it("a one-liner wraps (pre-wrap, overflow-wrap anywhere) instead of running off the edge", () => {
    render(<CopyField label="One" value={`curl -s https://quantsnare.vercel.app/data/rounds/1.json?${"x".repeat(200)}`} />);
    const pre = screen.getByLabelText("One");
    expect(pre.className).toContain("whitespace-pre-wrap");
    expect(pre.className).toContain("[overflow-wrap:anywhere]");
    expect(pre.getAttribute("style")).toBeNull(); // full height
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("a snippet over 16 lines shows 12 with a 'Show all N lines' expander; the copy is always the whole value", () => {
    const value = Array.from({ length: 20 }, (_, i) => `line ${i + 1}`).join("\n");
    render(<CopyField label="Long" value={value} />);
    const pre = screen.getByLabelText("Long");
    expect(pre.getAttribute("style")).toContain("max-height");
    expect(pre.textContent).toBe(value);
    const more = screen.getByRole("button", { name: "Show all 20 lines" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(screen.getByRole("button", { name: "Show fewer lines" }).getAttribute("aria-expanded")).toBe("true");
    expect(pre.getAttribute("style") ?? "").not.toContain("max-height");
  });

  it("a long button label may wrap to two lines below sm instead of overflowing", () => {
    render(<CopyField label="L" value="{}" buttonLabel="Ignore list is empty: no real provider flagged in round 1" />);
    const button = screen.getByRole("button", { name: "Ignore list is empty: no real provider flagged in round 1" });
    expect(button.className).toContain("max-sm:h-auto");
  });
});

describe("CopyField: disabled with a reason (UI gate 1 minor: an empty /judge copies nothing dead)", () => {
  it("the button is disabled and names why; the value is dimmed", () => {
    render(<CopyField primary label="Recompute a round's plan hash" value="curl …/rounds/1.json" buttonLabel="Copy verify command" disabled="Available after the first reveal" />);
    const button = screen.getByRole("button", { name: "Available after the first reveal" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Copy verify command" })).toBeNull();
    expect(screen.getByLabelText("Recompute a round's plan hash", { selector: "pre" }).className).toContain("text-fg-3");
  });
});
