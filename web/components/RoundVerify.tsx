"use client";

import { CheckCircle, WarningOctagon } from "@phosphor-icons/react/dist/ssr";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import type { TimelineStep } from "@/lib/round";
import { StatusTimeline } from "./StatusTimeline";

/**
 * The round page's plan-hash outcome, shared (UI gate 1, M11): once Verify plan hash reports a
 * MISMATCH, every claim on the page that rests on the plan reacts. The header pill reads "Hash
 * mismatch", the lede's figures are struck through as unverified, the Revealed step gets ✕ and the
 * matrix is dimmed under a notice. Nothing changes until the visitor runs the check.
 */
export type VerifyResult = "idle" | "match" | "mismatch";

const Ctx = createContext<{ result: VerifyResult; report: (r: VerifyResult) => void } | null>(null);

export function VerifyStateProvider({ children }: { children: ReactNode }) {
  const [result, setResult] = useState<VerifyResult>("idle");
  const value = useMemo(() => ({ result, report: setResult }), [result]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** The shared outcome; "idle" outside a provider. */
export function useVerifyResult(): VerifyResult {
  return useContext(Ctx)?.result ?? "idle";
}

/** VerifyHash reports through this; a no-op outside a provider. */
export function useReportVerify(): (r: VerifyResult) => void {
  return useContext(Ctx)?.report ?? noop;
}
const noop = () => {};

/** The header's status pill for a revealed round: "Revealed", or "Hash mismatch" after a failed check. */
export function RevealedPill() {
  const mismatch = useVerifyResult() === "mismatch";
  const Icon = mismatch ? WarningOctagon : CheckCircle;
  return (
    <span
      data-testid="round-pill"
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-pill border px-3 text-meta text-fg-1",
        mismatch ? "border-flagged/40 bg-flagged-tint" : "border-line-strong bg-surface-1",
      )}
    >
      <Icon aria-hidden weight="regular" className={cn("size-4", mismatch ? "text-flagged" : "text-fg-2")} />
      {mismatch ? "Hash mismatch" : "Revealed"}
    </span>
  );
}

/** A figure that rests on the plan: struck through, with the reason, once the hash check fails. */
export function PlanFigures({ children }: { children: ReactNode }) {
  const mismatch = useVerifyResult() === "mismatch";
  if (!mismatch) return <>{children}</>;
  return (
    <>
      <s data-testid="unverified-figures" className="decoration-flagged decoration-2 text-fg-3">
        {children}
      </s>{" "}
      <span className="inline-flex items-center gap-1 font-mono text-meta text-fg-1">
        <WarningOctagon aria-hidden weight="regular" className="size-4 text-flagged" />
        unverified: plan hash mismatch
      </span>
    </>
  );
}

/** The revealed round's timeline; the Revealed step turns ✕ after a failed hash check. */
export function VerifiedTimeline({ steps, network }: { steps: TimelineStep[]; network: string }) {
  const mismatch = useVerifyResult() === "mismatch";
  const shown = mismatch
    ? steps.map((s): TimelineStep => (s.key === "revealed" ? { ...s, state: "failed", detail: "plan hash mismatch" } : s))
    : steps;
  return <StatusTimeline steps={shown} network={network} />;
}

/** Dims what it wraps (the matrix) under a notice after a failed hash check. */
export function PlanGuard({ children }: { children: ReactNode }) {
  const mismatch = useVerifyResult() === "mismatch";
  return (
    <div className="flex flex-col gap-4">
      {mismatch && (
        <p
          role="note"
          data-testid="matrix-mismatch"
          className="flex items-start gap-3 rounded-panel border border-flagged/40 bg-flagged-tint px-4 py-3 text-meta text-fg-1"
        >
          <WarningOctagon aria-hidden weight="regular" className="mt-0.5 size-5 shrink-0 text-flagged" />
          The published plan doesn&apos;t hash to the recorded plan hash, so the roles and truth marks below may not be
          what was committed. Read them as unverified.
        </p>
      )}
      <div className={cn("transition-opacity duration-150", mismatch && "opacity-40 saturate-50")} aria-disabled={mismatch || undefined}>
        {children}
      </div>
    </div>
  );
}
