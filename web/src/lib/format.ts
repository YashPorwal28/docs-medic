import { clean } from "./text";
import type { RunStatus, SkipReason, Source } from "./types";

export function duration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`;
}

export function usd(value: number): string {
  return `$${value.toFixed(value === 0 || value >= 1 ? 2 : 4)}`;
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function sourceLabel(source: Source): string {
  if (source.kind === "fixture") return `fixture ${source.fixture_id}`;
  const repo = source.url.replace(/^https:\/\/github\.com\//, "");
  return clean(source.ref ? `${repo} at ${source.ref}` : repo);
}

const SKIP_REASON: Record<SkipReason, string> = {
  already_satisfied: "the sandbox already has this",
  alternative: "an alternative to another step",
  optional: "the guide marks it optional",
  other_platform: "it is for another platform",
  placeholder: "it has a placeholder to fill in",
};

export function skipText(reason: SkipReason | null): string {
  return reason ? `skipped, not run: ${SKIP_REASON[reason]}` : "skipped, not run";
}

export const STATUS_LABEL: Record<RunStatus, string> = {
  queued: "Queued",
  running: "Running",
  awaiting_approval: "Waiting for your approval",
  healthy: "Healthy",
  diagnosed: "Diagnosed, no fix",
  approved: "Approved",
  rejected: "Rejected",
  failed: "Run failed",
  cancelled: "Cancelled",
};
