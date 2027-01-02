// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "@/lib/fixtures/index.json";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import verdictsFixture from "@/lib/fixtures/verdicts-latest.json";
import { callApiExpected } from "@/lib/judgeDocs";
import { VerdictPayloadSchema } from "@/lib/schema";
import { DEMO_HOTKEY_SS58 } from "@/lib/buyerApi";
import JudgePage from "./page";

vi.setConfig({ testTimeout: 20_000 });

const BASE = "https://store.public.blob.vercel-storage.com";

function serve(docs: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const path = String(url).slice(BASE.length + 1);
      return path in docs
        ? new Response(JSON.stringify(docs[path]), { status: 200 })
        : new Response("not found", { status: 404 });
    }),
  );
}

async function renderJudge() {
  return render(await JudgePage({ searchParams: Promise.resolve({}) } as never));
}

/** Step 5's option that needs no TAO. */
const LOCAL_MINER = "On your own local chain (Docker, no TAO)";
const copyValue = (label: string) => screen.getByLabelText(label, { selector: "pre" }).textContent ?? "";

beforeEach(() => {
  vi.stubEnv("BLOB_BASE_URL", BASE);
  vi.stubEnv("QS_FIXTURES", "");
  vi.stubEnv("NODE_ENV", "production");
  vi.spyOn(console, "warn").mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("/judge", () => {
  it("live data: round 1's hash in the primary copy and the expected output, the local chain said plainly", async () => {
    serve({ "index.json": indexFixture, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture });
    await renderJudge();
    // on the local chain only three of the five checks can be run
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Verify it yourself: three checks run now");
    expect(screen.getByTestId("judge-lede").textContent).toMatch(/^The plan-hash check below takes under a minute\. Two need a public chain, and this data ran on a local one\./);
    expect(screen.getByRole("button", { name: "Copy verify command" })).toBeTruthy();
    const cmd = copyValue("Recompute round 1's plan hash");
    expect(cmd.split("\n")[0]).toBe("curl -s https://quantsnare.vercel.app/data/rounds/1.json | python3 -c '");
    expect(copyValue("curl + sha256 (runs now)")).toBe(cmd);
    expect(screen.getAllByText(roundFixture.plan_hash).length).toBeGreaterThan(0);
    expect(screen.getByText(/This subnet runs on a local chain, which has no public explorer/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: /taostats/i })).toBeNull(); // no dead explorer link
    expect(copyValue("Signed API call")).toContain(`--receiver '${verdictsFixture.validator_ss58}'`);
    // a local-chain round's chain check is read-only, labelled and never copyable
    const cli = screen.getByLabelText("quantsnare CLI (read-only)", { selector: "pre" });
    expect(cli.textContent).toContain(`quantsnare verify --round '1' --validator '${verdictsFixture.validator_ss58}'`);
    expect(cli.textContent).toContain("git+https://github.com/1fakhri/quantsnare#subdirectory=subnet");
    expect(cli.closest("[data-readonly-command]")!.querySelector("button")).toBeNull();
    expect(cli.closest("[data-readonly-command]")!.textContent).toContain("can't be checked against a public chain");
    expect(document.body.textContent).not.toMatch(/staged|testnet deploy|netuid 803/i);
    // the repo is public: the miner quickstart is a normal, copyable command
    const miner = copyValue(LOCAL_MINER);
    expect(miner).toMatch(/^git clone https:\/\/github\.com\/1fakhri\/quantsnare && cd quantsnare\/subnet\n/);
    expect(miner).toContain("scripts/localnet_bootstrap.py --miners 9");
    expect(miner).toContain("-e QS_WALLET_NAME=qs-miners");
    expect(screen.getByLabelText(LOCAL_MINER, { selector: "pre" }).closest("[data-readonly-command]")).toBeNull();
    expect(document.getElementById("run-a-miner")).toBeTruthy();
    // step badges always sit on their own line above the title
    for (const li of document.querySelectorAll("ol > li")) {
      const tag = li.querySelector("[data-state-tag]")!;
      const h3 = li.querySelector("h3")!;
      expect(tag.compareDocumentPosition(h3) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    // step 4's output also reads as a definition list (shown below md)
    expect(screen.getByTestId("expected-pairs").querySelectorAll("dt").length).toBeGreaterThan(5);
    // C8: the API docs' left column is sticky navigation
    const toc = screen.getByRole("navigation", { name: "Signed buyer API sections" });
    expect([...toc.querySelectorAll("a")].map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["Headers", "#api-headers"],
      ["Response", "#api-response"],
      ["Errors", "#api-errors"],
      ["Verify", "#api-verify"],
    ]);
    for (const id of ["api-headers", "api-response", "api-errors", "api-verify"]) expect(document.getElementById(id)).toBeTruthy();
    expect(toc.closest("[data-sticky]")!.className).toContain("lg:sticky");
    // the header links here, marked current
    expect(screen.getByRole("link", { name: "Verify in 60 s" }).getAttribute("aria-current")).toBe("page");
    // API docs: every error status, the live list served verbatim in the 200 example
    for (const status of ["400", "401", "403", "404", "413", "429", "503"]) {
      expect(screen.getAllByRole("cell", { name: status }).length).toBeGreaterThan(0);
    }
    const pres = [...document.querySelectorAll("pre")].map((p) => p.textContent ?? "");
    expect(pres.some((t) => t.includes(`"payload_json": ${JSON.stringify(verdictsFixture.payload_json)}`))).toBe(true);
    expect(screen.getAllByText(new RegExp(DEMO_HOTKEY_SS58)).length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Known limits" })).toBeTruthy();
    // the Expected blocks are the commands' real output (lib/judgeDocs.test.ts ties them to recordings)
    const preText = pres.map((t) => t.replace(/\r\n/g, "\n"));
    expect(preText.filter((t) => t === `${roundFixture.plan_hash}\nMATCH`).length).toBe(2); // hero + step 3
    const payload = VerdictPayloadSchema.parse(JSON.parse(verdictsFixture.payload_json));
    expect(preText).toContain(callApiExpected(payload, verdictsFixture.validator_ss58));
    // step 5 links the public README; nothing still speaks of a private repo
    expect(document.querySelector('main a[href="https://github.com/1fakhri/quantsnare#run-a-miner"]')).not.toBeNull();
    expect(document.body.textContent).not.toMatch(/goes public|at submission|private until/i);
    // M-1: the documents come from the site's cache; the store origin is never published
    expect(screen.getByText(/Documents are served from the site's cache of the validator's public store./)).toBeTruthy();
    expect(screen.getByText("Proxied documents")).toBeTruthy();
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
  });

  const testnetIndex = { ...indexFixture, status: "running", network: "test", netuid: 803 };
  const testnetRound = { ...roundFixture, network: "test", netuid: 803 };
  const href = (name: RegExp) => screen.getAllByRole("link", { name }).map((a) => a.getAttribute("href"));

  it("testnet: netuid 803, the taostats links and a copyable verify command; five checks run", async () => {
    serve({ "index.json": testnetIndex, "rounds/1.json": testnetRound, "verdicts/latest.json": verdictsFixture });
    await renderJudge();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Verify it yourself: five checks run now");
    expect(screen.getByText(/For hackathon judges/).textContent).toContain("testnet netuid 803");
    expect(href(/subnet on taostats|netuid 803 on taostats/)).toEqual(Array(2).fill("https://test.taostats.io/subnets/803"));
    expect(href(/block 16505 on taostats/)).toEqual(["https://test.taostats.io/block/16505"]);
    expect(copyValue("quantsnare CLI")).toMatch(/^QS_NETWORK='test' uvx /);
    expect(document.querySelector("[data-readonly-command]")).toBeNull();
    expect(document.body.textContent).not.toMatch(/staged|testnet deploy|LOCAL CHAIN/);
    // step 5 leads with joining testnet, the local chain second; full instructions in the README
    const step5 = document.getElementById("run-a-miner")!;
    expect([...step5.querySelectorAll("pre[aria-label]")].map((p) => p.getAttribute("aria-label"))).toEqual([
      "1. Install and create a wallet",
      "2. Register (spends testnet TAO)",
      "3. Start, with your server's IP as QS_PUBLIC_IP",
      LOCAL_MINER,
    ]);
    expect(step5.textContent).toContain("Join netuid 803");
    expect(step5.querySelector('a[href="https://github.com/1fakhri/quantsnare#run-a-miner"]')).not.toBeNull();
    expect(screen.getByTestId("judge-lede").textContent).toMatch(/Nothing here needs an account; only joining testnet in step 5 needs a wallet\.$/);
    // numbered from the documents: this data is all testnet, so no earlier-rounds limit
    expect(screen.queryByText("Earlier rounds")).toBeNull();
  });

  it("what it catches and what it misses: a real table above the checks, the misses included", async () => {
    serve({ "index.json": testnetIndex, "rounds/1.json": testnetRound, "verdicts/latest.json": verdictsFixture });
    await renderJudge();
    const heading = screen.getByRole("heading", { level: 2, name: "What it catches and what it misses" });
    const checks = screen.getByRole("heading", { level: 2, name: "Five checks" });
    expect(heading.compareDocumentPosition(checks) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(heading.closest("section")!.textContent).toMatch(/testnet rounds 11–21/i);
    const table = within(screen.getByRole("table", { name: /testnet rounds 11–21/i }));
    expect(table.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Endpoint", "Flagged"]);
    const row = (name: RegExp) => table.getByRole("rowheader", { name }).closest("tr")!;
    expect(table.getAllByRole("rowheader")).toHaveLength(6);
    const cell = (name: RegExp) => within(row(name)).getByRole("cell").textContent;
    expect(cell(/4-bit mixed into part of a provider's calls/)).toBe("0 of 14");
    expect(cell(/declare 4-bit/)).toBe("6 of 8");
    expect(row(/declare 4-bit/).textContent).toMatch(/Two providers/);
    expect(row(/declare 4-bit/).textContent).toMatch(/was in the data the detector was tuned on/);
    expect(cell(/declare 8-bit/)).toBe("0 of 31");
    expect(cell(/Clean controls/)).toBe("0 of 55");
  });

  it("testnet subnet, latest reveal still a local round: the subnet is live, that round's chain check is not", async () => {
    serve({ "index.json": testnetIndex, "rounds/1.json": roundFixture, "verdicts/latest.json": verdictsFixture });
    await renderJudge();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Verify it yourself: four checks run now");
    expect(href(/netuid 803 on taostats/)).toEqual(["https://test.taostats.io/subnets/803"]);
    expect(screen.queryByRole("link", { name: /block .* on taostats/i })).toBeNull();
    const cli = screen.getByLabelText("quantsnare CLI (read-only)", { selector: "pre" });
    expect(cli.textContent).not.toContain("QS_NETWORK");
    expect(document.body.textContent).toContain("commitment on netuid 2 by");
    expect(document.body.textContent).toContain("Round 1 ran on a local chain, before the subnet moved to testnet.");
  });

  it("zero revealed rounds: placeholders and an honest notice, no crash", async () => {
    serve({});
    await renderJudge();
    expect(screen.getByText("No round has been revealed yet.")).toBeTruthy();
    // no documents to read: the testnet deployment, never a local chain or a placeholder netuid
    expect(href(/netuid 803 on taostats/)).toEqual(["https://test.taostats.io/subnets/803"]);
    expect(document.body.textContent).not.toMatch(/LOCAL CHAIN|netuid N\b/);
    expect(copyValue("Recompute a round's plan hash")).toContain("https://quantsnare.vercel.app/data/rounds/1.json");
    // nothing dead to copy: the primary and the round-bound copies are disabled with the reason
    expect(screen.queryByRole("button", { name: "Copy verify command" })).toBeNull();
    const off = screen.getAllByRole("button", { name: "Available after the first reveal" });
    expect(off.length).toBeGreaterThanOrEqual(3);
    for (const b of off) expect((b as HTMLButtonElement).disabled).toBe(true);
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
    expect(copyValue("Signed API call")).toContain("--receiver <validator ss58>");
    expect(screen.getByText(/HTTP\s+503\s+\{"error":"no_revealed_round"\}$/)).toBeTruthy();
    // the docs still show a real signed list as the example
    expect(screen.getByText(/200 · example/)).toBeTruthy();
  });
});
