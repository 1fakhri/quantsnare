import { describe, expect, it } from "vitest";
import type { PublicIndex, PublicRound, Scoreboard } from "./schema";
import { ignoreListSnippet, roundPhase, statusOf } from "./status";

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

function board(verdicts: { provider_slug: string; p: number }[] | null): Scoreboard {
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
              verdicts: verdicts.map((v) => ({ ...v, status: statusOf(v.p) })),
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

  it("is an empty ignore list when nothing is flagged or there is no signed list", () => {
    expect(JSON.parse(ignoreListSnippet(board([{ provider_slug: "a", p: 0.1 }])))).toEqual({
      provider: { ignore: [] },
    });
    expect(JSON.parse(ignoreListSnippet(board(null)))).toEqual({ provider: { ignore: [] } });
  });
});

const sealedDoc = (id: number): PublicRound => ({
  id,
  network: "ws://chain:9944",
  netuid: 2,
  validator_ss58: "5V",
  started_at: "2026-12-11T00:00:00Z",
  plan_hash: "ab".repeat(32),
  plan_commit_block: 10,
  reveal_drand_round: 99,
  status: "sealed",
  labels: ["ep-01"],
  sealed_sha256: {},
});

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
  it("shows a stale sealed document below the newest index round as did-not-complete", () => {
    const idx = indexWith([{ id: 5, status: "revealed" }]);
    expect(roundPhase(3, sealedDoc(3), idx)).toBe("did_not_complete");
  });

  it("keeps a round sealed while the index lists it as sealed, or while it is the newest", () => {
    expect(roundPhase(5, sealedDoc(5), indexWith([{ id: 5, status: "sealed" }]))).toBe("sealed");
    expect(roundPhase(6, sealedDoc(6), indexWith([{ id: 5, status: "revealed" }]))).toBe("sealed");
  });

  it("reports failed index entries even though they have no document", () => {
    expect(roundPhase(4, null, indexWith([{ id: 4, status: "failed" }]))).toBe("failed");
    expect(roundPhase(9, null, indexWith([]))).toBe("missing");
  });

  it("passes revealed and paused rounds through", () => {
    const paused = { ...sealedDoc(2), status: "paused_credit" } as PublicRound;
    expect(roundPhase(2, paused, indexWith([{ id: 2, status: "paused_credit" }]))).toBe(
      "paused_credit",
    );
  });
});
