import { ArrowLeft, ArrowUpRight, CheckCircle, Hourglass } from "@phosphor-icons/react/dist/ssr";
import type { Metadata } from "next";
import type { ReactNode } from "react";
import { CopyField } from "@/components/CopyField";
import { CopyInline } from "@/components/CopyInline";
import { ErrorBanner } from "@/components/ErrorBanner";
import { SiteFooter } from "@/components/SiteFooter";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { API_PATH } from "@/lib/buyerApi";
import { cn } from "@/lib/cn";
import { feedSourceFor } from "@/lib/devFixtures";
import { shortKey } from "@/lib/format";
import liveListFixture from "@/lib/fixtures/verdicts-latest.json";
import {
  API_ERRORS,
  DEFAULT_MODEL,
  DEMO,
  PY_VERIFY_SNIPPET,
  REQUEST_HEADERS,
  SIGNED_PAYLOAD_LINES,
  SITE_URL,
  TS_VERIFY_SNIPPET,
  apiExampleBody,
  callApiCommand,
  hashCheckCommand,
} from "@/lib/judgeDocs";
import { networkLabel, verifyCommand } from "@/lib/round";
import type { Scoreboard } from "@/lib/schema";
import { isLocalNetwork } from "@/lib/status";

/*
 * ISR like `/`: re-render at most every 5 min from the data cache (no Blob read). Reads the cached
 * scoreboard (index.json, the latest revealed round, verdicts/latest.json); see lib/data.ts.
 * With zero revealed rounds every step renders with placeholders.
 */
export const revalidate = 300;

export const metadata: Metadata = { title: "Verify in 60 seconds · Quantsnare" };

const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";
const REPO_URL = "https://github.com/1fakhri/quantsnare";
const PLACEHOLDER_VALIDATOR = "<validator ss58>";

type Live = "live" | "staged";

