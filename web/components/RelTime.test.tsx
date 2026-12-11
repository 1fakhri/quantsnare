// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RelTime } from "./RelTime";

describe("RelTime", () => {
  const iso = new Date(Date.now() - (3 * 3600_000 + 50 * 60_000)).toISOString();

  it("server HTML carries the absolute UTC time (text and title), never a frozen relative time", () => {
    const html = renderToString(<RelTime iso={iso} />);
    expect(html).toMatch(/\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/);
    expect(html).not.toContain("ago");
  });

  it("on the client it shows the time relative to the visitor's now", () => {
    render(<RelTime iso={iso} />);
    const t = screen.getByText("3 h ago");
    expect(t.tagName).toBe("TIME");
    expect(t.getAttribute("title")).toMatch(/UTC$/);
    expect(t.getAttribute("datetime")).toBe(iso);
  });
});
