import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, describe, expect, it } from "vitest";
import { createHash } from "node:crypto";
import { canonicalJson } from "./canonical";
import round1 from "./fixtures/round-1-revealed.json";
import verdictsFixture from "./fixtures/verdicts-latest.json";
import {
  API_ERRORS,
  TS_VERIFY_SNIPPET,
  apiExampleBody,
  callApiCommand,
  callApiExpected,
  expectedPairs,
  hashCheckCommand,
  hashCheckExpected,
} from "./judgeDocs";
import { VerdictPayloadSchema } from "./schema";

/** A real run's stdout (recorded against production, round 1), without the final newline. */
const recorded = (name: string) => readFileSync(join(process.cwd(), "lib", "fixtures", name), "utf8").replace(/\r\n/g, "\n").replace(/\n$/, "");

/*
 * The TS snippet shown on /judge is executed as-is (written to a module inside web/, so it resolves
 * @polkadot/util-crypto from node_modules) against the live list the Python SDK signed.
 */
const dir = mkdtempSync(join(process.cwd(), "node_modules", ".judge-snippet-"));
afterAll(() => rmSync(dir, { recursive: true, force: true }));

async function loadSnippet() {
  const file = join(dir, "verify.mjs");
  writeFileSync(file, TS_VERIFY_SNIPPET);
  return (await import(/* @vite-ignore */ pathToFileURL(file).href)) as {
    verifyVerdicts: (body: unknown, validatorSs58: string) => Promise<boolean>;
  };
}

describe("/judge Expected blocks are what the commands print", () => {
  it("step 3 / hero: curl + sha256 prints the recomputed hash, then MATCH", () => {
    // the command's Python: json.dumps(plan, sort_keys=True, separators=(",", ":")) -> sha256 -> two prints
    const cmd = hashCheckCommand(1);
    // the site's own copy (app/data/[...path]/route.ts), never the validator's store origin
    expect(cmd.split("\n")[0]).toBe(`curl -s https://quantsnare.vercel.app/data/rounds/1.json | python3 -c '`);
    expect(cmd).not.toMatch(/blob|vercel-storage/i);
    expect(cmd).toContain(`json.dumps(d["plan"], sort_keys=True, separators=(",", ":"))`);
    expect(cmd).toContain(`print(h); print("MATCH" if h == d["plan_hash"] else "MISMATCH")`);
    // canonicalJson is that json.dumps (lib/canonical.ts), so this is the hash the command recomputes
    const h = createHash("sha256").update(canonicalJson(round1.plan)!).digest("hex");
    expect(h).toBe(round1.plan_hash);
    expect(hashCheckExpected(round1.plan_hash)).toBe(`${h}\nMATCH`);
    expect(hashCheckExpected(round1.plan_hash)).toBe(recorded("hash-check-output.txt"));
  });

  it("step 4: call_api.py's output for the live list, line for line", () => {
    const payload = VerdictPayloadSchema.parse(JSON.parse(verdictsFixture.payload_json));
    expect(callApiCommand(verdictsFixture.validator_ss58)).toContain(`--receiver '${verdictsFixture.validator_ss58}'`);
    expect(callApiExpected(payload, verdictsFixture.validator_ss58)).toBe(recorded("call-api-output.txt"));
  });

  it("step 4 formats like Python: float repr, padding, json.dumps spacing; and the 503 before a reveal", () => {
    const payload = VerdictPayloadSchema.parse(JSON.parse(verdictsFixture.payload_json));
    const flagged = {
      ...payload,
      verdicts: [
        { ...payload.verdicts[0], p: 1, status: "flagged" as const },
        { ...payload.verdicts[1], p: 0.00005, status: "flagged" as const },
      ],
    };
    const out = callApiExpected(flagged, "5V").split("\n");
    expect(out).toContain(`  ${"alibaba".padEnd(28)} P(degraded) 1.0     flagged`);
    expect(out).toContain(`  ${"nebius/fp4".padEnd(28)} P(degraded) 5e-05   flagged`);
    expect(out.at(-1)).toBe('ignore     {"provider": {"ignore": ["alibaba", "nebius/fp4"]}}');
    expect(callApiExpected(null, null).split("\n").slice(2)).toEqual(["HTTP       503", '{"error":"no_revealed_round"}']);
  });
});

describe("/judge docs", () => {
  it("the TS verification snippet accepts the real SDK-signed list and rejects any change", async () => {
    const { verifyVerdicts } = await loadSnippet();
    const body = apiExampleBody(verdictsFixture);
    const v = verdictsFixture.validator_ss58;
    expect(await verifyVerdicts(body, v)).toBe(true);
    expect(await verifyVerdicts({ ...body, payload_json: body.payload_json.replace("0.0344", "0.0345") }, v)).toBe(false);
    // a list signed by someone else is refused even if its own signature is fine
    expect(await verifyVerdicts(body, "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY")).toBe(false);
  }, 30_000); // a cold import of @polkadot/util-crypto (wasm init) alone can take ~6 s

  it("documents every status the route returns", () => {
    expect(API_ERRORS.map((e) => e.status)).toEqual([400, 401, 403, 404, 413, 429, 503, 503]);
    const route = readFileSync(join(process.cwd(), "app", "api", "v1", "verdicts", "route.ts"), "utf8");
    for (const e of API_ERRORS) expect(route).toContain(`"${e.code}"`);
  });

  it("the served /call_api.py is the repo's scripts/call_api.py, byte for byte", () => {
    const served = readFileSync(join(process.cwd(), "public", "call_api.py"));
    const source = readFileSync(join(process.cwd(), "..", "scripts", "call_api.py"));
    expect(served.equals(source)).toBe(true);
  });

  it("the example body is the real stored list, served verbatim", () => {
    const body = apiExampleBody(verdictsFixture);
    expect(body.payload_json).toBe(verdictsFixture.payload_json);
    expect(body.payload).toEqual(JSON.parse(verdictsFixture.payload_json));
    expect(body.ignore).toEqual([]);
  });
});

describe("expectedPairs: step 4's output as label/value pairs (the < md definition list)", () => {
  it("splits the padded label column; verdict rows keep the slug as the label", () => {
    const text = readFileSync(join(__dirname, "fixtures", "call-api-output.txt"), "utf8").replace(/\r\n/g, "\n").trimEnd();
    const pairs = expectedPairs(text);
    expect(pairs[0]).toEqual({ k: "caller", v: "5HStM5GogAMDavcNZFJfcDBNA2rEA6aQKfHenYqcBY4gkXWV  (public demo hotkey)" });
    expect(pairs[2]).toEqual({ k: "HTTP", v: "200" });
    expect(pairs.find((p) => p.k === "alibaba")).toEqual({ k: "alibaba", v: "P(degraded) 0.5453 · uncertain", indent: true });
    expect(pairs.at(-1)).toEqual({ k: "ignore", v: '{"provider": {"ignore": []}}' });
    expect(pairs).toHaveLength(10);
  });

  it("a line without a label column stays whole", () => {
    expect(expectedPairs('HTTP       503\n{"error":"no_revealed_round"}')).toEqual([
      { k: "HTTP", v: "503" },
      { k: "", v: '{"error":"no_revealed_round"}' },
    ]);
  });
});
