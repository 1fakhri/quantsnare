// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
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
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Verify it yourself in 60 seconds");
    expect(screen.getByRole("button", { name: "Copy verify command" })).toBeTruthy();
    const cmd = copyValue("Recompute round 1's plan hash");
    expect(cmd.split("\n")[0]).toBe("curl -s https://quantsnare.vercel.app/data/rounds/1.json | python3 -c '");
    expect(copyValue("curl + sha256 (runs now)")).toBe(cmd);
    expect(screen.getAllByText(roundFixture.plan_hash).length).toBeGreaterThan(0);
    expect(screen.getByText(/Local chain: the explorer link appears after the testnet deploy/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: /taostats/i })).toBeNull(); // no dead explorer link
    expect(copyValue("Signed API call")).toContain(`--receiver ${verdictsFixture.validator_ss58}`);
    expect(copyValue("quantsnare CLI (staged)")).toBe(`uvx quantsnare verify --round 1 --validator ${verdictsFixture.validator_ss58}`);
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
    // step 5: plain text, no link into the private repo's README
    expect(document.querySelector('main a[href*="github.com"]')).toBeNull();
    expect(screen.getByText(/The repo goes public at submission/)).toBeTruthy();
    // M-1: the documents come from the site's cache; the store origin is never published
    expect(screen.getByText(/Documents are served from the site's cache of the validator's public store./)).toBeTruthy();
    expect(screen.getByText("Proxied documents")).toBeTruthy();
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
  });

  it("zero revealed rounds: placeholders and an honest notice, no crash", async () => {
    serve({});
    await renderJudge();
    expect(screen.getByText("No round has been revealed yet.")).toBeTruthy();
    expect(copyValue("Recompute a round's plan hash")).toContain("https://quantsnare.vercel.app/data/rounds/1.json");
    expect(document.documentElement.outerHTML).not.toContain("blob.vercel-storage.com");
    expect(copyValue("Signed API call")).toContain("--receiver <validator ss58>");
    expect(screen.getByText(/HTTP\s+503\s+\{"error":"no_revealed_round"\}$/)).toBeTruthy();
    // the docs still show a real signed list as the example
    expect(screen.getByText(/200 · example/)).toBeTruthy();
  });
});
