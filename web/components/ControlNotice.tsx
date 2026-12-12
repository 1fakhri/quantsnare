import { Warning } from "@phosphor-icons/react/dist/ssr";
import type { OffGradeControls } from "@/lib/board";
import { cn } from "@/lib/cn";

/** The one-line definition under the strip and matrix legends (UI gate 1, B2). */
export const CONTROL_DEFINITION = "control = an fp16/fp8 endpoint, known to serve the reference-grade model";

const list = (c: OffGradeControls["controls"]) => {
  const items = c.map((x) => `${x.slug} (${x.declared})`);
  return items.length > 1 ? `${items.slice(0, -1).join(", ")} and ${items.at(-1)}` : items[0];
};

/**
 * Honest inline notice (UI gate 1, B2): a revealed round drew a control that isn't reference grade
 * (declared fp4 or unknown), which contradicts the known-truth check. Computed from the plan
 * (lib/board offGradeControls), never hard-coded to a round. On the round page the known-truth
 * check isn't "below", so it links the scoreboard's.
 */
export function ControlNotice({ off, where, className }: { off: OffGradeControls; where: "home" | "round"; className?: string }) {
  const many = off.controls.length > 1;
  return (
    <p
      role="note"
      data-testid="control-notice"
      className={cn(
        "flex items-start gap-2.5 rounded-control border border-line-strong bg-surface-2 px-3 py-2.5 text-meta text-fg-1",
        className,
      )}
    >
      <Warning aria-hidden weight="regular" className="mt-0.5 size-4 shrink-0 text-fg-2" />
      <span>
        Round {off.roundId} drew <span className="font-mono">{list(off.controls)}</span> as {many ? "controls" : "a control"}.
        That contradicts the known-truth check{" "}
        {where === "home" ? (
          "below"
        ) : (
          <a href="/#known-truth" className="rounded-control underline decoration-line-strong underline-offset-4 hover:decoration-fg-2">
            on the scoreboard
          </a>
        )}
        ; controls are fp16/fp8 only from the next round. Its false-accusation figure counts those as clean.
      </span>
    </p>
  );
}