/** Everything the page shows, from the scoreboard (or placeholders before the first reveal). */
function judgeModel(sb: Scoreboard | null) {
  const round = sb?.latestRevealed ?? null;
  const list = sb?.verdicts ?? null;
  const local = sb ? sb.localChain || isLocalNetwork(sb.index.network) : true;
  return {
    round,
    roundId: round?.id ?? null,
    netuid: sb?.index.netuid ?? null,
    network: sb ? (local ? "local chain" : networkLabel(sb.index.network)) : "local chain",
    local,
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
  const nowMs = Date.now();
  const blobBase = (process.env.BLOB_BASE_URL ?? "").replace(/\/+$/, "") || "https://<store>.public.blob.vercel-storage.com";
  const n = m.roundId ?? 1;
  const validator = m.validator ?? PLACEHOLDER_VALIDATOR;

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
        meta={m.netuid !== null ? `netuid ${m.netuid}` : undefined}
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
              For hackathon judges · {m.model} · {m.network}
              {m.netuid !== null ? ` netuid ${m.netuid}` : ""}
            </p>
            <h1 className="mt-4 text-h2 font-semibold tracking-tight text-balance text-fg-1 sm:text-h1">
              Verify it yourself in 60 seconds
            </h1>
            <p className="mt-5 max-w-[60ch] text-pretty text-lead text-fg-2">
              Each round&apos;s plan is hashed and committed before any probe runs, miners&apos; verdicts stay sealed
              until it reveals, and the buyer list is signed by the validator. Nothing here needs an account.
            </p>
            <div className="mt-8 min-w-0">
              <CopyField
                primary
                label={m.roundId === null ? "Recompute a round's plan hash" : `Recompute round ${n}'s plan hash`}
                buttonLabel="Copy verify command"
                value={hashCheckCommand(blobBase, n)}
                secondary={
                  m.roundId !== null && (
                    <a href={`/rounds/${n}`} className={linkButton}>
                      Or check it in the browser →
                    </a>
                  )
                }
              />
              <Expected className="mt-3">
                {m.round ? (
                  <>
                    <span className="break-all">{m.round.plan_hash ?? "—"}</span>
                    {"\n"}MATCH
                  </>
                ) : (
                  "the round's plan_hash, then MATCH"
                )}
              </Expected>
            </div>
          </div>

          <aside aria-labelledby="live-staged" className="min-w-0 self-start rounded-panel border border-line bg-surface-1 xl:col-span-5">
            <h2 id="live-staged" className="eyebrow border-b border-line px-5 py-3">
              What is live now
            </h2>
            <ul className="flex flex-col divide-y divide-line">
              <ScopeRow state="live" what="Round feed: public JSON on Vercel Blob" />
              <ScopeRow state="live" what="Plan commit before probing, sealed verdicts, reveal" />
              <ScopeRow state="live" what="Signed buyer API (btauth/1) and signed verdict list" />
              <ScopeRow
                state={m.local ? "staged" : "live"}
                what={m.local ? "Chain: a local subtensor now; Bittensor testnet next" : `Chain: ${m.network}`}
              />
              <ScopeRow state={m.local ? "staged" : "live"} what="Explorer links (taostats) for the netuid and commits" />
              <ScopeRow state="staged" what="Public repo, the uvx quantsnare CLI and the miner quickstart: private until submission" />
            </ul>
          </aside>
        </section>

        {/* ------------------------------------------------------------ checklist */}
        <section aria-labelledby="checklist" className="border-t border-line py-14 md:py-20">
          <h2 id="checklist" className="text-h3 font-medium tracking-tight text-fg-1">
            Five checks
          </h2>
          <p className="mt-3 max-w-[60ch] text-meta text-fg-2">
            Each has a command to copy and the output to expect. Steps marked staged turn on with the testnet deploy
            and the public repo.
          </p>
          <ol className="mt-10 flex flex-col">
            <Step
              n={1}
              state={m.local ? "staged" : "live"}
              title="Find the subnet on the chain"
              body={
                m.local
                  ? "Local chain: the explorer link appears after the testnet deploy. Until then, these are the identities every document below is tied to."
                  : "Open the netuid on taostats and note the validator hotkey."
              }
            >
              {m.local ? (
                <div className="rounded-panel border border-dashed border-line-strong px-4 py-3 text-meta text-fg-2">
                  <p>
                    <span className="eyebrow">netuid</span>{" "}
                    <span className="font-mono text-fg-1">{m.netuid ?? "—"}</span>
                    <span className="mx-2 text-fg-3">·</span>
                    <span className="eyebrow">network</span> <span className="font-mono text-fg-1">local chain</span>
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
              ) : (
                <a href={`https://test.taostats.io/subnets/netuid-${m.netuid}/`} className={linkButton}>
                  Open netuid {m.netuid} on taostats
                  <ArrowUpRight aria-hidden weight="regular" className="size-4" />
                </a>
              )}
              <Expected>
                {`netuid ${m.netuid ?? "N"}, validator ${m.validator ? shortKey(m.validator) : "hotkey"} with a validator permit`}
              </Expected>
            </Step>

            <Step
              n={2}
              state={m.local ? "staged" : "live"}
              title={`Match the plan commitment to round ${m.roundId ?? "N"}'s hash`}
              body={
                <>
                  Before probing, the validator commits sha256(plan) to the chain (channel 0
                  {m.round?.plan_commit_block != null ? `, block ${m.round.plan_commit_block}` : ""}). Its latest
                  commitment must equal this hash.
                  {m.local ? " On the local chain only the operator's node can show it; on testnet it is the commit extrinsic on taostats." : ""}
                </>
              }
            >
              <CopyField label={`Round ${m.roundId ?? "N"} · committed plan hash`} value={m.round?.plan_hash ?? "<plan_hash of round N>"} />
              <Expected>{`commitment on netuid ${m.netuid ?? "N"} by ${m.validator ? shortKey(m.validator) : "the validator"} = the same 64 hex chars`}</Expected>
            </Step>

            <Step
              n={3}
              state="live"
              title="Recompute the plan hash"
              body={
                <>
                  The revealed plan is public; its sha256 must be the committed hash. <code className="font-mono text-fg-1">uvx quantsnare verify</code> also
                  reads the chain (staged: it ships with the public repo and testnet). The curl + sha256 check runs today.
                </>
              }
            >
              <CopyField label="curl + sha256 (runs now)" value={hashCheckCommand(blobBase, n)} />
              <CopyField label="quantsnare CLI (staged)" value={`uvx ${verifyCommand(n, validator)}`} />
              <Expected>{`round ${n} … plan sha256 (recomputed) <hash> … on-chain commitment <hash>\nMATCH`}</Expected>
            </Step>

            <Step
              n={4}
              state="live"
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
              <CopyField label="Signed API call" value={callApiCommand(validator)} />
              <Expected>{callApiExpected(m.list, validator)}</Expected>
            </Step>

            <Step
              n={5}
              state="staged"
              title="Run the reference miner"
              body={
                <>
                  The quickstart is in the README under{" "}
                  <a href={`${REPO_URL}#run-a-miner`} className="text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2">
                    Run a miner
                  </a>
                  . The repo is private until submission.
                </>
              }
            >
              <CopyField
                label="Reference miner"
                value={`git clone ${REPO_URL} && cd quantsnare\ndocker compose run --rm dev uv run quantsnare miner --kind reference`}
              />
              <Expected>{"Uvicorn running on http://0.0.0.0:8091\n(signed POST /probes and /responses from the validator)"}</Expected>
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
            {KNOWN_LIMITS.map((l) => (
              <div key={l.term} className="px-5 py-3.5">
                <dt className="text-meta font-medium text-fg-1">{l.term}</dt>
                <dd className="mt-1 text-meta text-fg-2">{l.body}</dd>
              </div>
            ))}
          </dl>
        </section>
      </main>
      <SiteFooter netuid={m.netuid ?? undefined} validatorSs58={m.validator} updatedAt={sb?.index.updated_at} nowMs={nowMs} />
    </div>
  );
}

