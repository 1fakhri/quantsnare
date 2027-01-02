import { ArrowLeft, ArrowUpRight, CheckCircle, LinkBreak } from "@phosphor-icons/react/dist/ssr";
import type { Metadata } from "next";
import type { ReactNode } from "react";
import { CopyField } from "@/components/CopyField";
import { CopyInline } from "@/components/CopyInline";
import { ErrorBanner } from "@/components/ErrorBanner";
import { SiteFooter } from "@/components/SiteFooter";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { LOCAL_ROUND_NOTE, NoCommandNotice, ReadOnlyCommand } from "@/components/ReadOnlyCommand";
import { API_PATH } from "@/lib/buyerApi";
import { cn } from "@/lib/cn";
import { feedSourceFor } from "@/lib/devFixtures";
import { shortKey } from "@/lib/format";
import liveListFixture from "@/lib/fixtures/verdicts-latest.json";
import {
  API_ERRORS,
  DEFAULT_MODEL,
  DEMO,
  DETECTION_ROUNDS,
  DETECTION_ROWS,
  LOCAL_MINER_COMMAND,
  PY_VERIFY_SNIPPET,
  REQUEST_HEADERS,
  SIGNED_PAYLOAD_LINES,
  TESTNET_MINER,
  TS_VERIFY_SNIPPET,
  apiExampleBody,
  callApiCommand,
  callApiExpected,
  expectedPairs,
  hashCheckCommand,
  hashCheckExpected,
} from "@/lib/judgeDocs";
import { explorerBlockUrl, explorerSubnetUrl, networkLabel, uvxVerifyCommand } from "@/lib/round";
import type { Scoreboard } from "@/lib/schema";
import { REPO_URL } from "@/lib/repo";
import { TESTNET } from "@/lib/deployment";
import { roundRange } from "@/lib/scope";
import { isLocalNetwork } from "@/lib/status";

const WORDS = ["no", "one", "two", "three", "four", "five"];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/** Nothing round-bound to copy before the first reveal. */
const NO_ROUND = "Available after the first reveal";

/*
 * ISR like `/`: re-render at most every 5 min from the read cache (no Blob read). Reads the cached
 * scoreboard (index.json, the latest revealed round, verdicts/latest.json); see lib/data.ts.
 * With zero revealed rounds every step renders with placeholders.
 */
export const revalidate = 300;

export const metadata: Metadata = { title: "Verify it yourself · Quantsnare" };

const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";
const PLACEHOLDER_VALIDATOR = "<validator ss58>";

/** "local": the data behind that item ran on a local chain, so no public chain can confirm it. */
type Live = "live" | "local";

/** Everything the page shows, from the scoreboard (or placeholders before the first reveal). */
function judgeModel(sb: Scoreboard | null) {
  const round = sb?.latestRevealed ?? null;
  const list = sb?.verdicts ?? null;
  // the subnet as it is now (index.json); with no documents yet, the testnet deployment
  const chainUrl = sb?.index.network ?? TESTNET.network;
  const local = !!sb && (sb.localChain || isLocalNetwork(chainUrl));
  const netuid = sb?.index.netuid ?? TESTNET.netuid;
  // the round under check names its own chain: it can be a local one from before the testnet deploy
  const roundChain = round?.network ?? chainUrl;
  return {
    round,
    roundId: round?.id ?? null,
    netuid,
    network: local ? "local chain" : networkLabel(chainUrl),
    subnetUrl: local ? null : explorerSubnetUrl(chainUrl, netuid),
    local,
    roundChain,
    roundNetuid: round?.netuid ?? netuid,
    roundLocal: isLocalNetwork(roundChain),
    validator: list?.validatorSs58 ?? round?.validator_ss58 ?? null,
    model: list?.payload.model ?? round?.plan.model ?? DEFAULT_MODEL,
    list,
    paused: sb?.status === "paused_credit",
  };
}

