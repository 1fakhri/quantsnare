import { Skeleton } from "@/components/Skeleton";

/** Skeletons shaped like the round view: header, the verify panel beside the timeline, matrix rows. */
export default function RoundLoading() {
  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10" aria-busy="true">
      <span className="sr-only" role="status">
        Loading the round…
      </span>
      <div className="flex min-h-16 items-center border-b border-line">
        <Skeleton className="h-6 w-32" />
      </div>
      <div className="flex flex-col gap-4 pt-12 pb-10">
        <Skeleton className="h-4 w-80 max-w-full" />
        <Skeleton className="h-12 w-64 max-w-full" />
        <Skeleton className="h-5 w-[36rem] max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-8 pb-16 xl:grid-cols-12 xl:gap-10">
        <Skeleton className="h-96 rounded-panel xl:col-span-7" />
        <Skeleton className="h-96 rounded-panel xl:col-span-5" />
      </div>
      <div className="flex flex-col gap-1.5 border-t border-line py-14">
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} data-skeleton="matrix-row" className="grid grid-cols-[9rem_1fr] gap-1.5 sm:grid-cols-[14rem_1fr]">
            <Skeleton className="h-10" />
            <Skeleton className="h-10" />
          </div>
        ))}
      </div>
    </div>
  );
}
