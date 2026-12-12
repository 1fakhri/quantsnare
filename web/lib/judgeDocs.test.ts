import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, describe, expect, it } from "vitest";
import verdictsFixture from "./fixtures/verdicts-latest.json";
import { API_ERRORS, TS_VERIFY_SNIPPET, apiExampleBody } from "./judgeDocs";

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

describe("/judge docs", () => {
  it("the TS verification snippet accepts the real SDK-signed list and rejects any change", async () => {
    const { verifyVerdicts } = await loadSnippet();
    const body = apiExampleBody(verdictsFixture);
    const v = verdictsFixture.validator_ss58;
    expect(await verifyVerdicts(body, v)).toBe(true);
    expect(await verifyVerdicts({ ...body, payload_json: body.payload_json.replace("0.0344", "0.0345") }, v)).toBe(false);
    // a list signed by someone else is refused even if its own signature is fine
    expect(await verifyVerdicts(body, "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY")).toBe(false);
  });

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
