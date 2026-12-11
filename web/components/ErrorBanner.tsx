import { PauseCircle, WarningOctagon } from "@phosphor-icons/react/dist/ssr";
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type ErrorBannerProps = {
  title: string;
  detail?: ReactNode;
  /** e.g. a Retry button. */
  action?: ReactNode;
  /** `error`: the feed failed (role alert). `notice`: an honest state such as paused rounds (role status). */
  tone?: "error" | "notice";
  className?: string;
};

/** Inline banner placed above the affected panel. It never replaces the page. */
export function ErrorBanner({ title, detail, action, tone = "error", className }: ErrorBannerProps) {
  const Icon = tone === "error" ? WarningOctagon : PauseCircle;
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn(
        "flex flex-col gap-3 rounded-panel border px-4 py-3 sm:flex-row sm:items-center",
        tone === "error" ? "border-flagged/40 bg-flagged-tint" : "border-line-strong bg-surface-2",
        className,
      )}
    >
      <div className="flex flex-1 items-start gap-3">
        <Icon
          aria-hidden
          weight="regular"
          className={cn("mt-0.5 size-5 shrink-0", tone === "error" ? "text-flagged" : "text-fg-2")}
        />
        <div className="flex flex-col gap-0.5">
          <p className="text-meta font-medium text-fg-1">{title}</p>
          {detail && <p className="text-meta text-fg-1/80">{detail}</p>}
        </div>
      </div>
      {action}
    </div>
  );
}
