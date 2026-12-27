import { REFERENCE_SLUG } from "@/lib/board";
import { chainAdjective, roundsPhrase } from "@/lib/scope";
import type { KnownTruth as KnownTruthResult } from "@/lib/data";
import { Chip } from "./Chip";
import { EmptyState } from "./EmptyState";

/**
 * The spec's honesty check: an endpoint that honestly declares fp4 is not the BF16 the model is
 * listed with, so the network should flag it. Rows are real round data, never staged. The
 * reference named is the one that round used (a stand-in when the usual one failed its health
 * check); rounds written before the document recorded it name the standing reference.
 */
export function KnownTruth({ kt, latestRoundId, chain }: { kt: KnownTruthResult; latestRoundId: number | null; chain: string }) {
  if (kt.roundId === null) {
    return (
      <EmptyState
        title={
          kt.scanned === 0
            ? `No revealed ${chainAdjective(chain)} round could be checked yet`
            : `No declared-fp4 endpoint was sampled in the last ${kt.scanned === 1 ? `${chainAdjective(chain)} round` : roundsPhrase(kt.scanned, chain)}`
        }
        body="This check only shows real rows. It returns once a round samples a target that declares fp4."
      />
    );
  }
  const reference = kt.reference ?? REFERENCE_SLUG;
  return (
    <div className="overflow-hidden rounded-panel border border-line bg-surface-1">
      <ul>
        {kt.rows.map((r) => (
          <li
            key={r.slug}
            className="flex flex-col gap-3 border-b border-line px-5 py-4 last:border-0 md:flex-row md:items-center md:justify-between"
          >
            <p className="text-meta text-fg-2">
              <span className="font-mono text-fg-1">{r.slug}</span> declares <span className="font-mono">{r.declared}</span>
              {" · "}audited against &quot;BF16&quot; <span className="text-fg-3">(reference {reference})</span>
            </p>
            <p className="flex shrink-0 items-center gap-3">
              <Chip status={r.status} p={r.p} />
              <span className="font-mono text-meta text-fg-1">
                {r.flagged ? "→ flagged ✓" : "→ not flagged ✗"}
              </span>
            </p>
          </li>
        ))}
      </ul>
      <p className="border-t border-line px-5 py-3 font-mono text-label text-fg-3">
        round {kt.roundId}
        {latestRoundId !== null && kt.roundId !== latestRoundId
          ? ` · round ${latestRoundId} sampled no declared-fp4 target`
          : " · the latest revealed round"}
      </p>
    </div>
  );
}
