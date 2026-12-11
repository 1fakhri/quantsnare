import { describe, expect, it } from "vitest";
import type { PublicIndex, PublicRound, Scoreboard, VerdictStatus } from "./schema";
import { ignoreListSnippet, isLocalNetwork, roundPhase, statusOf } from "./status";

describe("statusOf", () => {
  it("uses the subnet thresholds: clean <= 0.3, flagged >= 0.6", () => {
    expect(statusOf(0.3)).toBe("clean");
    expect(statusOf(0.6)).toBe("flagged");
    expect(statusOf(0.45)).toBe("uncertain");
    expect(statusOf(0)).toBe("clean");
    expect(statusOf(1)).toBe("flagged");
    expect(statusOf(0.30001)).toBe("uncertain");
    expect(statusOf(0.59999)).toBe("uncertain");
  });
});

function board(
  verdicts: { provider_slug: string; p: number; status?: VerdictStatus }[] | null,
): Scoreboard {
  return {
    verdicts:
      verdicts === null
        ? null
        : {
            payloadJson: "{}",
            signatureHex: "00",
            validatorSs58: "5V",
            payload: {
              model: "qwen/qwen3.8-27b",
              round_id: 4,
              generated_at: "2026-12-11T00:00:00Z",
              verdicts: verdicts.map((v) => ({ ...v, status: v.status ?? statusOf(v.p) })),
            },
          },
  } as Scoreboard;
}

describe("ignoreListSnippet", () => {
  it("lists only flagged provider slugs and parses as OpenRouter provider JSON", () => {
    const snippet = ignoreListSnippet(
      board([
        { provider_slug: "deepinfra/fp4", p: 0.91 },
        { provider_slug: "together/fp8", p: 0.6 },
        { provider_slug: "alibaba", p: 0.45 },
        { provider_slug: "parasail/fp8", p: 0.07 },
      ]),
    );
    const parsed = JSON.parse(snippet);
    expect(parsed).toEqual({ provider: { ignore: ["deepinfra/fp4", "together/fp8"] } });
  });

  it("trusts the signed status, never the rounded p (0.59996 signs as uncertain, p shows 0.6)", () => {
    const snippet = ignoreListSnippet(
      board([
        { provider_slug: "edge/fp8", p: 0.6, status: "uncertain" },
        { provider_slug: "bad/fp4", p: 0.95, status: "flagged" },
      ]),
    );
    expect(JSON.parse(snippet)).toEqual({ provider: { ignore: ["bad/fp4"] } });
  });

  it("is an empty ignore list when nothing is flagged or there is no signed list", () => {
    expect(JSON.parse(ignoreListSnippet(board([{ provider_slug: "a", p: 0.1 }])))).toEqual({
      provider: { ignore: [] },
    });
    expect(JSON.parse(ignoreListSnippet(board(null)))).toEqual({ provider: { ignore: [] } });
  });
});

const revealedDoc = (id: number) => ({ id, status: "revealed" }) as unknown as PublicRound;

const indexWith = (rounds: { id: number; status: string }[]): PublicIndex =>
  ({
    status: "running",
    network: "finney",
    netuid: 2,
    headline: null,
    updated_at: "2026-12-11T00:00:00Z",
    rounds: rounds.map((r) => ({ ...r, started_at: "2026-12-11T00:00:00Z" })),
    incentive: {},
  }) as PublicIndex;

describe("roundPhase", () => {
  it("a sealed entry below the newest round did not complete; the newest sealed one is in progress", () => {
    const idx = indexWith([
      { id: 5, status: "sealed" },
      { id: 4, status: "revealed" },
      { id: 3, status: "sealed" },
    ]);
    expect(roundPhase(5, null, idx)).toBe("sealed");
    expect(roundPhase(3, null, idx)).toBe("did_not_complete");
  });

  it("reports failed and paused entries, which have no document", () => {
    const idx = indexWith([
      { id: 4, status: "failed" },
      { id: 2, status: "paused_credit" },
    ]);
    expect(roundPhase(4, null, idx)).toBe("failed");
    expect(roundPhase(2, null, idx)).toBe("paused_credit");
  });

  it("a revealed document is revealed; anything unlisted is missing", () => {
    expect(roundPhase(1, revealedDoc(1), indexWith([{ id: 1, status: "revealed" }]))).toBe("revealed");
    expect(roundPhase(9, null, indexWith([]))).toBe("missing");
    expect(roundPhase(9, null, null)).toBe("missing");
  });
});

describe("isLocalNetwork (port of store.is_local_network)", () => {
  it.each([
    ["local", true],
    ["ws://chain:9944", true],
    ["ws://127.0.0.1:9944", true],
    ["ws://localhost:9944", true],
    ["ws://0.0.0.0:9944", true],
    ["ws://host.docker.internal:9944", true],
    ["test", false],
    ["finney", false],
    ["wss://test.finney.opentensor.ai:443", false],
    ["not a url", false],
  ])("%s -> %s", (network, local) => {
    expect(isLocalNetwork(network)).toBe(local);
  });
});
