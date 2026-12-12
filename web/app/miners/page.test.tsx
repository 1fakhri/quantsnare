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
  it("one round, all zero: dots + both notes, the honest headline, the Run a miner action and the table", async () => {
    serve(LIVE);
    const { container } = await renderMiners();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Incentive by miner kind");
    expect(screen.getByText("LOCAL CHAIN · testnet pending")).toBeTruthy();
    expect(screen.getByTestId("incentive-headline").textContent).toBe(
      "After round 1, every miner kind reads 0 incentive: validator weights aren't applied on-chain yet.",
    );
    const cta = screen.getByRole("link", { name: "Run a miner" });
    expect(cta.getAttribute("href")).toBe("https://github.com/1fakhri/quantsnare#run-a-miner");
    expect(screen.getByText(/One round recorded so far/)).toBeTruthy();
    expect(screen.getByText("Incentive 0: validator weights not yet applied.")).toBeTruthy();
    // the 5 kinds coincide at 0: one neutral marker with the count, not the colour painted last
    expect(container.querySelectorAll("circle[data-dot]")).toHaveLength(0);
    expect(container.querySelector("[data-coincident-label]")!.textContent).toBe("5 kinds · 0.0000");
    // per-miner table over the lookback; EMA and weight aren't in this older document: "—"
    const table = screen.getByRole("table", { name: /per-miner/i });
    expect(within(table).getByText(/over 1 round/i)).toBeTruthy();
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(roundFixture.miners.length);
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
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(/After round 1,/);
  });

  it("fixtures stay unreachable on Vercel even with QS_FIXTURES=1", async () => {
    vi.stubEnv("QS_FIXTURES", "1");
    vi.stubEnv("VERCEL", "1");
    serve(LIVE);
    await renderMiners("incentive");
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(/After round 1,/);
  });
});

describe("/miners: every state (dev fixtures)", () => {
  it("20-round synthetic series: labelled fixture, headline from round 20, 10-round table with EMA and weight", async () => {
    const { container } = await renderState("incentive");
    expect(screen.getByText(/fixture · synthetic data/i)).toBeTruthy();
    expect(screen.getByTestId("incentive-headline").textContent).toMatch(
      /^After round 20, the reference detector earns \d+(\.\d)?% of incentive; copier, lookup and always-clean together earn \d+(\.\d)?%; the Sybil hotkeys together earn \d+(\.\d)?%; external miners earn \d+(\.\d)?%\.$/,
    );
    expect(container.querySelectorAll("path[data-line]")).toHaveLength(6);
    const table = screen.getByRole("table", { name: /per-miner/i });
    expect(within(table).getByText(/over 10 rounds/i)).toBeTruthy();
    const first = within(table).getAllByRole("row")[1];
    expect(first.textContent).toMatch(/Reference detector/);
    expect(within(first).queryAllByText("—")).toHaveLength(0);
  });

  it("one round with incentive: dots and the single-round note, no all-zero note", async () => {
    await renderState("incentive-one");
    expect(screen.getByText(/One round recorded so far/)).toBeTruthy();
    expect(screen.queryByText(/validator weights not yet applied/)).toBeNull();
  });

  it("all-zero over several rounds: lines at 0 with the note", async () => {
    const { container } = await renderState("incentive-zero");
    expect(container.querySelectorAll("path[data-line]").length).toBeGreaterThan(0);
    expect(screen.getByText("Incentive 0: validator weights not yet applied.")).toBeTruthy();
    // every published weight is 0 (never set): the table claims no last weight
    const table = screen.getByRole("table", { name: /per-miner/i });
    for (const c of table.querySelectorAll("[data-weight]")) expect(c.textContent).toMatch(/—$/);
  });

  it("revealed rounds but no incentive recorded: the chart's empty state, the table still shows", async () => {
    await renderState("no-fp4");
    expect(screen.getByText("No incentive recorded yet")).toBeTruthy();
    expect(screen.getByRole("table", { name: /per-miner/i })).toBeTruthy();
  });

  it("stale: an honest notice", async () => {
    await renderState("stale");
    expect(screen.getByText(/No new round from the validator in over 4 h/)).toBeTruthy();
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
  });
});