export default async function JudgePage({ searchParams }: PageProps<"/judge">) {
  // dev-only ?fixture=; in production searchParams is never read, so the route stays static
  const { feed, fixture } = await feedSourceFor(searchParams);
  const sb = await feed.getScoreboard();
  const m = judgeModel(sb);
  const scope = sb ? (await feed.getHistory(sb.index)).scope : null;
  const limits = scope?.local.length ? [...KNOWN_LIMITS, earlierRounds(roundRange(scope.local, scope.current))] : KNOWN_LIMITS;
  const nowMs = Date.now();
  const n = m.roundId ?? 1;
  // before the first reveal the commands show a placeholder (never copyable); a bad value shows none
  const cli = m.validator
    ? uvxVerifyCommand(m.roundChain, n, m.validator)
    : `quantsnare verify --round ${n} --validator ${PLACEHOLDER_VALIDATOR}`;
  const apiCall = m.validator ? callApiCommand(m.validator) : `uv run call_api.py --receiver ${PLACEHOLDER_VALIDATOR}`;
  const commitUrl = explorerBlockUrl(m.roundChain, m.round?.plan_commit_block);
  // the five steps' states, so the H1 counts only what a judge can run (UI gate 1 minor)
  const states: Live[] = [m.local ? "local" : "live", m.roundLocal ? "local" : "live", "live", "live", "live"];
  const live = states.filter((s) => s === "live").length;
  const checks = `${WORDS[live]} ${live === 1 ? "check runs" : "checks run"} now`;
  const off = m.roundId === null ? NO_ROUND : undefined;

  return (
    <div className={CONTAINER}>
      <SiteHeader
        current="judge"
        badge={
          <>
            {fixture && (
              <span className="inline-flex h-7 items-center rounded-pill border border-dashed border-fg-3 px-3 font-mono text-label tracking-[0.08em] text-fg-2">
                FIXTURE · synthetic data
              </span>
            )}
            {m.local && <LocalChainBadge />}
          </>
        }
        meta={`netuid ${m.netuid}`}
        stale={sb ? { updatedAt: sb.index.updated_at, renderedAtMs: nowMs } : undefined}
      />
      <nav aria-label="Breadcrumb" className="pt-6">
        <a
          href="/"
          className="-mx-2 inline-flex min-h-11 items-center gap-2 rounded-control px-2 text-meta text-fg-2 hover:bg-surface-2 hover:text-fg-1"
        >
          <ArrowLeft aria-hidden weight="regular" className="size-4" />
          Scoreboard
        </a>
      </nav>

      <main>
        {m.roundId === null && (
          <ErrorBanner
            tone="notice"
            className="mt-6"
            title="No round has been revealed yet."
            detail={`The checks below fill in the round number and hashes after the first reveal. Until then the API answers 503 no_revealed_round.`}
          />
        )}
        {m.paused && (
          <ErrorBanner
            tone="notice"
            className="mt-6"
            title="Rounds are paused: the audit credit ran out."
            detail={`Round ${m.roundId ?? "—"} below stays checkable. New rounds start once credit is topped up.`}
          />
        )}

        {/* ------------------------------------------------------------ hero: 7/5 at xl */}
        <section className="grid grid-cols-1 gap-10 pt-8 pb-14 md:pb-20 xl:grid-cols-12 xl:gap-10">
          <div className="flex min-w-0 flex-col xl:col-span-7">
            <p className="eyebrow">
              For hackathon judges · {m.model} · {m.network} netuid {m.netuid}
            </p>
            <h1 className="mt-4 text-h2 font-semibold tracking-tight text-balance text-fg-1 sm:text-h1">
              Verify it yourself: {checks}
            </h1>
            <p data-testid="judge-lede" className="mt-5 max-w-[60ch] text-pretty text-lead text-fg-2">
              The plan-hash check below takes under a minute.{" "}
              {live === 5 ? "" : `${cap(WORDS[5 - live])} ${5 - live === 1 ? "needs" : "need"} a public chain, and this data ran on a local one. `}
              Each round&apos;s plan is hashed and committed before any probe runs, miners&apos; verdicts stay sealed
              until it reveals, and the buyer list is signed by the validator. Nothing here needs an account
              {m.local ? "." : "; only joining testnet in step 5 needs a wallet."}
            </p>
            <div className="mt-8 min-w-0">
              <CopyField
                primary
                label={m.roundId === null ? "Recompute a round's plan hash" : `Recompute round ${n}'s plan hash`}
                buttonLabel="Copy verify command"
                disabled={off}
                value={hashCheckCommand(n)}
                secondary={
                  m.roundId !== null && (
                    <a href={`/rounds/${n}`} className={linkButton}>
                      Or check it in the browser →
                    </a>
                  )
                }
              />
              <Expected className="mt-3">
                <span className="break-all">{hashCheckExpected(m.round?.plan_hash)}</span>
              </Expected>
            </div>
          </div>

          <aside aria-labelledby="live-now" className="min-w-0 self-start rounded-panel border border-line bg-surface-1 xl:col-span-5">
            <h2 id="live-now" className="eyebrow border-b border-line px-5 py-3">
              What is live now
            </h2>
            <ul className="flex flex-col divide-y divide-line">
              <ScopeRow state="live" what="Round feed: public JSON at /data, from the site's cache of the validator's store" />
              <ScopeRow state="live" what="Plan commit before probing, sealed verdicts, reveal" />
              <ScopeRow state="live" what="Signed buyer API (btauth/1) and signed verdict list" />
              <ScopeRow
                state={m.local ? "local" : "live"}
                what={
                  m.local ? (
                    "Chain: a local subtensor"
                  ) : (
                    <>
                      Chain: Bittensor {m.network}, netuid {m.netuid}
                      {m.subnetUrl && (
                        <>
                          {" · "}
                          <a href={m.subnetUrl} className={inlineLink}>
                            subnet on taostats
                          </a>
                        </>
                      )}
                    </>
                  )
                }
              />
              <ScopeRow state="live" what="Public repo: the subnet code, the quantsnare CLI and the miner quickstart" />
            </ul>
          </aside>
        </section>

        <Detection />

        {/* ------------------------------------------------------------ checklist */}
        <section aria-labelledby="checklist" className="border-t border-line py-14 md:py-20">
          <h2 id="checklist" className="text-h3 font-medium tracking-tight text-fg-1">
            Five checks
          </h2>
          <p className="mt-3 max-w-[60ch] text-meta text-fg-2">
            Each comes with the output to expect.{live < 5 ? " Steps marked local chain can't be checked against a public chain." : ""}
          </p>
          <ol className="mt-10 flex flex-col">
            <Step
              n={1}
              state={states[0]}
              title="Find the subnet on the chain"
              body={
                m.local
                  ? "This subnet runs on a local chain, which has no public explorer. These are the identities every document below is tied to."
                  : `Bittensor ${m.network}, netuid ${m.netuid}. Open it on taostats and find the validator hotkey.`
              }
            >
              {m.subnetUrl && (
                <a href={m.subnetUrl} className={linkButton}>
                  Open netuid {m.netuid} on taostats
                  <ArrowUpRight aria-hidden weight="regular" className="size-4" />
                </a>
              )}
              <div className={cn("rounded-panel border border-line-strong px-4 py-3 text-meta text-fg-2", m.local && "border-dashed")}>
                <p>
                  <span className="eyebrow">netuid</span> <span className="font-mono text-fg-1">{m.netuid}</span>
                  <span className="mx-2 text-fg-3">·</span>
                  <span className="eyebrow">network</span> <span className="font-mono text-fg-1">{m.network}</span>
                </p>
                <p className="mt-1 flex flex-wrap items-center gap-x-2">
                  <span className="eyebrow">validator</span>
                  {m.validator ? (
                    <CopyInline value={m.validator} display={shortKey(m.validator)} label="validator hotkey" />
                  ) : (
                    <span className="font-mono">—</span>
                  )}
                </p>
              </div>
              <Expected>
                {`netuid ${m.netuid}, validator ${m.validator ? shortKey(m.validator) : "hotkey"} with a validator permit`}
              </Expected>
            </Step>

            <Step
              n={2}
              state={states[1]}
              title={`Match the plan commitment to round ${m.roundId ?? "N"}'s hash`}
              body={
                <>
                  Before probing, the validator commits sha256(plan) to the chain (channel 0
                  {m.round?.plan_commit_block != null ? `, block ${m.round.plan_commit_block}` : ""}). The commitment
                  stored at that block must equal this hash
                  {m.roundLocal ? `. ${LOCAL_ROUND_NOTE}` : "; step 3's CLI reads it for you."}
                </>
              }
            >
              <CopyField label={`Round ${m.roundId ?? "N"} · committed plan hash`} value={m.round?.plan_hash ?? "<plan_hash of round N>"} disabled={off} />
              {commitUrl && (
                <a href={commitUrl} className={linkButton}>
                  Open block {m.round?.plan_commit_block} on taostats
                  <ArrowUpRight aria-hidden weight="regular" className="size-4" />
                </a>
              )}
              <Expected>{`commitment on netuid ${m.roundNetuid} by ${m.validator ? shortKey(m.validator) : "the validator"} = the same 64 hex chars`}</Expected>
            </Step>

            <Step
              n={3}
              state={states[2]}
              title="Recompute the plan hash"
              body={
                <>
                  The revealed plan is public; its sha256 must be the committed hash. <code className="font-mono text-fg-1">uvx quantsnare verify</code> also
                  reads the chain
                  {m.roundLocal
                    ? ". This round ran on a local chain that only the operator can reach, so use the curl + sha256 check."
                    : " (it needs Linux, macOS or WSL). A public node prunes old state, so check a recent round: for an older one it may print UNVERIFIABLE (never MISMATCH)."}{" "}
                  Documents are served from the site&apos;s cache of the validator&apos;s public store.
                </>
              }
            >
              <CopyField label="curl + sha256 (runs now)" value={hashCheckCommand(n)} disabled={off} />
              {cli === null ? (
                <NoCommandNotice />
              ) : m.roundLocal ? (
                <ReadOnlyCommand label="quantsnare CLI" value={cli} />
              ) : (
                <CopyField label="quantsnare CLI" value={cli} disabled={off} />
              )}
              <Expected label="Expected from curl + sha256">
                <span className="break-all">{hashCheckExpected(m.round?.plan_hash)}</span>
              </Expected>
            </Step>

            <Step
              n={4}
              state={states[3]}
              title="Call the signed API with the demo hotkey"
              body={
                <>
                  <a href="/call_api.py" className="text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2">
                    call_api.py
                  </a>{" "}
                  signs the request with the public demo hotkey <span className="font-mono text-fg-1">{DEMO.uri}</span>, checks the
                  validator&apos;s signature over the exact bytes, and prints the ignore list. Needs{" "}
                  <span className="font-mono text-fg-1">uv</span> on Linux, macOS or WSL (the bittensor SDK has no Windows wheel).
                </>
              }
            >
              {apiCall === null ? (
                <NoCommandNotice />
              ) : (
                <CopyField label="Signed API call" value={apiCall} disabled={m.validator ? undefined : NO_ROUND} />
              )}
              <ExpectedOutput text={callApiExpected(m.list?.payload ?? null, m.list?.validatorSs58 ?? null)} />
            </Step>

            <Step
              n={5}
              id="run-a-miner"
              state={states[4]}
              title="Run the reference miner"
              body={
                <>
                  {!m.local && (
                    <>
                      Join netuid {TESTNET.netuid} and be scored on the same hidden faults as our miners. You need Linux,
                      macOS or WSL with a public IPv4 address and one open TCP port, git, uv and a little testnet TAO.{" "}
                    </>
                  )}
                  The{" "}
                  <a href={`${REPO_URL}#run-a-miner`} className={inlineLink}>
                    README
                  </a>{" "}
                  has the full instructions{m.local ? "" : ", including where to get TAO and when to expect a score"}.{" "}
                  {m.local ? "This" : "The local chain"} needs only git and Docker; the first build takes a few minutes.
                </>
              }
            >
              {!m.local && (
                <>
                  <CopyField label="1. Install and create a wallet" value={TESTNET_MINER.install} />
                  <CopyField label="2. Register (spends testnet TAO)" value={TESTNET_MINER.register} />
                  <CopyField label="3. Start, with your server's IP as QS_PUBLIC_IP" value={TESTNET_MINER.start} />
                  <Expected className="mb-5">{"served axon <your ip>:8091"}</Expected>
                </>
              )}
              <CopyField label="On your own local chain (Docker, no TAO)" value={LOCAL_MINER_COMMAND} />
              <Expected>{"ok: register miner-9   (bootstrap)\nINFO quantsnare.cli: miner miner-1 (reference) <ss58> on <ip>:8091\nINFO quantsnare.cli: served axon <ip>:8091"}</Expected>
            </Step>
          </ol>
        </section>

        {/* ------------------------------------------------------------ API docs */}
        <ApiDocs list={m.list} model={m.model} />

        {/* ------------------------------------------------------------ known limits */}
        <section aria-labelledby="limits" className="grid grid-cols-1 gap-6 border-t border-line py-14 md:py-20 lg:grid-cols-12 lg:gap-10">
          <div className="lg:col-span-4">
            <h2 id="limits" className="text-h3 font-medium tracking-tight text-fg-1">
              Known limits
            </h2>
            <p className="mt-3 max-w-[42ch] text-meta text-fg-2">What this build does not claim.</p>
          </div>
          <dl className="flex flex-col divide-y divide-line rounded-panel border border-line bg-surface-1 lg:col-span-8">
            {limits.map((l) => (
              <div key={l.term} className="px-5 py-3.5">
                <dt className="text-meta font-medium text-fg-1">{l.term}</dt>
                <dd className="mt-1 text-meta text-fg-2">{l.body}</dd>
              </div>
            ))}
          </dl>
        </section>
      </main>
      <SiteFooter netuid={m.netuid} validatorSs58={m.validator} updatedAt={sb?.index.updated_at} nowMs={nowMs} />
    </div>
  );
}

