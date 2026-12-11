"use client";

import { Check, LockSimple, MinusCircle, X } from "@phosphor-icons/react/dist/ssr";
import { MotionConfig, motion } from "framer-motion";
import { useEffect, useState } from "react";
import type { StripModel, Tile } from "@/lib/board";
import { cn } from "@/lib/cn";
import { formatP } from "@/lib/format";
import { STATUS_LABEL } from "@/lib/status";
import { STATUS_LOOK } from "./Chip";

const SEEN_KEY = "qs:reveal-seen";
const STAGGER_S = 0.035;

/**
 * The signature: 20 anonymized endpoints. Sealed during a round; on reveal each tile flips
 * (rotateX, 35 ms stagger, spring 120/20) to provider + role + the network's verdict.
 * The flip runs once per revealed round (remembered in localStorage); with reduced motion, or on a
 * later visit, the tiles swap instantly. Tiles under 6.5 rem (the 390 px grid) show labels only.
 */
export function EndpointStrip({ strip, className }: { strip: StripModel; className?: string }) {
  const revealed = strip.mode === "revealed";
  const [flipped, setFlipped] = useState(false);
  const [instant, setInstant] = useState(true);

  useEffect(() => {
    if (!revealed) return;
    const key = String(strip.roundId);
    let seen = false;
    try {
      seen = localStorage.getItem(SEEN_KEY) === key;
      localStorage.setItem(SEEN_KEY, key);
    } catch {
      /* storage blocked: flip every visit */
    }
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setInstant(seen || reduce);
    setFlipped(true);
  }, [revealed, strip.roundId]);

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
          {strip.tiles.map((tile, i) => (
            <TileItem key={tile.label} tile={tile} index={i} flipped={flipped} instant={instant} />
          ))}
        </ol>
      </MotionConfig>
      {strip.mode === "empty" && (
        <p className="mt-4 text-meta text-fg-2">Waiting for the first round. Its 20 endpoints appear here, sealed.</p>
      )}
    </div>
  );
}

function ariaLabel(tile: Tile): string {
  if (tile.state === "sealed") return `${tile.label}: sealed`;
  if (tile.state === "unavailable") return `${tile.label}: ${tile.provider}, ${tile.role}, unavailable this round`;
  const verdict = tile.status && tile.p !== null ? `${STATUS_LABEL[tile.status]} ${formatP(tile.p, tile.status)}` : "no verdict";
  return `${tile.label}: ${tile.provider}, ${tile.role}, ${verdict}${tile.truth ? `, ${tile.truth}` : ""}`;
}

const TILE = "absolute inset-0 flex flex-col rounded-control border p-2 backface-hidden";

function TileItem({ tile, index, flipped, instant }: { tile: Tile; index: number; flipped: boolean; instant: boolean }) {
  return (
    <li aria-label={ariaLabel(tile)} className="@container relative aspect-[1/1.05] perspective-[900px]">
      {tile.state === "sealed" ? (
        <SealedFace label={tile.label} />
      ) : (
        <motion.div
          className="relative size-full transform-3d"
          initial={false}
          animate={{ rotateX: flipped ? 180 : 0 }}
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

function faceSurface(tile: Exclude<Tile, { state: "sealed" }>): string {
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

function RevealedFace({ tile }: { tile: Exclude<Tile, { state: "sealed" }> }) {
  const [provider, tag] = splitSlug(tile.provider);
  const look = tile.state === "revealed" && tile.status ? STATUS_LOOK[tile.status] : null;
  const TruthIcon = tile.state === "revealed" && tile.truth ? (tile.truth === "correct" ? Check : X) : null;

  return (
    <>
      {/* compact (390 px): label + status icon only; the table below carries the numbers */}
      <div className="flex h-full flex-col items-start justify-between @min-[6.5rem]:hidden">
        <span className="font-mono text-label text-fg-1">{tile.label}</span>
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
        <p className="mt-auto truncate text-label font-semibold text-fg-1" title={tile.provider}>
          {provider}
          {tag && <span className="font-mono font-normal text-fg-2">/{tag}</span>}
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
