import { sanitizeNextPath } from "./auth-handoff";
import { getApiUrl } from "./env";

export interface AuthUser {
  user_id: string;
  email: string;
  name: string;
  avatar_url: string | null;
  auth_providers: string[];
  notify_job_finished: boolean;
  notify_product_updates: boolean;
  has_password: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface AuthProviders {
  email_password: boolean;
  google: boolean;
}

export interface AuthRequestOptions {
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
  apiBaseUrl?: string;
}

export class AuthApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "AuthApiError";
    this.status = status;
    this.detail = detail;
  }
}

export function resolveAuthApiBaseUrl(override?: string): string {
  const custom = override?.trim();
  if (custom) return custom.replace(/\/+$/, "");

  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) return configured.replace(/\/+$/, "");

  if (typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }

  return getApiUrl().replace(/\/+$/, "");
}

export function parseApiErrorDetail(data: unknown, fallback: string): string {
  if (!data || typeof data !== "object") return fallback;
  const record = data as Record<string, unknown>;
  const detail = record.detail;

  if (typeof detail === "string" && detail.trim()) {
    return detail.trim();
  }

  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const obj = detail as Record<string, unknown>;
    if (typeof obj.user_message === "string" && obj.user_message.trim()) {
      return obj.user_message.trim();
    }
  }

  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0];
    if (
      first &&
      typeof first === "object" &&
      typeof (first as Record<string, unknown>).msg === "string"
    ) {
      const msg = String((first as Record<string, unknown>).msg).trim();
      if (msg) return msg;
    }
  }

  return fallback;
}

async function readErrorDetail(
  res: Response,
  fallback: string
): Promise<string> {
  try {
    const data: unknown = await res.json();
    return parseApiErrorDetail(data, fallback);
  } catch {
    return fallback;
  }
}

export async function requestAuthJson<T>(
  path: string,
  init: RequestInit,
  options?: AuthRequestOptions,
  fallback?: string
): Promise<T> {
  const base = resolveAuthApiBaseUrl(options?.apiBaseUrl);
  const fetcher = options?.fetchImpl ?? fetch;
  const res = await fetcher(`${base}${path}`, {
    ...init,
    credentials: "include",
    signal: options?.signal ?? init.signal,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers || {}),
    },
  });

  if (!res.ok) {
    const detail = await readErrorDetail(
      res,
      fallback ?? `Authentication request failed (HTTP ${res.status})`
    );
    throw new AuthApiError(res.status, detail);
  }

  return (await res.json()) as T;
}

export async function fetchAuthMe(
  options?: AuthRequestOptions
): Promise<AuthUser | null> {
  const base = resolveAuthApiBaseUrl(options?.apiBaseUrl);
  const fetcher = options?.fetchImpl ?? fetch;
  const res = await fetcher(`${base}/api/auth/me`, {
    method: "GET",
    credentials: "include",
    cache: "no-store",
    signal: options?.signal,
  });

  if (res.status === 401) {
    return null;
  }

  if (!res.ok) {
    const detail = await readErrorDetail(
      res,
      `Could not verify session (HTTP ${res.status})`
    );
    throw new AuthApiError(res.status, detail);
  }

  return (await res.json()) as AuthUser;
}

export async function fetchAuthProviders(
  options?: AuthRequestOptions
): Promise<AuthProviders> {
  const data = await requestAuthJson<Partial<AuthProviders>>(
    "/api/auth/providers",
    {
      method: "GET",
      cache: "no-store",
    },
    options
  );
  return {
    email_password: Boolean(data.email_password),
    google: Boolean(data.google),
  };
}

export async function signupWithEmail(
  payload: { name: string; email: string; password: string },
  options?: AuthRequestOptions
): Promise<AuthUser> {
  return requestAuthJson<AuthUser>(
    "/api/auth/signup",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    options
  );
}

export async function loginWithEmail(
  payload: { email: string; password: string },
  options?: AuthRequestOptions
): Promise<AuthUser> {
  return requestAuthJson<AuthUser>(
    "/api/auth/login",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    options
  );
}

export async function logoutSession(
  options?: AuthRequestOptions
): Promise<void> {
  const base = resolveAuthApiBaseUrl(options?.apiBaseUrl);
  const fetcher = options?.fetchImpl ?? fetch;
  const res = await fetcher(`${base}/api/auth/logout`, {
    method: "POST",
    credentials: "include",
    signal: options?.signal,
  });

  if (!res.ok && res.status !== 401) {
    const detail = await readErrorDetail(
      res,
      `Could not sign out (HTTP ${res.status})`
    );
    throw new AuthApiError(res.status, detail);
  }
}

export function buildGoogleOAuthStartUrl(
  nextPath?: string | null,
  apiBaseUrl?: string
): string {
  const base = resolveAuthApiBaseUrl(apiBaseUrl);
  const safeNext = sanitizeNextPath(nextPath);
  if (safeNext === "/") {
    return `${base}/api/auth/google/start`;
  }
  return `${base}/api/auth/google/start?next=${encodeURIComponent(safeNext)}`;
}
