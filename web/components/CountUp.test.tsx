// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { describe, expect, it } from "vitest";
import { CountUp } from "./CountUp";

describe("CountUp", () => {
  it("an old reveal never counts up: no 90% -> 0% flash", async () => {
    render(<CountUp value={90} revealedAtMs={Date.now() - 4 * 3600_000} />);
    await new Promise((r) => setTimeout(r, 150)); // mid-way through a 600 ms count-up
    expect(screen.getByText("90%")).toBeTruthy();
  });

  it("a fresh reveal counts up (motion allowed)", async () => {
    localStorage.clear();
    const { container } = render(<CountUp value={90} revealedAtMs={Date.now() - 60_000} />);
    await new Promise((r) => setTimeout(r, 150));
    expect(container.textContent).not.toBe("90%");
  });
  it("without a reveal time it never animates", () => {
    render(<CountUp value={90} revealedAtMs={null} />);
    expect(screen.getByText("90%")).toBeTruthy();
  });

  it("under StrictMode (effects run twice in dev) it still finishes on the final value", async () => {
    localStorage.clear();
    const { container } = render(
      <StrictMode>
        <CountUp value={90} revealedAtMs={Date.now() - 60_000} />
      </StrictMode>,
    );
    await new Promise((r) => setTimeout(r, 900));
    expect(container.textContent).toBe("90%");
  });
});
