// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "@/lib/fixtures/index.json";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import verdictsFixture from "@/lib/fixtures/verdicts-latest.json";
import RoundPage, { generateMetadata, generateStaticParams } from "./page";

// whole-page / 20 x 11 matrix renders in jsdom take seconds under a fully parallel run (this file only)
vi.setConfig({ testTimeout: 20_000 });

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_HTTP_ERROR_FALLBACK;404");
  },
}));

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

const LIVE = { "index.json": indexFixture, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture };

async function renderRound(id: string, fixture?: string) {
  const ui = await RoundPage({
    params: Promise.resolve({ id }),
    searchParams: Promise.resolve(fixture ? { fixture } : {}),
  } as never);
  return render(ui);
}

/** A dev fixture state through the page's own ?fixture= path. */
async function renderState(id: string, name: string) {
  vi.stubEnv("NODE_ENV", "development");
  return renderRound(id, name);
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

describe("/rounds/[id]: live data path", () => {
  it("revealed: header, timeline, the primary Verify action, matrix and cost panel", async () => {
    serve(LIVE);
    const { container } = await renderRound("1");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Round 1");
    expect(document.querySelector("header")!.textContent).toContain("LOCAL CHAIN");
    expect(screen.getByRole("button", { name: "Verify plan hash" })).toBeTruthy();
    // M1 + C2: round 1's document carries no miner weights, so the last step is an inference, said as one
    const timeline = screen.getByRole("list", { name: /round timeline/i }).textContent;
    expect(timeline).toMatch(/Committed.*block 16505.*Probing.*Sealed.*Revealed.*Weights computed/);
    expect(timeline).not.toContain("Weights set");
    expect(screen.getByRole("table", { name: /round 1/i })).toBeTruthy();
    const cost = screen.getByRole("region", { name: "Round cost" });
    expect(cost.textContent).toContain("$0.0245");
    expect(cost.textContent).toContain("$0.0061");
    expect(cost.textContent).toContain("= $0.006129");
    expect(cost.textContent).toContain("real-provider endpoints checked (1 unavailable)");
    // M3 + counts: the lede is a fraction and says what was unavailable
    const lede = screen.getByRole("heading", { level: 1 }).closest("header")!.textContent;
    expect(lede).toMatch(/real targets \(1 unavailable\), 5 known-clean controls \(1 unavailable\)/);
    expect(lede).toContain("caught 9/10 plants at 0% false accusations");
    // B2: the fp4 control, computed from the plan, links the scoreboard's known-truth check
    const notice = screen.getByTestId("control-notice");
    expect(notice.textContent).toContain("Round 1 drew nebius/fp4 (fp4) as a control.");
    expect(within(notice).getByRole("link", { name: "on the scoreboard" }).getAttribute("href")).toBe("/#known-truth");
    // M12 + C5: a local round's CLI is read-only; the one copy action is the runnable curl check
    expect(document.querySelector("[data-readonly-command]")!.textContent).toContain("quantsnare verify --round '1'");
    const copyVerify = screen.getByRole("button", { name: "Copy verify command" });
    expect(copyVerify.closest("div.rounded-panel")!.textContent).toContain("curl -s https://quantsnare.vercel.app/data/rounds/1.json");
    expect(screen.queryByText("FIXTURE · synthetic data")).toBeNull();
    expect(container.textContent).toContain("Built with Claude Code");
    // one index read and one round read, nothing else
    expect(urls().sort()).toEqual(["index.json", "rounds/1.json"]);
    // M-1: the validator's store origin is never published in a page
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
  });

  it("non-integer ids are a 404 with no read at all", async () => {
    serve(LIVE);
    for (const id of ["abc", "1.5", "-1", "01x", "1e3"]) {
      await expect(renderRound(id)).rejects.toThrow(/404/);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("an unknown id renders the not-found state from the cached index only (no round read)", async () => {
    serve(LIVE);
    await renderRound("99");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/No round 99/);
    expect(screen.getByRole("link", { name: /latest revealed round 1/i }).getAttribute("href")).toBe("/rounds/1");
    expect(screen.getByRole("link", { name: /scoreboard/i }).getAttribute("href")).toBe("/");
    expect(urls()).toEqual(["index.json"]);
  });

  it("fixtures are unreachable in production: ?fixture= is ignored and the Blob feed is read", async () => {
    serve(LIVE);
    await renderRound("1", "sealed");
    expect(fetchMock).toHaveBeenCalled();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Round 1");
    expect(screen.getByRole("button", { name: "Verify plan hash" }).hasAttribute("disabled")).toBe(false);
  });

  it("fixtures stay unreachable on Vercel even with QS_FIXTURES=1", async () => {
    vi.stubEnv("QS_FIXTURES", "1");
    vi.stubEnv("VERCEL", "1");
    serve(LIVE);
    await renderRound("4", "sealed");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/No round 4/);
  });
});

describe("/rounds/[id]: the chain comes from the round document, not the index", () => {
  const testnetIndex = { ...indexFixture, status: "running", network: "test", netuid: 803 };

  it("a local-chain round read while the subnet is on testnet keeps its local label and netuid", async () => {
    serve({ ...LIVE, "index.json": testnetIndex });
    const { container } = await renderRound("1");
    expect(document.querySelector("header")!.textContent).toContain("LOCAL CHAIN");
    expect(document.querySelector("[data-readonly-command]")!.textContent).toContain("can't be checked against a public chain");
    expect(screen.queryByRole("button", { name: "Copy CLI command" })).toBeNull();
    expect(screen.queryByRole("link", { name: /taostats/i })).toBeNull();
    expect(container.textContent).toContain("local chain netuid 2");
    expect(container.textContent).not.toContain("netuid 803");
  });

  it("a testnet round gets the copyable QS_NETWORK='test' command and the block link", async () => {
    serve({ ...LIVE, "index.json": testnetIndex, "rounds/1.json": { ...roundFixture, network: "test", netuid: 803 } });
    const { container } = await renderRound("1");
    expect(document.querySelector("header")!.textContent).not.toContain("LOCAL CHAIN");
    expect(document.querySelector("[data-readonly-command]")).toBeNull();
    expect(screen.getByLabelText("Chain check · CLI", { selector: "pre" }).textContent).toMatch(/^QS_NETWORK='test' uvx /);
    expect(screen.getByRole("button", { name: "Copy CLI command" })).toBeTruthy();
    for (const a of screen.getAllByRole("link", { name: /taostats/i })) expect(a.getAttribute("href")).toBe("https://test.taostats.io/block/16505");
    expect(container.textContent).toContain("testnet netuid 803");
  });
});

describe("/rounds/[id]: every state (dev fixtures)", () => {
  it("revealed testnet round: the plan_canonical source, explorer link, withheld tag", async () => {
    await renderState("3", "revealed");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Round 3");
    expect(screen.getByText(/exact plan bytes the validator published/i)).toBeTruthy();
    expect(screen.getAllByRole("link", { name: /on taostats/i })[0].getAttribute("href")).toMatch(/^https:\/\/test\.taostats\.io\/block\/\d+$/);
    expect(screen.getAllByText("withheld family")).toHaveLength(1);
    expect(screen.getByText("FIXTURE · synthetic data")).toBeTruthy();
    // computed per round, never hard-coded to round 1: the fixture's round 3 also drew nebius/fp4
    expect(screen.getByTestId("control-notice").textContent).toContain("Round 3 drew nebius/fp4 (fp4) as a control.");
  });

  it("sealed: header, timeline and countdown; the matrix is sealed; Verify waits for the reveal", async () => {
    const { container } = await renderState("4", "sealed");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Round 4");
    expect(container.textContent).toMatch(/Round 4 · verdicts sealed/);
    expect(screen.getByRole("button", { name: "Verify plan hash" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByText(/available after reveal/i)).toBeTruthy();
    const table = screen.getByRole("table");
    expect(within(table).getAllByText("sealed").length).toBeGreaterThan(0);
    expect(screen.queryByRole("region", { name: "Round cost" })).toBeNull();
  });

  it("spend cap: the cost panel summarizes the document's spend; the unprobed miner reads 'not probed'", async () => {
    const { container } = await renderState("3", "unprobed");
    expect(screen.getByTestId("spend-summary").textContent).toBe(
      "Spend cap: 4 of 5 probe sets probed · $0.18 per set · $0.72 per round · 1 set had calls refused at its cap · 1 miner not probed (not scored)",
    );
    expect(screen.getByText("1 not probed")).toBeTruthy();
    expect(container.querySelector('th[data-kind="copier"] [data-unprobed]')!.textContent).toBe("not probed");
  });

  it("stale sealed round: the reveal is marked as missed, never pending", async () => {
    const { container } = await renderState("4", "stale");
    expect(container.textContent).toMatch(/didn.t reveal/);
    expect(screen.getByText("This round never revealed, so the plan was never published. Nothing to verify.")).toBeTruthy();
    expect(screen.queryByText(/available after reveal/i)).toBeNull();
  });

  it.each([
    ["4", "failed", /Round 4 failed/],
    ["4", "failed-reasons", /Round 4 failed/],
    ["4", "paused", /Round 4 was paused/],
    ["12", "window", /older than the 50-round window/],
    ["2", "unreadable", /Round 2 can.t be read/],
  ])("/rounds/%s?fixture=%s renders its designed state", async (id, name, title) => {
    await renderState(id, name);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(title);
    expect(screen.getByRole("link", { name: /scoreboard/i }).getAttribute("href")).toBe("/");
    expect(screen.getByRole("link", { name: /latest revealed round/i }).getAttribute("href")).toMatch(/^\/rounds\/\d+$/);
    expect(screen.getByRole("link", { name: /latest revealed round/i }).className).toContain("bg-accent");
    expect(screen.queryByRole("button", { name: "Verify plan hash" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/paused_credit/i);
  });

  it.each([
    ["4", /^The drand beacon, .* so nobody was scored\.$/, "beacon_unreachable"],
    ["5", /^The validator lost its own connection .* so nobody was scored\.$/, "validator_offline"],
    ["6", /^OpenRouter, .* so nobody was scored\.$/, "provider_unreachable"],
    ["7", /^It aborted after its plan was committed/, "disk_full"],
    ["8", /^The round ran too long .* so nobody was scored\.$/, "too_late_to_seal"],
  ])("failed-reasons, round %s: the index entry's reason reaches the notice as words, never raw", async (id, text, raw) => {
    await renderState(id, "failed-reasons");
    expect(screen.getByText(text)).toBeTruthy();
    expect(document.documentElement.outerHTML).not.toContain(raw);
  });

  it("no planted endpoint available: says that, never that no verdict opened", async () => {
    const { container } = await renderState("4", "no-plants");
    expect(container.textContent).toContain("10 planted faults (10 unavailable)");
    expect(container.textContent).toContain("No planted endpoint was available, so there was nothing to catch this round.");
    expect(container.textContent).not.toMatch(/No sealed verdict opened/);
    expect(container.textContent).not.toMatch(/The network caught/);
  });

  it("no sealed verdict opened: still says so", async () => {
    const { container } = await renderState("4", "no-valid");
    expect(container.textContent).toContain("No sealed verdict opened, so nothing was scored this round.");
  });

  it("tampered fixture: what is shown is the published plan_canonical", async () => {
    await renderState("3", "tampered");
    expect(screen.getByRole("button", { name: "Verify plan hash" })).toBeTruthy();
  });
});

describe("generateMetadata", () => {
  const meta = (id: string, fixture?: string) =>
    generateMetadata({ params: Promise.resolve({ id }), searchParams: Promise.resolve(fixture ? { fixture } : {}) } as never);

  it("noindex for not found, older than the window and unreadable; a revealed round stays indexable", async () => {
    serve(LIVE);
    expect(await meta("1")).toEqual({ title: "Round 1 · Quantsnare" });
    expect((await meta("99")).robots).toEqual({ index: false });
    vi.stubEnv("NODE_ENV", "development");
    expect((await meta("12", "window")).robots).toEqual({ index: false });
    expect((await meta("2", "unreadable")).robots).toEqual({ index: false });
    expect((await meta("4", "sealed")).robots).toBeUndefined();
  });

  it("an invalid id reads nothing (the page 404s)", async () => {
    serve(LIVE);
    expect((await meta("abc")).robots).toEqual({ index: false });
    expect(urls()).toEqual([]);
  });
});

describe("generateStaticParams", () => {
  it("prebuilds the newest revealed rounds in the index (at most 5)", async () => {
    serve(LIVE);
    expect(await generateStaticParams!()).toEqual([{ id: "1" }]);
  });

  it("is empty when the store can't be read (the build never fails on it)", async () => {
    vi.stubEnv("BLOB_BASE_URL", "");
    expect(await generateStaticParams!()).toEqual([]);
  });
});
