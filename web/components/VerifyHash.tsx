"use client";

import { ArrowClockwise, ArrowSquareOut, CheckCircle, Question, ShieldCheck, WarningOctagon } from "@phosphor-icons/react/dist/ssr";
import { useState } from "react";
import { canonicalJson, sha256Hex } from "@/lib/canonical";
import { cn } from "@/lib/cn";
import { explorerBlockUrl, uvxVerifyCommand } from "@/lib/round";
import { CopyField } from "./CopyField";
import { useReportVerify } from "./RoundVerify";
import { isLocalNetwork } from "@/lib/status";
import { LOCAL_ROUND_NOTE, NoCommandNotice, ReadOnlyCommand } from "./ReadOnlyCommand";
import { controlClass } from "./styles";

type VerifyHashProps = {
  roundId: number;
  /** plan_hash: the hash the validator committed on chain and recorded in the round document. */
  committedHash: string | null;
  commitBlock: number | null;
  network: string;
  validatorSs58: string | null;
  /** The revealed plan; null before the reveal (the button is disabled). */
  source: { planCanonical: string | null; plan: unknown } | null;
  /** The runnable curl + sha256 check of the published plan (revealed rounds); "Copy verify command". */
  hashCheck?: string | null;
  /** The round never revealed (didn't reveal, did not complete): nothing will ever be published. */
  missed?: boolean;
};

type Outcome =
  | { kind: "idle" }
  | { kind: "working" }
  | { kind: "match" | "mismatch"; computed: string; at: string }
  | { kind: "unverifiable" }
  | { kind: "error" };

/** 64 hex chars as 16 groups of 4, laid out 4 x 4. */
const groups = (hex: string) => hex.match(/.{1,4}/g) ?? [];

/**
 * The round view's primary action. Recomputes sha256 of the revealed plan with Web Crypto and
 * compares it to the committed plan_hash. It prefers plan_canonical (the exact bytes the validator
 * hashed); older documents are re-serialized like Python's canonical_json, and when that can't be
 * exact the result says so (use the curl + sha256 check), never a false MISMATCH.
 *
 * The outcome is shared with the page (RoundVerify): a MISMATCH strikes the header's figures, marks
 * Revealed ✕ and dims the matrix (UI gate 1, M11). After a run the button turns ghost and says what
 * it found and when. A local-chain round can't be checked against a public chain, so its CLI command is
 * read-only (M12 + C5); on a public chain it installs from the repo and can be copied.
 */
