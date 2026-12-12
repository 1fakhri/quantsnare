import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { forgetFeedFailures } from "@/lib/data";
import { nextCache } from "@/test/nextCache";

// Next's cache isn't there outside Next: test/nextCache.ts stands in for unstable_cache
vi.mock("next/cache", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  unstable_cache: (await import("@/test/nextCache")).unstableCacheStandIn,
}));

beforeEach(() => {
  nextCache.reset();
  forgetFeedFailures();
});

afterEach(() => {
  cleanup();
});

// jsdom has no matchMedia; framer-motion's reduced-motion hook and our components query it
if (typeof window !== "undefined" && !window.matchMedia) {
  window.matchMedia = (query: string) =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList;
}
