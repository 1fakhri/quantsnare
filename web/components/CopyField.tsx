"use client";

import { Check, Copy } from "@phosphor-icons/react/dist/ssr";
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
  className?: string;
};

const COPIED_MS = 1600;

/**
 * A value with a copy button. The button morphs to "Copied" with a check for 1.6 s (no toast).
 * If the clipboard API is refused, the value is selected so Ctrl/Cmd+C still works.
 * Keyboard: the button is a native <button>; the value region is focusable for scrolling.
 */
export function CopyField({ value, label, buttonLabel = "Copy", primary = false, secondary, className }: CopyFieldProps) {
  const [state, setState] = useState<"idle" | "copied" | "selected">("idle");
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
      <pre
        ref={valueRef}
        tabIndex={0}
        aria-label={label}
        className="max-h-56 overflow-auto px-4 py-3 font-mono text-meta leading-relaxed text-fg-1"
      >
        {value}
      </pre>
      <div className="flex flex-col gap-2 border-t border-line p-2 sm:flex-row sm:items-center">
        <button
          type="button"
          onClick={copy}
          className={controlClass(primary ? "primary" : "ghost", "w-full sm:w-auto")}
        >
          {state === "copied" ? (
            <Check aria-hidden weight="regular" className="size-4" />
          ) : (
            <Copy aria-hidden weight="regular" className="size-4" />
          )}
          <span>{state === "copied" ? "Copied" : state === "selected" ? "Selected: press Ctrl+C" : buttonLabel}</span>
        </button>
        {secondary}
        <span aria-live="polite" className="sr-only">
          {state === "copied" ? "Copied to clipboard" : state === "selected" ? "Clipboard blocked; the text is selected" : ""}
        </span>
      </div>
    </div>
  );
}
