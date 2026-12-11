import { cn } from "@/lib/cn";

type LiveDotProps = {
  /** Pulses in the accent while live; a still text-3 dot otherwise. */
  live?: boolean;
  /** Accessible name; without it the dot is decorative. */
  label?: string;
  className?: string;
};

/** The only perpetual motion: a 2 s opacity pulse, off under prefers-reduced-motion. */
export function LiveDot({ live = true, label, className }: LiveDotProps) {
  return (
    <span
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn(
        "inline-block size-2 shrink-0 rounded-pill",
        live ? "bg-accent motion-safe:animate-live" : "bg-fg-3",
        className,
      )}
    />
  );
}
