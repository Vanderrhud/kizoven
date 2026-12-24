export const KNOWN_ERROR_CODE_KEYS = {
  insufficient_credits: "insufficient_credits",
  active_job_exists: "active_job_exists",
  account_has_active_jobs: "account_has_active_jobs",
  upload_not_sealed: "upload_not_sealed",
  invalid_url: "invalid_url",
  unsupported_media: "unsupported_media",
  duration_out_of_range: "duration_out_of_range",
  revision_conflict: "revision_conflict",
  clip_exporting: "clip_exporting",
  unauthorized: "unauthorized",
  not_found: "not_found",
  network_error: "network_error",
} as const;

export type KnownErrorCode = keyof typeof KNOWN_ERROR_CODE_KEYS;

export function resolveErrorMessageKey(
  errorCode: string | null | undefined
): KnownErrorCode | "generic" {
  if (!errorCode) return "generic";
  const normalized = errorCode.trim().toLowerCase();
  if (normalized in KNOWN_ERROR_CODE_KEYS) {
    return normalized as KnownErrorCode;
  }
  return "generic";
}

export function translateErrorCode(
  errorCode: string | null | undefined,
  tErrors: (key: KnownErrorCode | "generic") => string
): string {
  return tErrors(resolveErrorMessageKey(errorCode));
}