const linkButton =
  "-mx-2 inline-flex min-h-11 w-fit items-center gap-2 rounded-control px-2 text-meta text-fg-1 underline decoration-line-strong underline-offset-4 hover:bg-surface-2 hover:decoration-fg-2";

const inlineLink = "text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2";

const KNOWN_LIMITS: { term: string; body: string }[] = [
  {
    term: "Public mirror",
    body: "The same signed list is public at /data/verdicts/latest.json. The API exists to show btauth/1 caller auth and a signed response, not to gate secret data.",
  },
  {
    term: "Proxied documents",
    body: "The public documents under /data are served from the site's cache of the validator's store, so they can trail a new round by a few minutes. The store origin is not published, to protect its free-tier read quota.",
  },
  {
    term: "Nonce store per instance",
    body: "Replays are refused per server instance, so a replay to a different instance inside the 30 s window is possible. The data is public and read-only.",
  },
  {
    term: "Demo hotkey",
    body: "Its key is public by design, so it is limited per IP only (30 per 15 min per hotkey and IP, 120 per IP), never per hotkey, so nobody can lock judges out.",
  },
  {
    term: "Withheld family",
    body: "One mutation family stays out of the repo; its name and parameters are disclosed in each reveal. The mitigation is rotation.",
  },
  {
    term: "Demo miners",
    body: "All 9 demo miners run on one host, at a private address only that host's validator can reach. They are a demo cast, not independent operators.",
  },
];

