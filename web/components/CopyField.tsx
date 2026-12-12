"use client";

import { CaretDown, Check, Copy } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import { controlClass } from "./styles";

type CopyFieldProps = {
  value: string;
  /** Mono label above the value; also names the value region. */
  label: string;
  /** Button text before copying. */
  buttonLabel?: string;
  /** Accent fill: only for the screen's one primary action. */
  primary?: boolean;
  /** Beside the button, e.g. a ghost link to the next step. */
  secondary?: React.ReactNode;
  /** Nothing runnable to copy yet: the button is disabled and reads this reason instead. */
  disabled?: string;
  className?: string;
};

const COPIED_MS = 1600;
/** Longer snippets start collapsed to this many lines behind a "Show all N lines" expander. */
const COLLAPSE_OVER = 16;
const COLLAPSED_LINES = 12;

/**
 * A value with a copy button. The button morphs to "Copied" with a check for 1.6 s (no toast).
 * If the clipboard API is refused, the value is selected so Ctrl/Cmd+C still works.
 * Keyboard: the button is a native <button>; the value region is focusable.
 *
 * Nothing is clipped without a cue (UI gate 1, M13): values wrap (pre-wrap, overflow-wrap anywhere)
 * instead of running off the panel edge, and a snippet over 16 lines shows 12 with a fade and a
 * "Show all N lines" expander. The copy is always the full value.
 */
export function CopyField({ value, label, buttonLabel = "Copy", primary = false, secondary, disabled, className }: CopyFieldProps) {
  const [state, setState] = useState<"idle" | "copied" | "selected">("idle");
  const lines = value.split("\n").length;
  const long = lines > COLLAPSE_OVER;
  const [expanded, setExpanded] = useState(false);
  const collapsed = long && !expanded;
  const valueRef = useRef<HTMLPreElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => clearTimeout(timer.current), []);

  async function copy() {
    clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      const el = valueRef.current;
      const selection = window.getSelection();
      if (el && selection) {
        const range = document.createRange();
        range.selectNodeContents(el);
        selection.removeAllRanges();
        selection.addRange(range);
      }
      setState("selected");
    }
    timer.current = setTimeout(() => setState("idle"), COPIED_MS);
  }

  return (
    <div className={cn("overflow-hidden rounded-panel border border-line-strong bg-surface-1", className)}>
      <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2">
        <span className="eyebrow">{label}</span>
      </div>
      <div className="relative">
        <pre
          ref={valueRef}
          tabIndex={0}
          aria-label={label}
          className={cn(
            "overflow-hidden whitespace-pre-wrap px-4 py-3 font-mono text-meta leading-relaxed [overflow-wrap:anywhere]",
            disabled ? "text-fg-3" : "text-fg-1",
          )}
          style={collapsed ? { maxHeight: `calc(${COLLAPSED_LINES} * 1.625em + 1.5rem)` } : undefined}
        >
          {value}
        </pre>
        {collapsed && (
          <span aria-hidden className="pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-surface-1 to-transparent" />
        )}
      </div>
      {long && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((e) => !e)}
          className="flex min-h-11 w-full cursor-pointer items-center justify-center gap-1.5 border-t border-line text-meta text-fg-2 hover:bg-surface-2 hover:text-fg-1"
        >
          <CaretDown aria-hidden weight="regular" className={cn("size-3.5 transition-transform duration-150", expanded && "rotate-180")} />
          {expanded ? "Show fewer lines" : `Show all ${lines} lines`}
        </button>
      )}
      {/* wraps: a long label (the empty-list state) pushes the secondary action to its own row, never past the edge */}
      <div className="flex flex-col gap-2 border-t border-line p-2 sm:flex-row sm:flex-wrap sm:items-center">
        <button
          type="button"
          onClick={copy}
          disabled={!!disabled}
          // a long label (the empty-list state) wraps below sm rather than running past the panel
          className={controlClass(
            primary && !disabled ? "primary" : "ghost",
            "w-full text-balance sm:w-auto max-sm:h-auto max-sm:min-h-11 max-sm:py-2.5 disabled:cursor-not-allowed disabled:border-dashed disabled:text-fg-3 disabled:hover:border-line-strong disabled:hover:bg-transparent disabled:active:scale-100",
          )}
        >
          {state === "copied" ? (
            <Check aria-hidden weight="regular" className="size-4" />
          ) : (
            <Copy aria-hidden weight="regular" className="size-4" />
          )}
          <span>{disabled ?? (state === "copied" ? "Copied" : state === "selected" ? "Selected: press Ctrl+C" : buttonLabel)}</span>
        </button>
        {secondary}
        <span aria-live="polite" className="sr-only">
          {state === "copied" ? "Copied to clipboard" : state === "selected" ? "Clipboard blocked; the text is selected" : ""}
        </span>
      </div>
    </div>
  );
}