const linkButton =
  "-mx-2 inline-flex min-h-11 w-fit items-center gap-2 rounded-control px-2 text-meta text-fg-1 underline decoration-line-strong underline-offset-4 hover:bg-surface-2 hover:decoration-fg-2";

const KNOWN_LIMITS: { term: string; body: string }[] = [
  {
    term: "Public mirror",
    body: "The same signed list is public at the Blob URL. The API exists to show btauth/1 caller auth and a signed response, not to gate secret data.",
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
    term: "Local chain",
    body: "The subnet runs on a local subtensor until the testnet deploy. Taostats links appear only on testnet.",
  },
];

/* ------------------------------------------------------------------ pieces */

function ScopeRow({ state, what }: { state: Live; what: string }) {
  return (
    <li className="flex items-start justify-between gap-4 px-5 py-3">
      <span className="text-meta text-fg-2">{what}</span>
      <StateTag state={state} />
    </li>
  );
}

/** LIVE / STAGED: icon + label (never colour alone); no status colours (those are for verdicts). */
function StateTag({ state }: { state: Live }) {
  return state === "live" ? (
    <span className="inline-flex h-6 shrink-0 items-center gap-1.5 rounded-control bg-surface-2 pr-2 pl-1.5 font-mono text-label tracking-[0.08em] text-fg-1">
      <CheckCircle aria-hidden weight="regular" className="size-3.5" />
      LIVE
    </span>
  ) : (
    <span className="inline-flex h-6 shrink-0 items-center gap-1.5 rounded-control border border-dashed border-fg-3 pr-2 pl-1.5 font-mono text-label tracking-[0.08em] text-fg-2">
      <Hourglass aria-hidden weight="regular" className="size-3.5" />
      STAGED
    </span>
  );
}

