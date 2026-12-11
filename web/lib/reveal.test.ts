import { describe, expect, it } from "vitest";
import { shouldFlip } from "./reveal";

const AT = Date.parse("2026-12-11T07:18:15Z");
const MIN = 60_000;

describe("reveal flip gating (the server always renders revealed faces)", () => {
  it("a fresh reveal not seen in this browser, motion allowed: reset to sealed and flip", () => {
    expect(shouldFlip({ revealedAtMs: AT, nowMs: AT + 3 * MIN, seen: false, reduce: false })).toBe(true);
  });

  it("an old reveal never flips", () => {
    expect(shouldFlip({ revealedAtMs: AT, nowMs: AT + 4 * 60 * MIN, seen: false, reduce: false })).toBe(false);
    expect(shouldFlip({ revealedAtMs: AT, nowMs: AT + 15 * MIN + 1, seen: false, reduce: false })).toBe(false);
  });

  it("seen in this browser, or reduced motion: no reset", () => {
    expect(shouldFlip({ revealedAtMs: AT, nowMs: AT + MIN, seen: true, reduce: false })).toBe(false);
    expect(shouldFlip({ revealedAtMs: AT, nowMs: AT + MIN, seen: false, reduce: true })).toBe(false);
  });

  it("no reveal time: no flip", () => {
    expect(shouldFlip({ revealedAtMs: undefined, nowMs: AT, seen: false, reduce: false })).toBe(false);
  });
});
