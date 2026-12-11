import { cn } from "@/lib/cn";

/** Hand-rolled control styles: 44 px touch target, tactile press, accent only for the primary action. */
export function controlClass(variant: "primary" | "ghost" = "ghost", className?: string): string {
  return cn(
    "inline-flex h-11 shrink-0 cursor-pointer select-none items-center justify-center gap-2 rounded-control px-4",
    "text-meta font-medium transition-[transform,background-color,border-color] duration-150 ease-out active:scale-[0.98]",
    variant === "primary"
      ? "bg-accent text-accent-ink hover:bg-accent-hover"
      : "border border-line-strong bg-transparent text-fg-1 hover:border-fg-3 hover:bg-surface-2",
    className,
  );
}
