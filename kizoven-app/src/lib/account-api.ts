import {
  AuthApiError,
  requestAuthJson,
  type AuthRequestOptions,
  type AuthUser,
} from "./auth-api";

export interface AccountProfileUpdate {
  name?: string;
  notify_job_finished?: boolean;
  notify_product_updates?: boolean;
}

export interface AccountSessionItem {
  session_id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  user_agent: string | null;
  ip_address: string | null;
  is_current: boolean;
}

function requestAccountJson<T>(
  path: string,
  init: RequestInit,
  options?: AuthRequestOptions
): Promise<T> {
  return requestAuthJson<T>(
    `/api/account${path}`,
    init,
    options,
    "Could not complete the account request."
  );
}

export function fetchAccountProfile(
  options?: AuthRequestOptions
): Promise<AuthUser> {
  return requestAccountJson("", { method: "GET", cache: "no-store" }, options);
}

export function updateAccountProfile(
  payload: AccountProfileUpdate,
  options?: AuthRequestOptions
): Promise<AuthUser> {
  return requestAccountJson(
    "/profile",
    { method: "PATCH", body: JSON.stringify(payload) },
    options
  );
}

export function changeAccountPassword(
  payload: { current_password: string; new_password: string },
  options?: AuthRequestOptions
): Promise<{ password_updated: boolean; revoked_other_sessions: number }> {
  return requestAccountJson(
    "/password",
    { method: "POST", body: JSON.stringify(payload) },
    options
  );
}

export async function fetchAccountSessions(
  options?: AuthRequestOptions
): Promise<AccountSessionItem[]> {
  const { sessions } = await requestAccountJson<{
    sessions: AccountSessionItem[];
  }>("/sessions", { method: "GET", cache: "no-store" }, options);
  return sessions;
}

export function revokeAccountSession(
  sessionId: string,
  options?: AuthRequestOptions
): Promise<{ revoked: boolean; session_id: string; revoked_current: boolean }> {
  return requestAccountJson(
    `/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
    options
  );
}

export function revokeAllAccountSessions(
  options?: AuthRequestOptions
): Promise<{ revoked_count: number; logged_out: boolean }> {
  return requestAccountJson(
    "/sessions/revoke-all",
    { method: "POST" },
    options
  );
}

export interface AccountDeletionResult {
  deleted: true;
  cleanup_pending: boolean;
}

export class AccountHasActiveJobsError extends AuthApiError {
  constructor() {
    super(409, "account_has_active_jobs");
    this.name = "AccountHasActiveJobsError";
  }
}

export async function deleteAccount(
  confirmation: "DELETE",
  options?: AuthRequestOptions
): Promise<AccountDeletionResult> {
  try {
    const result = await requestAccountJson<AccountDeletionResult>(
      "",
      { method: "DELETE", body: JSON.stringify({ confirmation }) },
      options
    );
    if (
      result?.deleted === true &&
      typeof result.cleanup_pending === "boolean"
    ) {
      return result;
    }
    throw new AuthApiError(502, "Could not confirm account deletion.");
  } catch (error) {
    if (
      error instanceof AuthApiError &&
      error.status === 409 &&
      error.detail === "account_has_active_jobs"
    ) {
      throw new AccountHasActiveJobsError();
    }
    throw error;
  }
}

const BROWSERS: ReadonlyArray<readonly [RegExp, string]> = [
  [/\b(?:Edge|Edg|EdgA|EdgiOS)\//i, "Edge"],
  [/\b(?:Opera|OPR|OPiOS)\//i, "Opera"],
  [/\bSamsungBrowser\//i, "Samsung Internet"],
  [/\b(?:Chrome|CriOS)\//i, "Chrome"],
  [/\b(?:Firefox|FxiOS)\//i, "Firefox"],
  [/\bVersion\/.*\bSafari\//i, "Safari"],
];

const OPERATING_SYSTEMS: ReadonlyArray<readonly [RegExp, string]> = [
  [/\bAndroid\b/i, "Android"],
  [/\biPad\b/i, "iPad"],
  [/\b(?:iPhone|iPod)\b/i, "iOS"],
  [/\bWindows\b/i, "Windows"],
  [/\bCrOS\b/i, "ChromeOS"],
  [/\b(?:Macintosh|Mac OS X)\b/i, "macOS"],
  [/\bLinux\b/i, "Linux"],
];

export function describeSessionDevice(userAgent: string | null): string {
  const agent = userAgent ?? "";
  const browser = BROWSERS.find(([pattern]) => pattern.test(agent))?.[1];
  const os = OPERATING_SYSTEMS.find(([pattern]) => pattern.test(agent))?.[1];
  return [browser, os].filter(Boolean).join(" on ") || "Unknown device";
}
