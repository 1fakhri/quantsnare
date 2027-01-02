// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RoundStateNotice } from "./RoundStateNotice";

const base = { roundId: 4, newestId: 5, latestRevealedId: 3, startedAt: null };

describe("RoundStateNotice (UI gate 1, round minors)", () => {
  it("one primary: 'Latest revealed round N →' is the accent, Scoreboard is a ghost", () => {
    render(<RoundStateNotice {...base} kind="failed" />);
    const latest = screen.getByRole("link", { name: /Latest revealed round 3/ });
    expect(latest.className).toContain("bg-accent");
    expect(screen.getByRole("link", { name: /Scoreboard/ }).className).not.toContain("bg-accent");
  });

  it("with no revealed round to offer, the Scoreboard link is the primary", () => {
    render(<RoundStateNotice {...base} latestRevealedId={null} kind="not_found" />);
    expect(screen.getByRole("link", { name: /Scoreboard/ }).className).toContain("bg-accent");
  });

  it("the motif matches the strip: 4 columns of 5, tiles at aspect 1/1.05", () => {
    const { container } = render(<RoundStateNotice {...base} kind="failed" />);
    const motif = container.querySelector("[data-testid=notice-motif]")!;
    expect(motif.className).toContain("grid-cols-4");
    expect(motif.children).toHaveLength(20);
    expect(motif.children[0].className).toContain("aspect-[1/1.05]");
  });

  it("paused: the eyebrow says 'paused · audit credit', never the raw enum", () => {
    const { container } = render(<RoundStateNotice {...base} kind="paused_credit" />);
    expect(container.textContent).toContain("paused · audit credit");
    expect(container.textContent).not.toMatch(/paused_credit/i);
  });

  const GENERIC = /It aborted after its plan was committed \(a provider, miner-set or chain error\)/;

  it.each([
    ["beacon_unreachable", "The drand beacon, which unlocks the sealed verdicts, couldn't be reached, so nobody was scored."],
    ["validator_offline", "The validator lost its own connection during the round, so nobody was scored."],
    ["provider_unreachable", "OpenRouter, which every probe goes through, couldn't be reached, so nobody was scored."],
    ["too_late_to_seal", "The round ran too long for miners to seal their verdicts in time, so nobody was scored."],
    ["too_few_scorable", "Too few planted faults or clean controls could be tested to score miners fairly, so nobody was scored."],
  ])("failed for %s: a plain sentence saying why, never the raw reason", (reason, sentence) => {
    const { container } = render(<RoundStateNotice {...base} kind="failed" failedReason={reason} />);
    expect(screen.getByText(sentence)).toBeTruthy();
    expect(container.textContent).not.toMatch(GENERIC);
    expect(container.innerHTML).not.toContain(reason);
  });

  it.each([undefined, "", "disk_full", "<b>x</b>", "constructor"])("failed for reason %j: today's text, the reason never shown", (reason) => {
    const { container } = render(<RoundStateNotice {...base} kind="failed" failedReason={reason} />);
    expect(container.textContent).toMatch(GENERIC);
    if (reason) expect(container.innerHTML).not.toContain(reason);
  });

  it("older than the window: the CLI is a read-only command, not runnable prose", () => {
    const { container } = render(<RoundStateNotice {...base} roundId={12} kind="older_than_window" />);
    const readonly = container.querySelector("[data-readonly-command]")!;
    expect(readonly.textContent).toContain("quantsnare verify --round 12");
    expect(readonly.textContent).toContain("NEEDS A MIRROR");
    expect(readonly.textContent).toContain("Needs a mirror of the validator's documents; none is published");
    expect(readonly.textContent).not.toMatch(/public repo/i);
    expect(readonly.querySelector("button")).toBeNull();
    expect(screen.getByText(/keeps the last 50 rounds/).textContent).not.toContain("quantsnare verify");
  });

  it("older than the window: honest that the CLI reads through this site too, so it needs a mirror", () => {
    render(<RoundStateNotice {...base} roundId={12} kind="older_than_window" />);
    const body = screen.getByText(/keeps the last 50 rounds/).textContent!;
    // the CLI no longer reads the store directly: never promise it can fetch this round
    expect(body).not.toMatch(/reads it directly/);
    expect(body).toMatch(/The CLI reads documents through this site too, so it can't fetch round 12 either/);
    const readonly = document.querySelector("[data-readonly-command]")!;
    expect(readonly.textContent).toContain("quantsnare verify --round 12 --base-url <mirror of the validator's documents>");
  });
});
