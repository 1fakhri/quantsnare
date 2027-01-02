// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "@/lib/fixtures/index.json";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import verdictsFixture from "@/lib/fixtures/verdicts-latest.json";
import { FeedUnavailableError } from "@/lib/data";
import { LAST_HERO_KEY } from "@/components/LastHero";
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
    expect(screen.getByText("LOCAL CHAIN")).toBeTruthy();
    expect(container.textContent).toContain("qwen/qwen3.8-27b · 20 endpoints per round · local chain netuid 2");
    // M3: a fraction for small n, in round 1; $ per verdict at 2 significant digits, exact in the footnote
    expect(screen.getByTestId("hero-fraction").textContent).toBe("9/10");
    expect(container.textContent).toContain("planted faults caught");
    expect(screen.getByText("$0.0061")).toBeTruthy();
    expect(container.textContent).toContain("= $0.006129");
    expect(container.textContent).toContain("4 known-clean controls (1 unavailable)");
    // B1: round 1's signed list is empty, so the copy button says so and isn't the primary
    expect(screen.getByTestId("hero-buyer-list").textContent).toBe(
      "Buyer list, round 1: empty. No real provider flagged among the 4 checked.",
    );
    const copy = screen.getByRole("button", { name: "Ignore list is empty: no real provider flagged in round 1" });
    expect(copy.className).not.toContain("bg-accent");
    expect(screen.getByText("OpenRouter request · provider (empty list)")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Verify it yourself →" }).className).toContain("bg-accent");
    // C8: the 4/8 sections' left column sticks; the real-provider one carries a mini table of contents
    const toc = screen.getByRole("navigation", { name: "Below the fold" });
    expect([...toc.querySelectorAll("a")].map((a) => a.getAttribute("href"))).toEqual(["#verdicts", "#known-truth", "#how", "#incentive"]);
    expect(toc.closest("[data-sticky]")!.className).toContain("lg:sticky");
    expect(screen.getByTestId("list-note").textContent).toContain("Closest call: alibaba P = 0.55 (uncertain; lists add ≥ 0.6)");
    expect(screen.queryByText(/New here\?/)).toBeNull();
    // B2: the fp4 control is named, computed from the plan
    expect(screen.getByTestId("control-notice").textContent).toBe(
      "Round 1 drew nebius/fp4 (fp4) as a control. That contradicts the known-truth check below; controls are fp16/fp8 only from the next round. Its false-accusation figure counts those as clean.",
    );
    // production never wears the FIXTURE badge
    expect(screen.queryByText("FIXTURE · synthetic data")).toBeNull();
    expect(screen.getByText(/^ep-04: darkbloom\/fp4/).closest("li")).toBeTruthy();
    expect(screen.getByRole("table", { name: /real provider/i }).textContent).toContain("nebius/fp4");
    // known-truth check from the same round: nebius/fp4 is uncertain, so "not flagged ✗"
    expect(container.textContent).toMatch(/nebius\/fp4 declares fp4.*audited against "BF16".*reference cerebras\/fp16.*not flagged/);
    expect(container.textContent).toContain("Built with Claude Code");
    // the repo is private until submission: the footer shows it STAGED, never a link that 404s
    expect(document.querySelector('footer a[href*="github.com/1fakhri/quantsnare"]')).not.toBeNull();
    expect(document.querySelector("footer")!.textContent).not.toMatch(/STAGED/);
    // M-1: the validator's store origin is never published in a page
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
  });

  it("fixtures are unreachable in production: ?fixture= is ignored and the Blob feed is read", async () => {
    vi.stubEnv("NODE_ENV", "production");
    serve({ "index.json": indexFixture, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture });
    const { container } = await renderHome("empty");
    expect(fetchMock).toHaveBeenCalled();
    expect(container.textContent).not.toContain("No verdicts yet");
    expect(screen.getByTestId("hero-fraction").textContent).toBe("9/10");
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
    expect(screen.queryByText("LOCAL CHAIN")).toBeNull();
    expect(container.textContent).toContain("testnet netuid");
    expect(screen.getByTestId("hero-pooled").textContent).toMatch(/^Over 3 testnet rounds: \d+\/\d+ caught at/);
    expect(container.textContent).toContain('"darkbloom/fp4"');
    // a non-empty list: Copy is the one primary, Verify a ghost
    expect(screen.getByRole("button", { name: "Copy OpenRouter ignore list" }).className).toContain("bg-accent");
    expect(screen.getByRole("link", { name: "Verify it yourself →" }).className).not.toContain("bg-accent");
    expect(screen.getByTestId("hero-buyer-list").textContent).toContain("ignore darkbloom/fp4");
    // every fixture render says it is synthetic
    expect(screen.getByText("FIXTURE · synthetic data")).toBeTruthy();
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
    // M14: the pill names the round on screen; the paused one gets its own chip and an inline note
    expect(document.body.textContent).toContain("Round 4 paused before reveal. Showing round 3.");
    expect(document.body.textContent).not.toContain("did not complete");
    expect(screen.getByText("LOCAL CHAIN")).toBeTruthy();
  });

  it("local chain: the badge is always shown", async () => {
    await renderState("local");
    expect(screen.getByText("LOCAL CHAIN")).toBeTruthy();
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

  it("failed for a known reason: the note says why in a few words, never the raw string", async () => {
    const { container } = await renderState("failed-reasons");
    expect(container.textContent).toContain("Round 8 did not complete: it ran out of time to seal verdicts. Showing round 3.");
    expect(document.documentElement.outerHTML).not.toMatch(/too_late_to_seal|disk_full/);
  });

  it("no planted endpoint available: the hero falls back and says that, not that no verdict opened", async () => {
    const { container } = await renderState("no-plants");
    expect(container.textContent).toContain("No planted endpoint was available in round 4; these figures are from round 3.");
    expect(container.textContent).not.toMatch(/opened no valid verdicts/);
    expect(screen.queryByTestId("verdicts-from")).toBeNull(); // the signed list is round 4's own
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
    // the real-provider table keeps round 3's full rows, captioned
    expect(screen.getByTestId("verdicts-from").textContent).toContain("From round 3");
    const firstRow = screen.getByRole("table", { name: /real provider/i }).querySelector("tbody tr")!;
    expect(firstRow.textContent).toMatch(/of 9 agree/);
  });

  it("no declared-fp4 target in the last 5 testnet rounds: the known-truth empty state", async () => {
    const { container } = await renderState("no-fp4");
    expect(container.textContent).toContain("No declared-fp4 endpoint was sampled in the last 5 testnet rounds");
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

  it("error.tsx (M15): no stray bar; Verify is the primary, Retry a ghost; the static rail and footer stay", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    localStorage.removeItem(LAST_HERO_KEY);
    const { container } = render(<FeedError error={new Error("x")} retry={() => {}} />);
    expect(container.textContent).not.toContain("—");
    expect(screen.getByRole("link", { name: "Verify it yourself →" }).className).toContain("bg-accent");
    expect(screen.getByRole("button", { name: /retry/i }).className).not.toContain("bg-accent");
    expect(screen.getByTestId("no-cached-hero").textContent).toContain("No cached round");
    expect(screen.getByRole("heading", { name: "How it works" })).toBeTruthy();
    expect(container.querySelector("footer")).toBeTruthy();
  });

  it("error.tsx (M15): shows the last hero this browser saw, labelled as a cached copy", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    localStorage.setItem(
      LAST_HERO_KEY,
      JSON.stringify({ roundId: 1, caught: 9, nPlants: 10, falseAccusationPct: 0, savedAtMs: Date.now() - 3 * 3600_000, fixture: false }),
    );
    render(<FeedError error={new Error("x")} retry={() => {}} />);
    const cached = screen.getByTestId("cached-hero");
    expect(cached.textContent).toContain("9/10");
    expect(cached.textContent).toContain("planted faults caught in round 1 at 0% false accusations");
    expect(cached.textContent).toMatch(/cached in this browser.*3 h ago/i);
    expect(screen.getByRole("link", { name: /in round 1/ }).getAttribute("href")).toBe("/rounds/1");
    localStorage.removeItem(LAST_HERO_KEY);
  });

  it("loading.tsx: skeletons shaped like the hero, the 20-tile strip and table rows", () => {
    const { container } = render(<Loading />);
    expect(screen.getByRole("status").textContent).toContain("Loading");
    // the static parts render; only the data is skeletoned
    expect(screen.getByRole("link", { name: /quantsnare/i })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Which endpoints are really serving Qwen3.8-27B?");
    expect(container.querySelectorAll("[data-skeleton='tile']")).toHaveLength(20);
    expect(container.querySelectorAll("[data-skeleton='row']").length).toBeGreaterThanOrEqual(4);
  });
});

describe("Home: figures count the current chain's rounds only", () => {
  const ids = [4, 3, 2, 1];
  const headline = { caught_pct: 90, false_accusation_pct: 0, n_plants: 10, n_controls: 4 };
  const serveRounds = (network: string, netuid: number, chainOf: (id: number) => [string, number]) =>
    serve({
      "index.json": {
        ...indexFixture,
        status: "running",
        network,
        netuid,
        rounds: ids.map((id) => ({ ...indexFixture.rounds[0], id, headline })),
      },
      ...Object.fromEntries(
        ids.map((id) => {
          const [n, uid] = chainOf(id);
          return [`rounds/${id}.json`, { ...roundFixture, id, network: n, netuid: uid, plan: { ...roundFixture.plan, round_id: id } }];
        }),
      ),
    });
  const renderLive = async () => {
    vi.stubEnv("NODE_ENV", "production");
    return renderHome();
  };

  it("mixed: testnet pooled, local history on a second line", async () => {
    serveRounds("test", 803, (id) => (id < 4 ? ["ws://chain:9944", 2] : ["test", 803]));
    await renderLive();
    expect(screen.getByTestId("hero-pooled").textContent).toMatch(/^Over 1 testnet round: 9\/10 caught/);
    expect(screen.getByTestId("hero-history").textContent).toMatch(/^Plus 3 scored local-chain rounds: 27\/30 caught/);
  });

  it("testnet only: one pooled line, no history", async () => {
    serveRounds("test", 803, () => ["test", 803]);
    await renderLive();
    expect(screen.getByTestId("hero-pooled").textContent).toMatch(/^Over 4 testnet rounds: 36\/40 caught/);
    expect(screen.queryByTestId("hero-history")).toBeNull();
  });

  it("local only: called local-chain rounds, no history line", async () => {
    serveRounds("ws://chain:9944", 2, () => ["ws://chain:9944", 2]);
    await renderLive();
    expect(screen.getByTestId("hero-pooled").textContent).toMatch(/^Over 4 local-chain rounds: 36\/40 caught/);
    expect(screen.queryByTestId("hero-history")).toBeNull();
  });
});

describe("Home: the incentive card and the local history's footnote", () => {
  const ids = [4, 3, 2, 1];
  const headline = { caught_pct: 90, false_accusation_pct: 0, n_plants: 10, n_controls: 4 };
  /** Rounds 1-2 local (round 2 opened nothing), 3-4 testnet with `testnet` as their incentive. */
  const serveZero = (testnet: number[]) =>
    serve({
      "index.json": {
        ...indexFixture,
        status: "running",
        network: "test",
        netuid: 803,
        rounds: ids.map((id) => ({ ...indexFixture.rounds[0], id, headline: id === 2 ? null : headline })),
        incentive: { reference: [1, ...testnet].map((id) => ({ round_id: id, value: id === 1 ? 0.4 : 0 })) },
      },
      ...Object.fromEntries(
        ids.map((id) => [
          `rounds/${id}.json`,
          { ...roundFixture, id, network: id < 3 ? "ws://chain:9944" : "test", netuid: id < 3 ? 2 : 803, plan: { ...roundFixture.plan, round_id: id } },
        ]),
      ),
    });

  it("testnet recorded all zero: says so for that round, not 'no incentive recorded'", async () => {
    vi.stubEnv("NODE_ENV", "production");
    serveZero([3, 4]);
    const { container } = await renderHome();
    expect(screen.getByTestId("incentive-zero").textContent).toContain("Recorded as of round 4: 0.0%");
    expect(container.textContent).not.toContain("No incentive recorded yet");
    expect(screen.getByTestId("hero-history").textContent).toBe(
      "Plus 1 scored local-chain round: 9/10 caught at 0% false accusations (round 2 had no valid verdicts).",
    );
  });

  it("no testnet point at all: nothing recorded, the local share is not shown as testnet's", async () => {
    vi.stubEnv("NODE_ENV", "production");
    serveZero([]);
    const { container } = await renderHome();
    expect(container.textContent).toContain("No incentive recorded yet");
    expect(screen.queryByTestId("incentive-zero")).toBeNull();
  });
});
