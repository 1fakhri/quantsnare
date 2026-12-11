import { describe, expect, it } from "vitest";
import { flipPlan, serverShowsSealed } from "./reveal";

const AT = Date.parse("2026-12-11T07:18:15Z");
const MIN = 60_000;

describe("reveal flip gating", () => {
  it("the server renders revealed faces unless the reveal is under 15 min old", () => {
    expect(serverShowsSealed(AT, AT + 3 * MIN)).toBe(true);
    expect(serverShowsSealed(AT, AT + 16 * MIN)).toBe(false);
    expect(serverShowsSealed(undefined, AT)).toBe(false);
  });

  it("an old reveal never animates: static revealed faces", () => {
    expect(flipPlan({ revealedAtMs: AT, serverNowMs: AT + 4 * 60 * MIN, clientNowMs: AT + 4 * 60 * MIN, seen: false, reduce: false })).toBe("static");
  });

  it("a fresh reveal flips once per browser", () => {
    const base = { revealedAtMs: AT, serverNowMs: AT + 2 * MIN, clientNowMs: AT + 3 * MIN, reduce: false };
    expect(flipPlan({ ...base, seen: false })).toBe("animate");
    expect(flipPlan({ ...base, seen: true })).toBe("instant");
  });

  it("reduced motion swaps instantly", () => {
    expect(flipPlan({ revealedAtMs: AT, serverNowMs: AT + MIN, clientNowMs: AT + MIN, seen: false, reduce: true })).toBe("instant");
  });

  it("a cached render from inside the window, served later: the client re-checks and swaps instantly", () => {
    expect(flipPlan({ revealedAtMs: AT, serverNowMs: AT + 2 * MIN, clientNowMs: AT + 90 * MIN, seen: false, reduce: false })).toBe("instant");
  });
});
