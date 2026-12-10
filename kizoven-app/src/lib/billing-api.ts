import type { OutputResolution } from "../types/clipper";
import { requestAuthJson, type AuthRequestOptions } from "./auth-api";

export interface BillingRates {
  analysis_per_minute: number;
  render_per_clip: Record<OutputResolution, number>;
}

export interface BillingBalance {
  balance: number;
  rates: BillingRates;
}

export interface BillingLedgerEntry {
  entry_type: "grant" | "charge" | "refund";
  amount: number;
  balance_after: number;
  reason: string;
  job_id: string | null;
  clip_id: string | null;
  created_at: string;
}

export interface BillingLedgerPage {
  entries: BillingLedgerEntry[];
  next_cursor: string | null;
}

export const INSUFFICIENT_CREDITS_CODE = "insufficient_credits";

export class InsufficientCreditsError extends Error {
  readonly status = 402;
  readonly code = INSUFFICIENT_CREDITS_CODE;

  constructor() {
    super("You do not have enough credits.");
    this.name = "InsufficientCreditsError";
  }
}

export function fetchBillingBalance(
  options?: AuthRequestOptions
): Promise<BillingBalance> {
  return requestAuthJson(
    "/api/billing/balance",
    { method: "GET", cache: "no-store" },
    options,
    "Could not load your credit balance."
  );
}

export function fetchBillingLedger(
  { limit = 20, cursor }: { limit?: number; cursor?: string } = {},
  options?: AuthRequestOptions
): Promise<BillingLedgerPage> {
  const query = new URLSearchParams({ limit: String(limit) });
  if (cursor !== undefined) query.set("cursor", cursor);
  return requestAuthJson(
    `/api/billing/ledger?${query}`,
    { method: "GET", cache: "no-store" },
    options,
    "Could not load your credit history."
  );
}

export function quoteClipSelection(
  billing: BillingBalance,
  resolution: OutputResolution,
  clipCount: number
): { cost: number; canAfford: boolean } {
  const cost = clipCount * billing.rates.render_per_clip[resolution];
  return { cost, canAfford: billing.balance >= cost };
}
