"use client";

import { X } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useState } from "react";

const KEY = "qs:hint-dismissed";

/** Dismissible first-visit hint pointing at /judge (the onboarding). Hidden until mounted. */
export function FirstRunHint() {
  const [show, setShow] = useState(false);
  useEffect(() => {
    try {
      setShow(localStorage.getItem(KEY) !== "1");
    } catch {
      setShow(true);
    }
  }, []);
  if (!show) return null;
  const dismiss = () => {
    setShow(false);
    try {
      localStorage.setItem(KEY, "1");
    } catch {
      /* ignore */
    }
  };
  return (
    <p className="mt-4 flex w-fit items-center gap-1 rounded-control border border-line bg-surface-1 py-0.5 pr-0.5 pl-3 text-meta text-fg-2 motion-safe:animate-fade-in">
      New here?{" "}
      <a href="/judge" className="rounded-control text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2">
        Verify a round in 60 s
      </a>
      <button
        type="button"
        onClick={dismiss}
        aria-label="Dismiss hint"
        className="ml-1 inline-flex size-11 cursor-pointer items-center justify-center rounded-control text-fg-3 hover:bg-surface-2 hover:text-fg-1"
      >
        <X aria-hidden weight="regular" className="size-4" />
      </button>
    </p>
  );
}