/** Shown only when the index still lists local-chain rounds, numbered from their documents. */
const earlierRounds = (range: string) => ({
  term: "Earlier rounds",
  body: `${range} ran on a local chain, before the subnet moved to testnet. While the 50-round index lists them they can be checked with curl + sha256, but not against a public chain.`,
});

/* ------------------------------------------------------------------ pieces */

function ScopeRow({ state, what }: { state: Live; what: ReactNode }) {
  return (
    <li className="flex items-start justify-between gap-4 px-5 py-3">
      <span className="text-meta text-fg-2">{what}</span>
      <StateTag state={state} />
    </li>
  );
}

/** LIVE / LOCAL CHAIN: icon + label (never colour alone); no status colours (those are for verdicts). */
function StateTag({ state }: { state: Live }) {
  return state === "live" ? (
    <span data-state-tag className="inline-flex h-6 w-fit shrink-0 items-center gap-1.5 rounded-control bg-surface-2 pr-2 pl-1.5 font-mono text-label tracking-[0.08em] text-fg-1">
      <CheckCircle aria-hidden weight="regular" className="size-3.5" />
      LIVE
    </span>
  ) : (
    <span data-state-tag className="inline-flex h-6 w-fit shrink-0 items-center gap-1.5 rounded-control border border-dashed border-fg-3 pr-2 pl-1.5 font-mono text-label tracking-[0.08em] text-fg-2">
      <LinkBreak aria-hidden weight="regular" className="size-3.5" />
      LOCAL CHAIN
    </span>
  );
}

