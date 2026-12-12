import { GithubLogo } from "@phosphor-icons/react/dist/ssr";
import { shortKey } from "@/lib/format";
import { REPO_LABEL, REPO_PUBLIC, REPO_URL } from "@/lib/repo";
import { CopyInline } from "./CopyInline";
import { Freshness } from "./Freshness";
import { StagedMark } from "./StagedCommand";


type SiteFooterProps = {
  netuid?: number;
  validatorSs58?: string | null;
  /** index.json updated_at */
  updatedAt?: string;
  /** Server render time (kept for callers; staleness is the header banner's job). */
  nowMs: number;
};

/** netuid · validator hotkey (copy) · repo (STAGED until public) · data freshness · built with Claude Code. */
export function SiteFooter({ netuid, validatorSs58, updatedAt }: SiteFooterProps) {
  return (
    <footer className="flex flex-col gap-4 border-t border-line py-8 text-meta text-fg-3 md:flex-row md:flex-wrap md:items-center md:gap-x-8">
      {netuid !== undefined && <span className="font-mono">netuid {netuid}</span>}
      {validatorSs58 && (
        <span className="flex items-center gap-2">
          <span>validator</span>
          <CopyInline value={validatorSs58} display={shortKey(validatorSs58)} label="validator hotkey" />
        </span>
      )}
      {REPO_PUBLIC ? (
        <a
          href={REPO_URL}
          className="-mx-2 inline-flex min-h-11 w-fit items-center gap-2 rounded-control px-2 text-fg-2 hover:bg-surface-2 hover:text-fg-1"
        >
          <GithubLogo aria-hidden weight="regular" className="size-4" />
          {REPO_LABEL}
        </a>
      ) : (
        // private until submission: a link would 404 for every judge
        <span className="inline-flex min-h-11 w-fit items-center gap-2" title="The repo goes public at submission">
          <GithubLogo aria-hidden weight="regular" className="size-4" />
          {REPO_LABEL}
          <StagedMark />
        </span>
      )}
      {updatedAt && <Freshness updatedAt={updatedAt} />}
      <span className="md:ml-auto">Built with Claude Code</span>
    </footer>
  );
}