export function VerifyHash({ roundId, committedHash, commitBlock, network, validatorSs58, source, hashCheck = null, missed = false }: VerifyHashProps) {
  const [outcome, setOutcome] = useState<Outcome>({ kind: "idle" });
  const report = useReportVerify();
  const sealed = source === null;
  const exact = !!source?.planCanonical;
  const local = isLocalNetwork(network);
  const cli = validatorSs58 ? uvxVerifyCommand(network, roundId, validatorSs58) : null;

  async function verify() {
    if (!source || !committedHash) return;
    setOutcome({ kind: "working" });
    const bytes = source.planCanonical ?? canonicalJson(source.plan);
    if (bytes === null) {
      setOutcome({ kind: "unverifiable" });
      return;
    }
    try {
      const computed = await sha256Hex(bytes);
      const kind = computed === committedHash ? "match" : "mismatch";
      setOutcome({ kind, computed, at: new Date().toTimeString().slice(0, 8) });
      report(kind);
    } catch {
      setOutcome({ kind: "error" });
    }
  }

  const computed = outcome.kind === "match" || outcome.kind === "mismatch" ? outcome.computed : null;
  const explorer = explorerBlockUrl(network, commitBlock);
  const noHash = !sealed && !committedHash;
  const ran = outcome.kind === "match" || outcome.kind === "mismatch" ? outcome : null;

  return (
    <section aria-labelledby="verify-title" className="rounded-panel border border-line-strong bg-surface-1">
      <div className="flex flex-col gap-5 p-5 sm:p-6">
        <div>
          <p className="eyebrow">Plan hash · round {roundId}</p>
          <h2 id="verify-title" className="mt-2 text-h3 font-medium tracking-tight text-fg-1">
            Was this the plan committed before probing?
          </h2>
          <p className="mt-2 max-w-[60ch] text-pretty text-meta text-fg-2">
            Step 1 recomputes sha256 of the revealed plan in your browser and compares it with the plan hash recorded in
            this round&apos;s document. Step 2, the chain check under the result, confirms that hash is the one the validator
            committed on chain{commitBlock != null ? ` at block ${commitBlock}` : ""}, before any endpoint was probed.
          </p>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <button
            type="button"
            onClick={verify}
            disabled={sealed || !committedHash || outcome.kind === "working"}
            aria-describedby={sealed ? "verify-sealed-note" : noHash ? "verify-nohash-note" : undefined}
            className={controlClass(
              ran ? "ghost" : "primary",
              "w-full sm:w-auto disabled:cursor-not-allowed disabled:border-transparent disabled:bg-surface-2 disabled:text-fg-3 disabled:active:scale-100",
            )}
          >
            {ran ? (
              <>
                <ArrowClockwise aria-hidden weight="regular" className="size-4" />
                Re-run ({ran.kind === "match" ? "matched" : "mismatch"} {ran.at})
              </>
            ) : (
              <>
                <ShieldCheck aria-hidden weight="regular" className="size-4" />
                Verify plan hash
              </>
            )}
          </button>
          {sealed ? (
            <p id="verify-sealed-note" className="text-meta text-fg-2">
              {missed
                ? "This round never revealed, so the plan was never published. Nothing to verify."
                : "Verification is available after reveal: the plan is published only once the verdicts open."}
            </p>
          ) : noHash ? (
            <p id="verify-nohash-note" className="text-meta text-fg-2">
              This round&apos;s document has no plan hash recorded, so there is nothing to compare in the browser. Its
              on-chain commitment is what <code className="font-mono text-fg-3">quantsnare verify --round {roundId}</code>{" "}
              reads.{local ? ` ${LOCAL_ROUND_NOTE}` : ""}
            </p>
          ) : (
            <p className="text-meta text-fg-3">
              {exact ? (
                <>Hashes the exact plan bytes the validator published (<code className="font-mono text-fg-2">plan_canonical</code>).</>
              ) : (
                <>
                  This document predates <code className="font-mono text-fg-2">plan_canonical</code>: the plan is re-serialized in
                  your browser the way the validator does (sorted keys, compact, ASCII-escaped).
                </>
              )}
            </p>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3 sm:gap-6">
          <HashColumn
            testId="hash-committed"
            title="Recorded"
            sub={commitBlock != null ? `in the document · committed at block ${commitBlock}` : "in the round document"}
            hex={committedHash}
            other={computed}
          />
          <HashColumn testId="hash-computed" title="Computed" sub="in your browser" hex={computed} other={committedHash} />
        </div>

        <div className="flex flex-col">
          {/* one persistent live region: only its contents change, so the result is announced */}
          <div role="status" aria-live="polite" aria-atomic="true">
            <Result outcome={outcome} roundId={roundId} />
          </div>
          <div
            className={cn(
              "flex flex-col gap-3 border border-line bg-surface-2/40 px-4 py-4",
              outcome.kind === "match" || outcome.kind === "mismatch" || outcome.kind === "unverifiable" || outcome.kind === "error"
                ? "rounded-b-panel border-t-0"
                : "rounded-panel",
            )}
          >
            <p className="eyebrow">Step 2 · the chain</p>
            <p className="text-meta text-fg-2">
              <span className="text-fg-1">Committed on chain at block {commitBlock ?? "—"}.</span> Step 1 compares against
              the hash recorded in this round&apos;s document; this check reads the on-chain commitment itself, so a document
              with a swapped plan and hash fails here.
            </p>
            {explorer ? (
              <a
                href={explorer}
                target="_blank"
                rel="noreferrer"
                className="-mx-2 inline-flex min-h-11 w-fit items-center gap-2 rounded-control px-2 text-meta text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2"
              >
                Open block {commitBlock} on taostats
                <ArrowSquareOut aria-hidden weight="regular" className="size-4" />
              </a>
            ) : (
              local && (
                <p className="text-meta text-fg-3">
                  This round ran on a local chain, which has no public explorer: only its operator can reach that node.
                </p>
              )
            )}
            {validatorSs58 &&
              (cli === null ? (
                <NoCommandNotice />
              ) : local ? (
                <ReadOnlyCommand label="Chain check · CLI" value={cli} />
              ) : (
                <CopyField label="Chain check · CLI" buttonLabel="Copy CLI command" value={cli} />
              ))}
            {hashCheck && (
              <>
                <p className="text-meta text-fg-2">
                  <span className="text-fg-1">Runs now:</span> the same plan hash, recomputed outside your browser from the
                  published document. It prints the hash, then MATCH.
                </p>
                <CopyField label="curl + sha256 · runs now" buttonLabel="Copy verify command" value={hashCheck} />
              </>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}

function HashColumn({
  testId,
  title,
  sub,
  hex,
  other,
}: {
  testId: string;
  title: string;
  sub: string;
  hex: string | null;
  /** The hash to compare with; groups that differ are marked once both exist. */
  other: string | null;
}) {
  const otherGroups = other ? groups(other) : null;
  return (
    <div className="min-w-0">
      <p className="eyebrow">{title}</p>
      <p className="mt-0.5 truncate text-label text-fg-3">{sub}</p>
      <p data-testid={testId} className="mt-2 grid grid-cols-4 gap-x-1.5 gap-y-1 font-mono text-label sm:gap-x-2 sm:text-meta">
        {hex
          ? groups(hex).map((g, i) => {
              const differs = !!otherGroups && otherGroups[i] !== g;
              const same = !!otherGroups && !differs;
              return (
                <span
                  key={i}
                  className={cn(
                    "rounded-[4px] px-0.5 text-center tabular-nums sm:px-1",
                    differs
                      ? "bg-flagged-tint text-fg-1 underline decoration-flagged decoration-wavy underline-offset-4"
                      : same
                        ? "bg-clean-tint text-fg-1"
                        : "text-fg-1",
                  )}
                >
                  {g}
                  {differs && <span className="sr-only"> (differs)</span>}
                </span>
              );
            })
          : Array.from({ length: 16 }, (_, i) => (
              <span key={i} aria-hidden className="hatch h-5 rounded-[4px] sm:h-[1.25rem]" />
            ))}
      </p>
    </div>
  );
}

function Result({ outcome, roundId }: { outcome: Outcome; roundId: number }) {
  if (outcome.kind === "idle") return null;
  if (outcome.kind === "working") return <p className="pb-3 text-meta text-fg-3">Hashing…</p>;
  const look = {
    match: {
      Icon: CheckCircle,
      box: "border-clean/40 bg-clean-tint",
      mark: "text-clean",
      title: "✓ MATCH",
      body: "The revealed plan hashes to exactly the plan hash recorded in this document. The chain check below confirms that hash is the on-chain commitment made before any probe.",
    },
    mismatch: {
      Icon: WarningOctagon,
      box: "border-flagged/40 bg-flagged-tint",
      mark: "text-flagged",
      title: "✗ MISMATCH",
      body: "The revealed plan doesn't hash to the plan hash recorded in this document. Don't trust this round's scores.",
    },
    unverifiable: {
      Icon: Question,
      box: "border-line-strong bg-surface-2",
      mark: "text-fg-2",
      title: "Can't rebuild the exact bytes here",
      body: "This plan has a number the browser can't print the way Python did. Use the curl + sha256 check below instead: Python hashes the document's plan as written.",
    },
    error: {
      Icon: Question,
      box: "border-line-strong bg-surface-2",
      mark: "text-fg-2",
      title: "This browser couldn't hash",
      body: "Web Crypto is unavailable here (it needs https). Use the curl + sha256 check below instead.",
    },
  }[outcome.kind];
  return (
    <div
      data-testid="verify-result"
      data-outcome={outcome.kind}
      className={cn("flex items-start gap-3 rounded-t-panel border px-4 py-3 motion-safe:animate-fade-in", look.box)}
    >
      <look.Icon aria-hidden weight="regular" className={cn("mt-0.5 size-5 shrink-0", look.mark)} />
      <div>
        <p className="font-mono text-meta font-medium tracking-[0.04em] text-fg-1">{look.title}</p>
        <p className="mt-0.5 text-meta text-fg-1/85">{look.body}</p>
      </div>
    </div>
  );
}
