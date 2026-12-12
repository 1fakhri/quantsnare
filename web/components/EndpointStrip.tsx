"use client";

import { Check, LockSimple, MinusCircle, X } from "@phosphor-icons/react/dist/ssr";
import { MotionConfig, motion } from "framer-motion";
import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import type { StripModel, Tile } from "@/lib/board";
import { cn } from "@/lib/cn";
import { formatP } from "@/lib/format";
import { shouldFlip } from "@/lib/reveal";
import { STATUS_LABEL } from "@/lib/status";
import { STATUS_LOOK } from "./Chip";

const SEEN_KEY = "qs:reveal-seen";
const STAGGER_S = 0.035;

/**
 * The signature: 20 anonymized endpoints. Sealed during a round; on reveal each tile flips
 * (rotateX, 35 ms stagger, spring 120/20) to provider + role + the network's verdict.
 *
 * The flip runs once per reveal, not once per visitor (lib/reveal.ts): the server always renders
 * the revealed faces. For a fresh reveal (under 15 min) that this browser hasn't seen, with motion
 * allowed, a layout effect resets the tiles to sealed before the first post-hydration paint and the
 * next frame plays the flip. Old, seen or reduced-motion: nothing moves. The reveal is marked seen
 * only once the flip has ended (the last tile settles), so a reload mid-flip plays it again.
 * Tiles under 6.5 rem (the 390 px grid) show label, the 2-decimal P and the status icon (UI gate 1,
 * C3). Before the first round the tiles are empty tokens (dashed, "waiting"), never the sealed hatch
 * (C6): nothing is sealed when no round exists.
 */
export function EndpointStrip({ strip, className }: { strip: StripModel; className?: string }) {
  const revealed = strip.mode === "revealed";
  // static: revealed faces as rendered; reset: sealed (instant); flip: animate to revealed
  const [phase, setPhase] = useState<"static" | "reset" | "flip">("static");

  useLayoutEffect(() => {
    if (!revealed) return;
    const key = String(strip.roundId);
    let seen = false;
    try {
      seen = localStorage.getItem(SEEN_KEY) === key;
    } catch {
      /* storage blocked: treat as unseen */
    }
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!shouldFlip({ revealedAtMs: strip.revealedAtMs, nowMs: Date.now(), seen, reduce })) return;
    setPhase("reset");
  }, [revealed, strip.roundId, strip.revealedAtMs]);

  // seen only once the flip has ended: written when the last (most delayed) tile settles
  const markSeen = useCallback(() => {
    try {
      localStorage.setItem(SEEN_KEY, String(strip.roundId));
    } catch {
      /* ignore */
    }
  }, [strip.roundId]);

  useEffect(() => {
    if (phase !== "reset") return;
    // let the sealed faces paint once, then flip
    const id = requestAnimationFrame(() => requestAnimationFrame(() => setPhase("flip")));
    return () => cancelAnimationFrame(id);
  }, [phase]);

  const flipped = phase !== "reset";
  const instant = phase !== "flip";
  const lastFlipping = strip.tiles.findLastIndex((t) => t.state === "revealed" || t.state === "unavailable");

  return (
    <div className={className}>
      <MotionConfig reducedMotion="user">
        <ol
          aria-label={
            strip.mode === "empty"
              ? "Endpoint strip: no round yet"
              : `Round ${strip.roundId} endpoints${strip.mode === "sealed" ? ", verdicts sealed" : ""}`
          }
          className="grid grid-cols-4 gap-2"
        >
          {strip.tiles.map((tile, i) =>
            strip.mode === "empty" ? (
              <EmptyTile key={tile.label} label={tile.label} />
            ) : (
              <TileItem
                key={tile.label}
                tile={tile}
                index={i}
                flipped={flipped}
                instant={instant}
                onFlipEnd={phase === "flip" && i === lastFlipping ? markSeen : undefined}
              />
            ),
          )}
        </ol>
      </MotionConfig>
      {strip.mode === "empty" && (
        <p className="mt-4 text-meta text-fg-2">Waiting for the first round. Its 20 endpoints appear here, sealed.</p>
      )}
      {strip.mode === "missing" && (
        <p className="mt-4 text-meta text-fg-2">
          Round {strip.roundId}&apos;s document is unavailable right now, so its endpoints can&apos;t be shown. The signed
          verdicts below are unaffected.
        </p>
      )}
    </div>
  );
}

function tileName(tile: Tile): string {
  if (tile.state === "sealed") return `${tile.label}: sealed`;
  if (tile.state === "nodata") return `${tile.label}: no data in the revealed plan`;
  if (tile.state === "unavailable") return `${tile.label}: ${tile.provider}, ${tile.role}, unavailable this round`;
  const verdict = tile.status && tile.p !== null ? `${STATUS_LABEL[tile.status]} ${formatP(tile.p, tile.status)}` : "no verdict";
  return `${tile.label}: ${tile.provider}, ${tile.role}, ${verdict}${tile.truth ? `, ${tile.truth}` : ""}`;
}

const TILE = "absolute inset-0 flex flex-col rounded-control border p-2 backface-hidden";

/** No round yet: an empty token (dashed outline, no hatch, no lock). */
function EmptyTile({ label }: { label: string }) {
  return (
    <li data-tile={label} className="relative aspect-[1/1.05]">
      <span className="sr-only">{label}: waiting for the first round</span>
      <div aria-hidden className={cn(TILE, "justify-between border-dashed border-line-strong bg-transparent")}>
        <span className="font-mono text-label text-fg-3">{label}</span>
        <span className="font-mono text-label text-fg-3">waiting</span>
      </div>
    </li>
  );
}

