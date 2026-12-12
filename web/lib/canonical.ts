/**
 * The plan hash, recomputed in the browser.
 *
 * The validator commits sha256 of Python's canonical plan JSON (subnet/quantsnare/plan.py):
 *   json.dumps(plan.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
 * with the default ensure_ascii=True, encoded as UTF-8. Since Task 13, the revealed round document
 * carries those exact bytes as `plan_canonical`, and the verifier hashes them as published.
 *
 * canonicalJson() is the fallback for older documents: it rebuilds the same bytes from the parsed
 * plan. Python's plan model only allows ints (|x| <= 2^53-1) and strings in a plan (no floats), so
 * for any valid plan the rebuild is exact. Where JSON.parse has lost what Python wrote (an integer
 * beyond 2^53 or a whole-number float such as 1e16 or -0.0) it returns null, and the UI says to
 * use `quantsnare verify` instead of reporting a false MISMATCH. Non-integral floats are written as
 * Python's repr(float), which is determinable: both languages use the shortest round-trip digits.
 */

class NotDeterminable extends Error {}

/** Python's sort order for str keys: by code point (not UTF-16 code unit). */
function byCodePoint(a: string, b: string): number {
  const ca = Array.from(a, (c) => c.codePointAt(0)!);
  const cb = Array.from(b, (c) => c.codePointAt(0)!);
  for (let i = 0; i < Math.min(ca.length, cb.length); i++) if (ca[i] !== cb[i]) return ca[i] - cb[i];
  return ca.length - cb.length;
}

const SHORT_ESCAPES: Record<string, string> = {
  '"': '\\"',
  "\\": "\\\\",
  "\b": "\\b",
  "\f": "\\f",
  "\n": "\\n",
  "\r": "\\r",
  "\t": "\\t",
};

/** json.dumps(str) with ensure_ascii: everything outside printable ASCII becomes \uXXXX (lowercase). */
function pyString(s: string): string {
  let out = '"';
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    const code = s.charCodeAt(i); // UTF-16 code units: astral chars come out as surrogate pairs, as in Python
    if (SHORT_ESCAPES[ch]) out += SHORT_ESCAPES[ch];
    else if (code < 0x20 || code > 0x7e) out += `\\u${code.toString(16).padStart(4, "0")}`;
    else out += ch;
  }
  return out + '"';
}

/** repr(float) for a finite number: fixed notation for 1e-4 <= |x| < 1e16, else d.ddde±XX. */
export function pyFloatRepr(n: number): string {
  if (!Number.isFinite(n)) throw new NotDeterminable("non-finite float");
  if (n === 0) return Object.is(n, -0) ? "-0.0" : "0.0";
  const [mantissa, expPart] = n.toExponential().split("e"); // shortest round-trip digits
  const exp = Number(expPart);
  const sign = mantissa.startsWith("-") ? "-" : "";
  const digits = mantissa.replace("-", "").replace(".", "");
  if (exp < -4 || exp >= 16) {
    const m = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
    return `${sign}${m}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  if (exp < 0) return `${sign}0.${"0".repeat(-exp - 1)}${digits}`;
  const int = digits.slice(0, exp + 1).padEnd(exp + 1, "0");
  const frac = digits.slice(exp + 1);
  return `${sign}${int}.${frac || "0"}`;
}

function pyNumber(n: number): string {
  if (!Number.isFinite(n) || Object.is(n, -0)) throw new NotDeterminable("number");
  if (Number.isInteger(n)) {
    // an int; a whole-number float (1.0, 1e16) would have parsed to the same value
    if (!Number.isSafeInteger(n)) throw new NotDeterminable("integer beyond 2^53");
    return String(n);
  }
  return pyFloatRepr(n);
}

function encode(v: unknown): string {
  if (v === null) return "null";
  if (v === true) return "true";
  if (v === false) return "false";
  if (typeof v === "string") return pyString(v);
  if (typeof v === "number") return pyNumber(v);
  if (Array.isArray(v)) return `[${v.map(encode).join(",")}]`;
  if (typeof v === "object") {
    const keys = Object.keys(v).sort(byCodePoint);
    return `{${keys.map((k) => `${pyString(k)}:${encode((v as Record<string, unknown>)[k])}`).join(",")}}`;
  }
  throw new NotDeterminable(typeof v);
}

/** Python's canonical_json of a parsed plan, or null when the bytes can't be determined. */
export function canonicalJson(value: unknown): string | null {
  try {
    return encode(value);
  } catch (err) {
    if (err instanceof NotDeterminable) return null;
    throw err;
  }
}

/** Lowercase hex sha256 of the UTF-8 bytes of `text` (Web Crypto: browser and Node). */
export async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}
