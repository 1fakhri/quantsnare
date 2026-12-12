/**
 * Stand-in for Next's cache behind `unstable_cache` in vitest (wired in vitest.setup.ts).
 * "passthrough" (the default, reset before each test): run the function every time.
 * "store": one entry per key, whatever the value (a missing document included), until cleared, as
 * Next does until a tag the entry carries is revalidated; a throw is not stored, as in Next.
 */
export const nextCache = {
  mode: "passthrough" as "passthrough" | "store",
  store: new Map<string, unknown>(),
  calls: [] as { key: string; tags: string[]; revalidate: number | false | undefined }[],
  reset() {
    this.mode = "passthrough";
    this.store.clear();
    this.calls.length = 0;
  },
};

export function unstableCacheStandIn<T>(
  cb: () => Promise<T>,
  keyParts: string[] = [],
  opts: { tags?: string[]; revalidate?: number | false } = {},
) {
  return async (): Promise<T> => {
    const key = keyParts.join("|");
    nextCache.calls.push({ key, tags: opts.tags ?? [], revalidate: opts.revalidate });
    if (nextCache.mode === "passthrough") return cb();
    if (nextCache.store.has(key)) return nextCache.store.get(key) as T;
    const value = await cb();
    nextCache.store.set(key, value);
    return value;
  };
}
