import { cn } from "@/lib/cn";

/** Loading block shaped by the caller. Shimmer 1.6 s; a still block under reduced motion. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      aria-hidden
      className={cn(
        "rounded-control bg-surface-2 bg-[linear-gradient(90deg,var(--surface-2)_0%,var(--border)_50%,var(--surface-2)_100%)] bg-size-[200%_100%] motion-safe:animate-shimmer",
        className,
      )}
    />
  );
}
