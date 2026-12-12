import { Skeleton } from "@/components/Skeleton";

/** Skeletons shaped like /miners: header + CTA beside the rules panel, the chart frame, table rows. */
export default function MinersLoading() {
  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10" aria-busy="true">
      <span className="sr-only" role="status">
        Loading incentive…
      </span>
      <div className="flex min-h-16 items-center border-b border-line">
        <Skeleton className="h-6 w-32" />
      </div>
      <div className="grid grid-cols-1 gap-10 pt-20 pb-14 xl:grid-cols-12 xl:gap-10">
        <div className="flex flex-col gap-4 xl:col-span-7">
          <Skeleton className="h-4 w-80 max-w-full" />
          <Skeleton className="h-12 w-[30rem] max-w-full" />
          <Skeleton className="h-6 w-[36rem] max-w-full" />
          <Skeleton className="mt-4 h-11 w-40" />
        </div>
        <Skeleton className="h-64 rounded-panel xl:col-span-5" />
      </div>
      <div className="flex flex-col gap-6 border-t border-line py-14">
        <Skeleton className="h-7 w-56" />
        <div data-skeleton="chart" className="overflow-hidden rounded-panel border border-line bg-surface-1">
          <div className="flex gap-3 border-b border-line px-5 py-4">
            {Array.from({ length: 5 }, (_, i) => (
              <Skeleton key={i} className="h-4 w-24" />
            ))}
          </div>
          <Skeleton className="m-5 h-72 rounded-control" />
        </div>
      </div>
      <div className="flex flex-col gap-1.5 border-t border-line py-14">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-11" />
        ))}
      </div>
    </div>
  );
}
