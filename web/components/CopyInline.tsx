"use client";

import { Check, Copy } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useRef, useState } from "react";

/** A short mono value (e.g. a truncated hotkey) whose button copies the full value; "Copied" for 1.6 s. */
export function CopyInline({ value, display, label }: { value: string; display: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard refused: the full value is in the title */
    }
  }

  return (
    <button
      type="button"
      onClick={copy}
      title={value}
      className="-mx-2 inline-flex min-h-11 cursor-pointer items-center gap-1.5 rounded-control px-2 font-mono text-fg-2 transition-[transform,background-color] duration-150 hover:bg-surface-2 hover:text-fg-1 active:scale-[0.98]"
    >
      <span className="sr-only">{copied ? `${label} copied` : `Copy ${label}`} </span>
      <span>{display}</span>
      {copied ? (
        <Check aria-hidden weight="regular" className="size-3.5 text-fg-1" />
      ) : (
        <Copy aria-hidden weight="regular" className="size-3.5" />
      )}
    </button>
  );
}