function Step({ n, state, title, body, children }: { n: number; state: Live; title: string; body: ReactNode; children: ReactNode }) {
  return (
    <li className="grid grid-cols-1 gap-5 border-t border-line py-8 first:border-t-0 first:pt-0 lg:grid-cols-12 lg:gap-10">
      <div className="flex gap-4 lg:col-span-5">
        <span aria-hidden className="mt-0.5 font-mono text-lead text-fg-3 tabular-nums">
          {String(n).padStart(2, "0")}
        </span>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <h3 className="text-lead font-medium text-fg-1">
              <span className="sr-only">Step {n}: </span>
              {title}
            </h3>
            <StateTag state={state} />
          </div>
          <p className="mt-2 max-w-[52ch] text-pretty text-meta text-fg-2">{body}</p>
        </div>
      </div>
      <div className="flex min-w-0 flex-col gap-3 lg:col-span-7">{children}</div>
    </li>
  );
}

function Expected({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <p className="eyebrow">Expected</p>
      <pre className="mt-1.5 overflow-x-auto rounded-control border border-line bg-bg px-3 py-2 font-mono text-label leading-relaxed whitespace-pre-wrap break-words text-fg-2">
        {children}
      </pre>
    </div>
  );
}

/** What call_api.py prints for the current signed list (placeholders before the first reveal). */
function callApiExpected(list: Scoreboard["verdicts"], validator: string): string {
  const lines = [
    `caller     ${DEMO.ss58}  (public demo hotkey)`,
    `GET        ${SITE_URL}${API_PATH}?model=${list?.payload.model ?? DEFAULT_MODEL}`,
    "HTTP       200",
    `signature  VALID (sr25519 over payload_json, validator ${shortKey(validator)})`,
  ];
  if (!list) return [...lines.slice(0, 2), "HTTP       503  {\"error\":\"no_revealed_round\"}  (until the first reveal)"].join("\n");
  const p = list.payload;
  const flagged = p.verdicts.filter((v) => v.status === "flagged").map((v) => v.provider_slug).sort();
  return [
    ...lines,
    `round      ${p.round_id} · ${p.model} · generated ${p.generated_at}`,
    `           ${p.verdicts.length} verdicts`,
    `ignore     ${JSON.stringify({ provider: { ignore: flagged } })}`,
  ].join("\n");
}

function ApiDocs({ list, model }: { list: Scoreboard["verdicts"]; model: string }) {
  const example = list
    ? apiExampleBody({ payload_json: list.payloadJson, signature_hex: list.signatureHex, validator_ss58: list.validatorSs58 })
    : apiExampleBody(liveListFixture);
  return (
    <section aria-labelledby="api" className="grid grid-cols-1 gap-6 border-t border-line py-14 md:py-20 lg:grid-cols-12 lg:gap-10">
      <div className="lg:col-span-4">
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
      </div>
      <div className="flex min-w-0 flex-col gap-6 lg:col-span-8">
        <DocBlock title="Request headers">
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
            <pre className="mt-1.5 overflow-x-auto font-mono text-label leading-relaxed text-fg-2">
              {SIGNED_PAYLOAD_LINES.join("\n")}
            </pre>
          </div>
        </DocBlock>

        <DocBlock title={`200 · ${list ? `the live list (round ${list.payload.round_id})` : "example (a real signed list)"}`}>
          <pre className="max-h-96 overflow-auto px-5 py-4 font-mono text-label leading-relaxed text-fg-1">
            {JSON.stringify(example, null, 2)}
          </pre>
          <p className="border-t border-line px-5 py-3 text-meta text-fg-2">
            <span className="font-mono text-fg-1">payload_json</span> is the signed string, byte for byte as the validator
            signed it. <span className="font-mono text-fg-1">payload</span> is its parse and{" "}
            <span className="font-mono text-fg-1">ignore</span> the flagged slugs derived from it; neither is signed.
          </p>
        </DocBlock>

        <DocBlock title="Errors">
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

        <div className="grid min-w-0 grid-cols-1 gap-6">
          <CopyField label="Verify the signature · Python" value={PY_VERIFY_SNIPPET} />
          <CopyField label="Verify the signature · TypeScript / Node" value={TS_VERIFY_SNIPPET} />
        </div>
      </div>
    </section>
  );
}

function DocBlock({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="min-w-0 overflow-hidden rounded-panel border border-line bg-surface-1">
      <h3 className="eyebrow border-b border-line px-5 py-3">{title}</h3>
      {children}
    </section>
  );
}
