import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import roundFixture from "./fixtures/round-1-revealed.json";
import { canonicalJson, pyFloatRepr, sha256Hex } from "./canonical";

/** The fixture shared with the Python suite (subnet/tests/test_plan.py). */
const FIX = join(process.cwd(), "..", "subnet", "tests", "fixtures");
const sha = (s: string) => createHash("sha256").update(Buffer.from(s, "utf8")).digest("hex");

describe("canonicalJson: byte-identical to Python's canonical_json", () => {
  it("reproduces the committed bytes of the shared fixture plan", () => {
    const plan = JSON.parse(readFileSync(join(FIX, "plan_canonical.json"), "utf8"));
    const bytes = readFileSync(join(FIX, "plan_canonical.bytes.txt"));
    const committed = readFileSync(join(FIX, "plan_canonical.sha256"), "utf8").trim();
    const out = canonicalJson(plan);
    expect(out).not.toBeNull();
    expect(Buffer.from(out!, "utf8").equals(bytes)).toBe(true);
    expect(sha(out!)).toBe(committed);
  });

  it("reproduces the live round-1 plan hash (a document without plan_canonical)", () => {
    expect(sha(canonicalJson(roundFixture.plan)!)).toBe(roundFixture.plan_hash);
  });

  it("sorts keys by code point and uses compact separators", () => {
    expect(canonicalJson({ b: 1, a: [true, false, null], A: { z: "x", "": 0 } })).toBe(
      '{"A":{"":0,"z":"x"},"a":[true,false,null],"b":1}',
    );
    // U+FF21 sorts before U+1F600 by code point (UTF-16 code units would put the emoji first)
    expect(canonicalJson({ "\u{1F600}": 1, "Ａ": 2 })).toBe('{"\\uff21":2,"\\ud83d\\ude00":1}');
  });

  it("escapes non-ASCII as lowercase \\uXXXX (ensure_ascii), astral chars as surrogate pairs", () => {
    // json.dumps({"provider_slug": "zürich/fp8", "note": "Ωmega ✓ 😀"}, sort_keys=True, separators=(",", ":"))
    expect(canonicalJson({ provider_slug: "zürich/fp8", note: "Ωmega ✓ 😀" })).toBe(
      '{"note":"\\u03a9mega \\u2713 \\ud83d\\ude00","provider_slug":"z\\u00fcrich/fp8"}',
    );
  });

  it("uses Python's string escapes, DEL included", () => {
    // json.dumps('q"b\\s/\b\f\n\r\t\x00\x1f\x7f')
    expect(canonicalJson('q"b\\s/\b\f\n\r\t\u0000\u001f\u007f')).toBe(
      '"q\\"b\\\\s/\\b\\f\\n\\r\\t\\u0000\\u001f\\u007f"',
    );
  });

  it("writes safe integers as ints and non-integral floats as Python's repr", () => {
    expect(canonicalJson([0, -5, 9007199254740991, 0.5, 1e-5, 1.5e-7, 123.456, 1e15 + 0.5])).toBe(
      "[0,-5,9007199254740991,0.5,1e-05,1.5e-07,123.456,1000000000000000.5]",
    );
  });

  it("returns null when the bytes are not determinable after JSON.parse", () => {
    // 2**53 and 1e16: an int and a float (1e+16) parse to the same number; -0.0 parses to -0
    expect(canonicalJson({ x: 2 ** 53 })).toBeNull();
    expect(canonicalJson([1e16])).toBeNull();
    expect(canonicalJson(-0)).toBeNull();
    expect(canonicalJson(Number.NaN)).toBeNull();
  });
});

describe("pyFloatRepr (repr(float), shortest round-trip digits)", () => {
  it.each([
    [0.5, "0.5"],
    [0.0001, "0.0001"],
    [0.00001, "1e-05"],
    [1.25e-10, "1.25e-10"],
    [123456.789, "123456.789"],
    [1e15, "1000000000000000.0"],
    [1e16, "1e+16"],
    [1.5e22, "1.5e+22"],
    [-2.5, "-2.5"],
    [3, "3.0"],
  ])("%s -> %s", (n, repr) => {
    expect(pyFloatRepr(n)).toBe(repr);
  });
});

describe("sha256Hex (Web Crypto)", () => {
  it("hashes the UTF-8 bytes", async () => {
    expect(await sha256Hex("abc")).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    expect(await sha256Hex("zürich")).toBe(sha("zürich"));
  });
});
