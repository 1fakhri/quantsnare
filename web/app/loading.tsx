import { Skeleton } from "@/components/Skeleton";

/** Skeletons shaped like what loads: eyebrow, headline, hero number, CTA; pill and table rows. */
export default function Loading() {
  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10" aria-busy="true">
      <span className="sr-only" role="status">
        Loading the latest round…
      </span>
      <div className="flex min-h-16 items-center border-b border-line">
        <Skeleton className="h-6 w-32" />
      </div>
      <div className="grid gap-12 py-16 md:py-24 lg:grid-cols-12 lg:gap-10">
        <div className="flex flex-col gap-4 lg:col-span-7">
          <Skeleton className="h-4 w-80 max-w-full" />
          <Skeleton className="h-11 w-[34rem] max-w-full" />
          <Skeleton className="h-11 w-96 max-w-full" />
          <Skeleton className="mt-6 h-[clamp(3rem,7vw,5.5rem)] w-64" />
          <Skeleton className="h-5 w-[28rem] max-w-full" />
          <Skeleton className="mt-6 h-40 w-full max-w-xl rounded-panel" />
        </div>
        <div className="flex flex-col gap-6 lg:col-span-5">
          <Skeleton className="h-8 w-52 rounded-pill" />
          <div className="overflow-hidden rounded-panel border border-line bg-surface-1">
            <div className="border-b border-line px-5 py-4">
              <Skeleton className="h-3 w-40" />
            </div>
            {Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="flex items-center justify-between border-b border-line px-5 py-3 last:border-0">
                <Skeleton className="h-4 w-36" />
                <Skeleton className="h-6 w-24" />
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
