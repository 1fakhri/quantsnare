// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "@/lib/fixtures/index.json";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import MinersError from "./error";
import MinersLoading from "./loading";
import MinersPage from "./page";

vi.setConfig({ testTimeout: 20_000 });

const BASE = "https://store.public.blob.vercel-storage.com";
let fetchMock: ReturnType<typeof vi.fn>;
const urls = () => fetchMock.mock.calls.map((c) => String(c[0]).slice(BASE.length + 1));

function serve(docs: Record<string, unknown>) {
  fetchMock = vi.fn(async (url: string) => {
    const path = String(url).slice(BASE.length + 1);
    return path in docs
      ? new Response(JSON.stringify(docs[path]), { status: 200 })
      : new Response("not found", { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
}

const LIVE = { "index.json": indexFixture, "rounds/1.json": roundFixture };

async function renderMiners(fixture?: string) {
  const ui = await MinersPage({ searchParams: Promise.resolve(fixture ? { fixture } : {}) } as never);
  return render(ui);
}

async function renderState(name: string) {
  vi.stubEnv("NODE_ENV", "development");
  return renderMiners(name);
}

beforeEach(() => {
  vi.stubEnv("BLOB_BASE_URL", BASE);
  vi.stubEnv("QS_FIXTURES", "");
  vi.stubEnv("NODE_ENV", "production");
  vi.spyOn(console, "warn").mockImplementation(() => {});
  serve({});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("/miners: live data path (round 1 on the local chain)", () => {
  it("one round, all zero: a compact notice instead of an empty plot, the table first, the honest headline", async () => {
    serve(LIVE);
    const { container } = await renderMiners();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Incentive by miner kind");
    expect(screen.getByText("LOCAL CHAIN")).toBeTruthy();
    expect(screen.getByTestId("incentive-headline").textContent).toBe(
      "Incentive shown is from the chain as of round 1: 0 for every miner kind, because no validator weights had reached it by then.",
    );
    // the repo is private until submission: the primary never leads to a 404
    const cta = screen.getByRole("link", { name: "Run a miner" });
    expect(cta.getAttribute("href")).toBe("https://github.com/1fakhri/quantsnare#run-a-miner");
    // M7: no 300 px frame around one grey dot; a compact notice, and the table is the first block
    expect(screen.getByTestId("chart-notice").textContent).toContain(
      "Incentive from the chain is 0 for every kind as of round 1: no validator weights had reached it by then. The chart starts at the first non-zero round.",
    );
    expect(screen.queryByRole("group", { name: /incentive by round chart/i })).toBeNull();
    expect(container.querySelector("path[data-line], circle[data-dot], [data-coincident]")).toBeNull();
    const order = [...container.querySelectorAll("main h2")].map((h) => h.textContent);
    expect(order.indexOf("Miners")).toBeLessThan(order.indexOf("Incentive by round"));
    // per-miner table over the lookback; EMA and weight aren't in this older document: "—"
    const table = screen.getByRole("table", { name: /per-miner/i });
    expect(within(table).getByText(/over 1 local-chain round/i)).toBeTruthy();
    const rows = within(table).getAllByRole("row").slice(1);
    // the 5 Sybil hotkeys share one grouped row (M6)
    expect(rows).toHaveLength(roundFixture.miners.length - 4);
    expect(rows[0].textContent).toMatch(/Reference detector/);
    expect(within(rows[0]).getByRole("button", { name: /copy .*hotkey/i })).toBeTruthy();
    expect(within(rows[0]).getAllByText("—").length).toBeGreaterThanOrEqual(2);
    expect(container.textContent).toContain("Built with Claude Code");
    // index.json once, the one revealed round once: nothing else
    expect(urls().sort()).toEqual(["index.json", "rounds/1.json"]);
    // M-1: the validator's store origin is never published in a page
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
  });

  it("no index yet: the empty state, no chart, no table", async () => {
    serve({});
    await renderMiners();
    expect(screen.getByText("No incentive recorded yet")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByTestId("incentive-headline")).toBeNull();
    expect(screen.getByRole("link", { name: "Run a miner" })).toBeTruthy();
  });

  it("fixtures are unreachable in production: ?fixture= is ignored and the Blob feed is read", async () => {
    serve(LIVE);
    await renderMiners("incentive");
    expect(fetchMock).toHaveBeenCalled();
    expect(screen.queryByText(/fixture/i)).toBeNull();
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(/as of round 1:/);
  });

  it("incentive as of round 1, weights set in round 2 (the live state): headline, notice and table agree", async () => {
    const round2 = {
      ...roundFixture,
      id: 2,
      plan: { ...roundFixture.plan, round_id: 2 },
      miners: roundFixture.miners.map((m, i) => ({ ...m, ema: 0.1, weight: i === 0 ? 0.4 : 0.6 / (roundFixture.miners.length - 1) })),
    };
    const index = { ...indexFixture, rounds: [{ ...indexFixture.rounds[0], id: 2 }, ...indexFixture.rounds] };
    serve({ "index.json": index, "rounds/1.json": roundFixture, "rounds/2.json": round2 });
    await renderMiners();
    const headline = screen.getByTestId("incentive-headline").textContent!;
    expect(headline).toBe(
      "Incentive shown is from the chain as of round 1: 0 for every miner kind, because no validator weights had reached it by then. " +
        "Round 2's weights were set and show up in incentive one round later.",
    );
    const notice = screen.getByTestId("chart-notice").textContent!;
    expect(notice).toContain("Round 2's weights were set and show up in incentive one round later.");
    expect(notice).toContain("round N's weights show up in incentive one round later");
    for (const text of [headline, notice]) expect(text).not.toMatch(/aren't applied|not on-chain/);
    // the table names the same round
    const table = screen.getByRole("table", { name: /per-miner/i });
    expect(table.textContent).toMatch(/Last weight set\s*round 2/);
  });

  it("fixtures stay unreachable on Vercel even with QS_FIXTURES=1", async () => {
    vi.stubEnv("QS_FIXTURES", "1");
    vi.stubEnv("VERCEL", "1");
    serve(LIVE);
    await renderMiners("incentive");
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(/as of round 1:/);
  });
});

describe("/miners: every state (dev fixtures)", () => {
  it("20-round synthetic series: labelled fixture, headline from round 20, 10-round table with EMA and weight", async () => {
    const { container } = await renderState("incentive");
    expect(screen.getByText(/fixture · synthetic data/i)).toBeTruthy();
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(
      /^After round 20, the reference detector earns \d+\.\d% of incentive; copier, lookup and always-clean together earn \d+\.\d%; the 5 Sybil hotkeys \(one answer, split 5 ways\) together earn \d+\.\d%; external miners earn \d+\.\d%\. Round 20's weights were set and show up in incentive one round later\.$/,
    );
    expect(container.querySelectorAll("path[data-line]")).toHaveLength(6);
    // M6: the Sybil rule as numbers from the newest round, arithmetic exact on the shown values
    const rule = screen.getByTestId("sybil-rule").textContent!;
    const [, n, each, total] = /(\d+) hotkeys × (0\.\d{3}) = (0\.\d{3}): the same as one hotkey sending that answer/.exec(rule)!;
    expect((Number(n) * Number(each)).toFixed(3)).toBe(total);
    expect(rule).toMatch(/round 20/);
    // the plot comes first when there is a plot
    const order = [...container.querySelectorAll("main h2")].map((h) => h.textContent);
    expect(order.indexOf("Incentive by round")).toBeLessThan(order.indexOf("Miners"));
    const table = screen.getByRole("table", { name: /per-miner/i });
    expect(within(table).getByText(/over 10 testnet rounds/i)).toBeTruthy();
    const first = within(table).getAllByRole("row")[1];
    expect(first.textContent).toMatch(/Reference detector/);
    expect(within(first).queryAllByText("—")).toHaveLength(0);
    // round 15 didn't probe the external miner: its mean is over 9 of the 10 rounds, and says why
    const ext = within(table).getAllByRole("row").find((r) => /External/.test(r.textContent ?? ""))!;
    expect(within(ext).getByTitle("Mean over 9 of 10 rounds (1 not probed)").textContent).toBe("9/10");
  });

  it("one round with incentive: the notice lists that round's shares (1 decimal), no plot", async () => {
    await renderState("incentive-one");
    const notice = screen.getByTestId("chart-notice");
    expect(notice.textContent).toMatch(/One round recorded so far \(round \d+\)/);
    expect(within(notice).getAllByRole("listitem").length).toBeGreaterThan(1);
    for (const li of within(notice).getAllByRole("listitem")) expect(li.textContent).toMatch(/\d+\.\d%/);
    expect(screen.queryByRole("group", { name: /incentive by round chart/i })).toBeNull();
  });

  it("all-zero over several rounds: the notice, not a plot of flat lines", async () => {
    const { container } = await renderState("incentive-zero");
    expect(container.querySelectorAll("path[data-line]")).toHaveLength(0);
    expect(screen.getByTestId("chart-notice").textContent).toMatch(/Incentive from the chain is 0 for every kind in all \d+ recorded rounds \(\d+–\d+\): no validator weights had reached it by then\. The chart/);
    // every published weight is 0 (never set): the table claims no last weight
    const table = screen.getByRole("table", { name: /per-miner/i });
    for (const c of table.querySelectorAll("[data-weight]")) expect(c.textContent).toMatch(/—$/);
  });

  it("revealed rounds but no incentive recorded: the chart's empty state, the table still shows", async () => {
    await renderState("no-fp4");
    expect(screen.getByText("No incentive recorded yet")).toBeTruthy();
    expect(screen.getByRole("table", { name: /per-miner/i })).toBeTruthy();
  });

  it("stale: the one slim banner under the header", async () => {
    await renderState("stale");
    expect(screen.getByTestId("stale-banner").textContent).toMatch(/Data may be stale/);
  });

  it("paused: an honest notice", async () => {
    await renderState("paused");
    expect(screen.getByText(/Rounds are paused/)).toBeTruthy();
  });

  it("unreachable store: throws to the error boundary (ISR keeps the last good page)", async () => {
    vi.stubEnv("NODE_ENV", "development");
    await expect(renderMiners("error")).rejects.toThrow(/round feed unavailable/);
  });
});

describe("/miners: loading and error boundaries", () => {
  it("loading: skeletons shaped like the page, announced", () => {
    const { container } = render(<MinersLoading />);
    expect(screen.getByRole("status").textContent).toBe("Loading incentive…");
    expect(container.querySelector('[data-skeleton="chart"]')).toBeTruthy();
  });

  it("error: the banner with Retry and a way back, never a blank page", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const retry = vi.fn();
    render(<MinersError error={new Error("x")} retry={retry} />);
    expect(screen.getByRole("alert").textContent).toMatch(/Couldn't reach the round feed/);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(retry).toHaveBeenCalledOnce();
    expect(screen.getByRole("link", { name: "Scoreboard" }).getAttribute("href")).toBe("/");
    // static parts don't depend on the feed: they stay (UI gate 1 minor)
    expect(screen.getByRole("heading", { name: "How a miner earns" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Run a miner" }).className).toContain("bg-accent");
    // the ghost chart carries the notice, so it never reads as a broken load
    expect(screen.getByTestId("chart-error").textContent).toMatch(/Incentive didn't load/);
  });
});

describe("/miners: rounds from two chains", () => {
  const uidsShown = () => within(screen.getByRole("table", { name: /per-miner/i })).getAllByRole("row").length;
  const ids = Array.from({ length: 12 }, (_, i) => i + 1);
  const doc = (id: number, network: string, netuid: number) => ({
    ...roundFixture,
    id,
    network,
    netuid,
    plan: { ...roundFixture.plan, round_id: id },
  });
  // twelve revealed rounds: the 10-round lookback alone would miss rounds 1 and 2
  const serveRounds = (chainOf: (id: number) => [string, number]) =>
    serve({
      "index.json": {
        ...indexFixture,
        status: "running",
        network: "test",
        netuid: 803,
        rounds: [...ids].reverse().map((id) => ({ ...indexFixture.rounds[0], id })),
        incentive: { reference: ids.map((id) => ({ round_id: id, value: 0.1 + id / 100 })) },
      },
      ...Object.fromEntries(ids.map((id) => [`rounds/${id}.json`, doc(id, ...chainOf(id))])),
    });

  it("reads every plotted round's own network and marks the switch where the documents change", async () => {
    serveRounds((id) => (id < 3 ? ["ws://chain:9944", 2] : ["test", 803]));
    const { container } = await renderMiners();
    const mark = container.querySelector("[data-chain-switch]")!;
    expect(mark.getAttribute("data-round")).toBe("3");
    expect(mark.textContent).toContain("testnet (netuid 803) →");
    expect(mark.textContent).toContain("local chain");
    expect(urls()).toContain("rounds/1.json");
    // the table, its caption and the note under it count testnet rounds only
    expect(screen.getByRole("table", { name: /per-miner/i }).textContent).toContain("over 10 testnet rounds");
    expect(screen.getByTestId("local-rounds-note").textContent).toBe("Rounds 1–2 ran on a local chain and are not counted here.");
  });

  it("mixed, mostly local (the live shape): each miner once, over the testnet rounds only", async () => {
    serveRounds((id) => (id < 11 ? ["ws://chain:9944", 2] : ["test", 803]));
    await renderMiners();
    expect(screen.getByRole("table", { name: /per-miner/i }).textContent).toContain("over 2 testnet rounds");
    expect(uidsShown()).toBe(roundFixture.miners.length - 4 + 1); // header + one row per miner, Sybils folded
    expect(screen.getByTestId("local-rounds-note").textContent).toBe("Rounds 1–10 ran on a local chain and are not counted here.");
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(/^After round 12, /);
  });

  it("local only: counted as local-chain rounds, no note", async () => {
    serve(LIVE);
    await renderMiners();
    expect(screen.getByRole("table", { name: /per-miner/i }).textContent).toContain("over 1 local-chain round");
    expect(screen.queryByTestId("local-rounds-note")).toBeNull();
  });

  it("all on testnet: no marker, no note", async () => {
    serveRounds(() => ["test", 803]);
    const { container } = await renderMiners();
    expect(screen.getByRole("group", { name: /incentive by round chart/i })).toBeTruthy();
    expect(container.querySelector("[data-chain-switch]")).toBeNull();
    expect(screen.queryByTestId("local-rounds-note")).toBeNull();
    expect(screen.getByRole("table", { name: /per-miner/i }).textContent).toContain("over 10 testnet rounds");
  });
});
