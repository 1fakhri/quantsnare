import { Skeleton } from "@/components/Skeleton";

/** Skeletons shaped like the scoreboard: hero number + CTA on the left, pill + 4x5 strip, table rows. */
export default function Loading() {
  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10" aria-busy="true">
      <span className="sr-only" role="status">
        Loading the latest round…
      </span>
      <div className="flex min-h-16 items-center border-b border-line">
        <Skeleton className="h-6 w-32" />
      </div>
      <div className="grid grid-cols-1 gap-12 pt-12 pb-16 md:pt-16 md:pb-24 xl:grid-cols-12 xl:gap-10">
        <div className="flex flex-col gap-4 xl:col-span-7">
          <Skeleton className="h-4 w-96 max-w-full" />
          <Skeleton className="h-11 w-[30rem] max-w-full" />
          <Skeleton className="h-11 w-72 max-w-full" />
          <Skeleton className="mt-6 h-[clamp(3rem,7vw,5.5rem)] w-72 max-w-full" />
          <Skeleton className="h-6 w-[26rem] max-w-full" />
          <Skeleton className="mt-6 h-52 w-full max-w-xl rounded-panel" />
        </div>
        <div className="flex flex-col gap-4 xl:col-span-5">
          <Skeleton className="h-8 w-64 max-w-full rounded-pill" />
          <div className="grid grid-cols-4 gap-2">
            {Array.from({ length: 20 }, (_, i) => (
              <div key={i} data-skeleton="tile">
                <Skeleton className="aspect-[1/1.05] w-full" />
              </div>
            ))}
          </div>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-6 border-t border-line py-16 md:py-24 lg:grid-cols-12 lg:gap-10">
        <div className="flex flex-col gap-3 lg:col-span-4">
          <Skeleton className="h-7 w-56" />
          <Skeleton className="h-4 w-72 max-w-full" />
        </div>
        <div className="overflow-hidden rounded-panel border border-line bg-surface-1 lg:col-span-8">
          {Array.from({ length: 4 }, (_, i) => (
            <div
              key={i}
              data-skeleton="row"
              className="flex items-center justify-between gap-4 border-b border-line px-5 py-4 last:border-0"
            >
              <Skeleton className="h-4 w-36" />
              <Skeleton className="h-6 w-28" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
