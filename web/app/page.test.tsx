// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "@/lib/fixtures/index.json";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import verdictsFixture from "@/lib/fixtures/verdicts-latest.json";
import { FeedUnavailableError } from "@/lib/data";
import FeedError from "./error";
import Loading from "./loading";
import Home from "./page";

// whole-page / 20 x 11 matrix renders in jsdom take seconds under a fully parallel run (this file only)
vi.setConfig({ testTimeout: 20_000 });

const BASE = "https://store.public.blob.vercel-storage.com";
let fetchMock: ReturnType<typeof vi.fn>;

function serve(docs: Record<string, unknown>) {
  fetchMock = vi.fn(async (url: string) => {
    const path = String(url).slice(BASE.length + 1);
    return path in docs
      ? new Response(JSON.stringify(docs[path]), { status: 200 })
      : new Response("not found", { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
}

async function renderHome(fixture?: string) {
  const ui = await Home({ params: Promise.resolve({}), searchParams: Promise.resolve(fixture ? { fixture } : {}) });
  return render(ui);
}

/** Renders a dev fixture state through the page's own ?fixture= path. */
async function renderState(name: string) {
  vi.stubEnv("NODE_ENV", "development");
  return renderHome(name);
}

beforeEach(() => {
  vi.stubEnv("BLOB_BASE_URL", BASE);
  vi.stubEnv("QS_FIXTURES", "");
  vi.spyOn(console, "warn").mockImplementation(() => {});
  serve({});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("Home: live data path", () => {
  it("empty state when getScoreboard() returns null (no index.json)", async () => {
    vi.stubEnv("NODE_ENV", "production");
    const { container } = await renderHome();
    expect(screen.getByText("No verdicts yet")).toBeTruthy();
    expect(container.textContent).toContain("Waiting for the first round");
    expect(screen.getAllByRole("link", { name: /verify/i })[0].getAttribute("href")).toBe("/judge");
  });

  it("renders the live round-1 documents: hero, strip, signed table, LOCAL CHAIN badge", async () => {
    vi.stubEnv("NODE_ENV", "production");
    serve({ "index.json": indexFixture, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture });
    const { container } = await renderHome();
    expect(screen.getByText("LOCAL CHAIN · testnet pending")).toBeTruthy();
    expect(container.textContent).toContain("qwen/qwen3.8-27b · 20 endpoints per round · local chain netuid 2");
    expect(screen.getByText("90%")).toBeTruthy();
    expect(screen.getByText("$0.006129")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Copy OpenRouter ignore list/ })).toBeTruthy();
    expect(screen.getByText(/^ep-04: darkbloom\/fp4/).closest("li")).toBeTruthy();
    expect(screen.getByRole("table", { name: /real provider/i }).textContent).toContain("nebius/fp4");
    // known-truth check from the same round: nebius/fp4 is uncertain, so "not flagged ✗"
    expect(container.textContent).toMatch(/nebius\/fp4 declares fp4.*audited against "BF16".*reference cerebras\/fp16.*not flagged/);
    expect(container.textContent).toContain("Built with Claude Code");
    expect(screen.getByRole("link", { name: /github/i }).getAttribute("href")).toBe("https://github.com/1fakhri/quantsnare");
    // M-1: the validator's store origin is never published in a page
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
  });

  it("fixtures are unreachable in production: ?fixture= is ignored and the Blob feed is read", async () => {
    vi.stubEnv("NODE_ENV", "production");
    serve({ "index.json": indexFixture, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture });
    const { container } = await renderHome("empty");
    expect(fetchMock).toHaveBeenCalled();
    expect(container.textContent).not.toContain("No verdicts yet");
    expect(screen.getByText("90%")).toBeTruthy();
  });

  it("fixtures stay unreachable on Vercel even with QS_FIXTURES=1", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("QS_FIXTURES", "1");
    vi.stubEnv("VERCEL", "1");
    serve({ "index.json": indexFixture, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture });
    const { container } = await renderHome("empty");
    expect(container.textContent).not.toContain("No verdicts yet");
  });
});

describe("Home: every state (dev fixtures)", () => {
  it("revealed (testnet): pooled line, no LOCAL CHAIN badge, ignore list with the flagged endpoint", async () => {
    const { container } = await renderState("revealed");
    expect(screen.queryByText("LOCAL CHAIN · testnet pending")).toBeNull();
    expect(container.textContent).toContain("testnet netuid");
    expect(container.textContent).toMatch(/over 3 rounds/);
    expect(container.textContent).toContain('"darkbloom/fp4"');
    expect(container.textContent).toMatch(/darkbloom\/fp4 declares fp4.*→ flagged ✓/);
    expect(container.textContent).toContain("Incentive by round");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("links the round view: the round clock, the hero's round line and each last-audited cell", async () => {
    await renderState("revealed");
    const toRound3 = screen.getAllByRole("link").filter((a) => a.getAttribute("href") === "/rounds/3");
    expect(toRound3.map((a) => a.getAttribute("data-link"))).toEqual(
      expect.arrayContaining(["clock", "hero", "audited"]),
    );
    const table = screen.getByRole("table", { name: /real provider/i });
    const audited = table.querySelectorAll('a[data-link="audited"]');
    expect(audited.length).toBe(table.querySelectorAll("tbody th[scope=row]").length);
  });

  it("paused_credit: the banner text", async () => {
    await renderState("paused");
    expect(screen.getByRole("status").textContent).toContain("Rounds are paused: the audit credit ran out.");
    expect(document.body.textContent).toContain("Round 4 · paused (audit credit)");
    expect(document.body.textContent).not.toContain("did not complete");
    expect(screen.getByText("LOCAL CHAIN · testnet pending")).toBeTruthy();
  });

  it("local chain: the badge is always shown", async () => {
    await renderState("local");
    expect(screen.getByText("LOCAL CHAIN · testnet pending")).toBeTruthy();
  });

  it("sealed in-progress round: sealed tiles and the round clock", async () => {
    const { container } = await renderState("sealed");
    expect(container.textContent).toMatch(/Round 4 · verdicts sealed/);
    expect(screen.getAllByText("sealed").length).toBeGreaterThanOrEqual(20);
    // the hero still shows the latest revealed round
    expect(container.textContent).toContain("caught");
  });

  it("failed newest round: the latest revealed round with a note", async () => {
    const { container } = await renderState("failed");
    expect(container.textContent).toContain("Round 4 did not complete");
    expect(screen.getByText(/^ep-04: /).closest("li")).toBeTruthy();
  });

  it("stale: a sealed round past its reveal + 15 min, and an old index", async () => {
    const { container } = await renderState("stale");
    expect(container.textContent).toContain("Round 4 didn't reveal: the validator may be offline");
    expect(container.textContent).not.toMatch(/reveals in/);
    expect(container.textContent).toMatch(/data may be stale/i);
  });

  it("no_valid_verdicts: the hero falls back to the last valid round and says so", async () => {
    const { container } = await renderState("no-valid");
    expect(container.textContent).toContain("Round 4 opened no valid verdicts");
    expect(container.textContent).not.toMatch(/\b0% caught/);
  });

  it("no declared-fp4 target in the last 5 rounds: the known-truth empty state", async () => {
    const { container } = await renderState("no-fp4");
    expect(container.textContent).toContain("No declared-fp4 endpoint was sampled in the last 5 rounds");
  });

  it("empty fixture: the no-data state", async () => {
    await renderState("empty");
    expect(screen.getByText("No verdicts yet")).toBeTruthy();
  });

  it("error fixture: the feed error reaches the error boundary", async () => {
    vi.stubEnv("NODE_ENV", "development");
    await expect(Home({ params: Promise.resolve({}), searchParams: Promise.resolve({ fixture: "error" }) })).rejects.toBeInstanceOf(
      FeedUnavailableError,
    );
  });
});

describe("error and loading boundaries", () => {
  it("error.tsx: styled banner with a working Retry, page chrome kept", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const retry = vi.fn();
    render(<FeedError error={new Error("x")} retry={retry} />);
    expect(screen.getByRole("alert").textContent).toContain("Couldn't reach the round feed.");
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(retry).toHaveBeenCalledOnce();
    expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
  });

  it("loading.tsx: skeletons shaped like the hero, the 20-tile strip and table rows", () => {
    const { container } = render(<Loading />);
    expect(screen.getByRole("status").textContent).toContain("Loading");
    expect(container.querySelectorAll("[data-skeleton='tile']")).toHaveLength(20);
    expect(container.querySelectorAll("[data-skeleton='row']").length).toBeGreaterThanOrEqual(4);
  });
});
