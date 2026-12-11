import { cn } from "@/lib/cn";

/** Data-palette slot per miner kind (design direction, fixed order); unknown kinds are external. */
const KIND_BG: Record<string, string> = {
  reference: "bg-data-reference",
  always_clean: "bg-data-always-clean",
  copier: "bg-data-copier",
  sybil: "bg-data-sybil",
  lookup: "bg-data-lookup",
};

export const kindBg = (kind: string) => KIND_BG[kind] ?? "bg-data-external";

/** The miner kind's series colour; always next to its text label. */
export function KindDot({ kind, className }: { kind: string; className?: string }) {
  return <span aria-hidden className={cn("inline-block size-2.5 shrink-0 rounded-pill", kindBg(kind), className)} />;
}