function TileItem({
  tile,
  index,
  flipped,
  instant,
  onFlipEnd,
}: {
  tile: Tile;
  index: number;
  flipped: boolean;
  instant: boolean;
  /** Called when this tile's flip to the revealed face finishes (only the last tile gets one). */
  onFlipEnd?: () => void;
}) {
  return (
    <li data-tile={tile.label} className="@container relative aspect-[1/1.05] perspective-[900px]">
      <span className="sr-only">{tileName(tile)}</span>
      {tile.state === "sealed" ? (
        <SealedFace label={tile.label} />
      ) : tile.state === "nodata" ? (
        <div aria-hidden className={cn(TILE, "justify-between border-dashed border-line-strong bg-surface-1")}>
          <span className="font-mono text-label text-fg-2">{tile.label}</span>
          <span className="font-mono text-label text-fg-2">no data</span>
        </div>
      ) : (
        <motion.div
          data-flip
          className="relative size-full transform-3d"
          initial={false}
          animate={{ rotateX: flipped ? 180 : 0 }}
          onAnimationComplete={onFlipEnd}
          transition={
            instant ? { duration: 0 } : { type: "spring", stiffness: 120, damping: 20, delay: index * STAGGER_S }
          }
        >
          <SealedFace label={tile.label} />
          <div aria-hidden className={cn(TILE, "rotate-x-180", faceSurface(tile))}>
            <RevealedFace tile={tile} />
          </div>
        </motion.div>
      )}
    </li>
  );
}

function faceSurface(tile: Exclude<Tile, { state: "sealed" } | { state: "nodata" }>): string {
  if (tile.state === "unavailable") return "border-dashed border-line-strong bg-surface-1";
  if (!tile.status) return "border-line bg-surface-1";
  return cn("border-transparent", STATUS_LOOK[tile.status].surface);
}

function SealedFace({ label }: { label: string }) {
  return (
    <div aria-hidden className={cn(TILE, "hatch items-start justify-between border-line")}>
      <span className="font-mono text-label text-fg-2">{label}</span>
      <span className="flex items-center gap-1 rounded-tile bg-surface-2 py-0.5 pr-1 font-mono text-label text-fg-2">
        <LockSimple weight="regular" className="size-3.5 shrink-0" />
        sealed
      </span>
    </div>
  );
}

function splitSlug(slug: string): [string, string | null] {
  const i = slug.indexOf("/");
  return i === -1 ? [slug, null] : [slug.slice(0, i), slug.slice(i + 1)];
}

function RevealedFace({ tile }: { tile: Exclude<Tile, { state: "sealed" } | { state: "nodata" }> }) {
  const [provider, tag] = splitSlug(tile.provider);
  const look = tile.state === "revealed" && tile.status ? STATUS_LOOK[tile.status] : null;
  const TruthIcon = tile.state === "revealed" && tile.truth ? (tile.truth === "correct" ? Check : X) : null;

  return (
    <>
      {/* compact (390 px): label, the 2-decimal P, status icon + truth mark (never colour alone) */}
      <div data-compact="" className="flex h-full flex-col items-start justify-between @min-[6.5rem]:hidden">
        <span className="font-mono text-label text-fg-1">{tile.label}</span>
        {tile.state === "revealed" && tile.p !== null && (
          <span className="font-mono text-label tabular-nums text-fg-1">
            {tile.status ? formatP(tile.p, tile.status) : tile.p.toFixed(2)}
          </span>
        )}
        {tile.state === "unavailable" ? (
          <MinusCircle weight="regular" className="size-4 text-fg-3" />
        ) : (
          <span className="flex items-center gap-1">
            {look && <look.Icon weight="regular" className={cn("size-4", look.mark)} />}
            {TruthIcon && <TruthIcon weight="bold" className="size-3 text-fg-1" />}
          </span>
        )}
      </div>

      {/* full tile */}
      <div className="hidden h-full min-w-0 flex-col @min-[6.5rem]:flex">
        <div className="flex items-center justify-between gap-1 whitespace-nowrap">
          <span className="shrink-0 font-mono text-label text-fg-2">{tile.label}</span>
          {tile.state === "revealed" && tile.p !== null && (
            <span className="flex items-center gap-0.5 font-mono text-label tabular-nums text-fg-1">
              {tile.status ? formatP(tile.p, tile.status) : tile.p.toFixed(2)}
              {TruthIcon && <TruthIcon weight="bold" className="size-3 shrink-0" />}
            </span>
          )}
        </div>
        {/* the provider truncates, the variant never does: "primeint…/flex" (M16) */}
        <p className="mt-auto flex min-w-0 text-label font-semibold text-fg-1" title={tile.provider}>
          <span data-provider="" className="min-w-0 truncate">
            {provider}
          </span>
          {tag && (
            <span data-variant="" className="shrink-0 font-mono font-normal text-fg-2">
              /{tag}
            </span>
          )}
        </p>
        <p className="font-mono text-label text-fg-2">{tile.role}</p>
        <p className="mt-1.5 flex items-center gap-1 text-label font-medium text-fg-1">
          {tile.state === "unavailable" ? (
            <>
              <MinusCircle weight="regular" className="size-3.5 shrink-0 text-fg-3" />
              unavailable
            </>
          ) : look && tile.status ? (
            <>
              <look.Icon weight="regular" className={cn("size-3.5 shrink-0", look.mark)} />
              {STATUS_LABEL[tile.status]}
            </>
          ) : (
            <span className="text-fg-2">no verdict</span>
          )}
        </p>
      </div>
    </>
  );
}
