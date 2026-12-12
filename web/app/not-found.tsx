import { ArrowLeft, MagnifyingGlass } from "@phosphor-icons/react/dist/ssr";
import { SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";

/** Any unknown path, and round ids that aren't whole numbers (/rounds/abc). */
export default function NotFound() {
  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10">
      <SiteHeader />
      <main className="flex flex-col gap-6 pt-16 pb-24">
        <p className="eyebrow">404 · not found</p>
        <div className="flex items-start gap-4">
          <span className="mt-1 inline-flex size-11 shrink-0 items-center justify-center rounded-panel border border-line-strong bg-surface-1 text-fg-2">
            <MagnifyingGlass aria-hidden weight="regular" className="size-5" />
          </span>
          <h1 className="text-h2 font-semibold tracking-tight text-fg-1 sm:text-h1">Nothing here</h1>
        </div>
        <p className="max-w-[56ch] text-lead text-fg-2">
          Rounds live at <code className="font-mono text-fg-1">/rounds/N</code>, where N is a whole number. The scoreboard
          links every recent one.
        </p>
        <a href="/" className={controlClass("ghost", "w-full sm:w-fit")}>
          <ArrowLeft aria-hidden weight="regular" className="size-4" />
          Scoreboard
        </a>
      </main>
    </div>
  );
}