function Step({ n, id, state, title, body, children }: { n: number; id?: string; state: Live; title: string; body: ReactNode; children: ReactNode }) {
  return (
    <li id={id} className="grid scroll-mt-6 grid-cols-1 gap-5 border-t border-line py-8 first:border-t-0 first:pt-0 lg:grid-cols-12 lg:gap-10">
      <div className="flex gap-4 lg:col-span-5">
        <span aria-hidden className="mt-0.5 font-mono text-lead text-fg-3 tabular-nums">
          {String(n).padStart(2, "0")}
        </span>
        <div className="min-w-0">
          {/* the badge always sits on its own line above the title (UI gate 1 minor) */}
          <StateTag state={state} />
          <h3 className="mt-2 text-lead font-medium text-fg-1">
            <span className="sr-only">Step {n}: </span>
            {title}
          </h3>
          <p className="mt-2 max-w-[52ch] text-pretty text-meta text-fg-2">{body}</p>
        </div>
      </div>
      <div className="flex min-w-0 flex-col gap-3 lg:col-span-7">{children}</div>
    </li>
  );
}

function Expected({ children, className, label = "Expected" }: { children: ReactNode; className?: string; label?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <p className="eyebrow">{label}</p>
      <pre className="mt-1.5 overflow-x-auto rounded-control border border-line bg-bg px-3 py-2 font-mono text-label leading-relaxed whitespace-pre-wrap break-words text-fg-2">
        {children}
      </pre>
    </div>
  );
}

/** Step 4's output: the padded columns at md and up; a 2-column definition list below md. */
function ExpectedOutput({ text }: { text: string }) {
  return (
    <>
      <Expected className="max-md:hidden">{text}</Expected>
      <div className="min-w-0 md:hidden">
        <p className="eyebrow">Expected</p>
        <dl data-testid="expected-pairs" className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 rounded-control border border-line bg-bg px-3 py-2 font-mono text-label leading-relaxed">
          {expectedPairs(text).map((p, i) => (
            <div key={i} className="contents">
              <dt className={cn("text-fg-3", p.indent && "pl-2 text-fg-2", !p.k && "hidden")}>{p.k}</dt>
              <dd className={cn("min-w-0 text-fg-2 [overflow-wrap:anywhere]", !p.k && "col-span-2")}>{p.v}</dd>
            </div>
          ))}
        </dl>
      </div>
    </>
  );
}

/** What the network catches and misses, right under the hero. The misses get the same type as the catches. */
function Detection() {
  const head = "px-5 py-2.5 font-mono text-label font-normal tracking-[0.08em] text-fg-3 uppercase";
  return (
    <section aria-labelledby="detection" className="grid grid-cols-1 gap-6 border-t border-line py-14 md:py-20 lg:grid-cols-12 lg:gap-10">
      <div className="lg:col-span-4">
        <h2 id="detection" className="text-h3 font-medium tracking-tight text-balance text-fg-1">
          What it catches and what it misses
        </h2>
        <p className="mt-3 max-w-[42ch] text-pretty text-meta text-fg-2">
          How often the miners&apos; combined answer flagged an endpoint as degraded in testnet rounds{" "}
          <span className="whitespace-nowrap">{DETECTION_ROUNDS}</span>. Newer rounds aren&apos;t counted here. Real
          providers aren&apos;t scored, because nobody knows for certain what they serve.
        </p>
        <a href={`${REPO_URL}/blob/main/evidence/testnet-803/ROUNDS.md`} className={cn(linkButton, "mt-2")}>
          Round by round, in the repo
          <ArrowUpRight aria-hidden weight="regular" className="size-4" />
        </a>
      </div>
      <div className="min-w-0 self-start overflow-hidden rounded-panel border border-line bg-surface-1 lg:col-span-8">
        <table className="w-full text-left text-meta">
          <caption className="sr-only">How often each kind of endpoint was flagged as degraded, testnet rounds {DETECTION_ROUNDS}</caption>
          <thead>
            <tr className="border-b border-line">
              <th scope="col" className={head}>
                Endpoint
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                Flagged
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {DETECTION_ROWS.map((r) => (
              <tr key={r.what}>
                <th scope="row" className="px-5 py-3 font-normal text-fg-1">
                  <span className="block text-balance">{r.what}</span>
                  <span className="mt-0.5 block text-pretty text-fg-2 [overflow-wrap:anywhere]">{r.note}</span>
                </th>
                <td className="px-5 py-3 text-right align-top font-mono whitespace-nowrap text-fg-1 tabular-nums">{r.flagged}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function ApiDocs({ list, model }: { list: Scoreboard["verdicts"]; model: string }) {
  const example = list
    ? apiExampleBody({ payload_json: list.payloadJson, signature_hex: list.signatureHex, validator_ss58: list.validatorSs58 })
    : apiExampleBody(liveListFixture);
  return (
    <section aria-labelledby="api" className="grid grid-cols-1 gap-6 border-t border-line py-14 md:py-20 lg:grid-cols-12 lg:gap-10">
      {/* C8: the long right column would leave a dead gutter: the heading, lede and a mini table
          of contents stick beside it */}
      <div data-sticky className="lg:sticky lg:top-6 lg:col-span-4 lg:self-start">
        <h2 id="api" className="text-h3 font-medium tracking-tight text-fg-1">
          Signed buyer API
        </h2>
        <p className="mt-3 max-w-[42ch] text-pretty text-meta text-fg-2">
          <span className="font-mono text-fg-1">
            GET {API_PATH}?model={model}
          </span>{" "}
          returns the validator&apos;s signed verdict list. Callers sign with btauth/1: any hotkey registered on the
          subnet, or the public demo hotkey <span className="font-mono text-fg-1">{shortKey(DEMO.ss58)}</span> (
          <span className="font-mono">{DEMO.uri}</span>). Verify the response with the snippets, never by trusting this
          site.
        </p>
        <nav aria-label="Signed buyer API sections" className="mt-6">
          <ul className="flex flex-wrap gap-x-1 gap-y-0 lg:flex-col">
            {[
              ["Headers", "api-headers"],
              ["Response", "api-response"],
              ["Errors", "api-errors"],
              ["Verify", "api-verify"],
            ].map(([label, id]) => (
              <li key={id}>
                <a href={`#${id}`} className={linkButton}>
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
      </div>
      <div className="flex min-w-0 flex-col gap-6 lg:col-span-8">
        <DocBlock id="api-headers" title="Request headers">
          <dl className="divide-y divide-line">
            {REQUEST_HEADERS.map((h) => (
              <div key={h.name} className="grid grid-cols-1 gap-1 px-5 py-2.5 sm:grid-cols-[15rem_1fr] sm:gap-4">
                <dt className="font-mono text-label text-fg-1">{h.name}</dt>
                <dd className="text-meta text-fg-2">{h.value}</dd>
              </div>
            ))}
          </dl>
          <div className="border-t border-line px-5 py-3">
            <p className="eyebrow">Signed payload (8 lines, UTF-8)</p>
            <pre className="mt-1.5 font-mono text-label leading-relaxed whitespace-pre-wrap text-fg-2 [overflow-wrap:anywhere]">
              {SIGNED_PAYLOAD_LINES.join("\n")}
            </pre>
          </div>
        </DocBlock>

        <DocBlock id="api-response" title={`200 · ${list ? `the live list (round ${list.payload.round_id})` : "example (a real signed list)"}`}>
          {/* M13: wraps at full height, never clipped inside a scroll box */}
          <pre className="px-5 py-4 font-mono text-label leading-relaxed whitespace-pre-wrap text-fg-1 [overflow-wrap:anywhere]">
            {JSON.stringify(example, null, 2)}
          </pre>
          <p className="border-t border-line px-5 py-3 text-meta text-fg-2">
            <span className="font-mono text-fg-1">payload_json</span> is the signed string, byte for byte as the validator
            signed it. <span className="font-mono text-fg-1">payload</span> is its parse and{" "}
            <span className="font-mono text-fg-1">ignore</span> the flagged slugs derived from it; neither is signed.
          </p>
        </DocBlock>

        <DocBlock id="api-errors" title="Errors">
          <table className="w-full text-left text-meta">
            <caption className="sr-only">Error responses: status, error code, when</caption>
            <thead className="sr-only sm:not-sr-only">
              <tr className="border-b border-line">
                <th scope="col" className="px-5 py-2.5 font-mono text-label font-normal tracking-[0.08em] text-fg-3 uppercase">
                  Status
                </th>
                <th scope="col" className="px-5 py-2.5 font-mono text-label font-normal tracking-[0.08em] text-fg-3 uppercase">
                  error
                </th>
                <th scope="col" className="px-5 py-2.5 font-mono text-label font-normal tracking-[0.08em] text-fg-3 uppercase">
                  When
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {API_ERRORS.map((e) => (
                <tr key={e.code} className="flex flex-col gap-1 px-5 py-2.5 sm:table-row sm:p-0">
                  <td className="font-mono text-fg-1 tabular-nums sm:px-5 sm:py-2.5 sm:align-top">{e.status}</td>
                  <td className="font-mono text-fg-1 sm:px-5 sm:py-2.5 sm:align-top">{e.code}</td>
                  <td className="text-fg-2 sm:px-5 sm:py-2.5 sm:align-top">{e.when}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="border-t border-line px-5 py-3 text-meta text-fg-2">
            Bodies are JSON <span className="font-mono text-fg-1">{`{"error": "<code>"}`}</span>, generic, and never echo a
            header. Every response is <span className="font-mono text-fg-1">Cache-Control: no-store</span>.
          </p>
        </DocBlock>

        <div id="api-verify" className="grid min-w-0 scroll-mt-6 grid-cols-1 gap-6">
          <CopyField label="Verify the signature · Python" value={PY_VERIFY_SNIPPET} />
          <CopyField label="Verify the signature · TypeScript / Node" value={TS_VERIFY_SNIPPET} />
        </div>
      </div>
    </section>
  );
}

function DocBlock({ id, title, children }: { id?: string; title: string; children: ReactNode }) {
  return (
    <section id={id} aria-label={title} className="min-w-0 scroll-mt-6 overflow-hidden rounded-panel border border-line bg-surface-1">
      <h3 className="eyebrow border-b border-line px-5 py-3">{title}</h3>
      {children}
    </section>
  );
}
