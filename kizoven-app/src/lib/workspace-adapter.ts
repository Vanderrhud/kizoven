import type { AuthUser } from "./auth-api";

export interface WorkspaceActiveJob {
  id: string;
  title: string;
  progressPct: number;
}

export interface WorkspaceSessionSummary {
  userId?: string;
  userName: string;
  userEmail: string;
  userInitials: string;
  avatarUrl?: string | null;
  authProviders?: string[];
  notifyJobFinished: boolean;
  notifyProductUpdates: boolean;
  hasPassword: boolean;
  creditsRemaining: number;
  creditsMonthlyLimit: number;
  activeJob: WorkspaceActiveJob | null;
}

export interface UiLanguageOption {
  code: string;
  label: string;
  available: boolean;
}

export const SUPPORTED_UI_LANGUAGES: readonly UiLanguageOption[] = [
  { code: "en", label: "English", available: true },
] as const;

export function deriveUserInitials(name: string, email?: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  if (parts.length === 1 && parts[0].length > 0) {
    return parts[0].slice(0, 2).toUpperCase();
  }
  const emailLocal = (email || "").trim().split("@")[0]?.trim() || "";
  if (emailLocal.length > 0) {
    return emailLocal.slice(0, 2).toUpperCase();
  }
  return "KZ";
}

/**
 * Maps an authenticated user record into the workspace summary shape consumed
 * by AppShell, UserAvatarMenu, AccountWorkspace, and BillingWorkspace.
 */
export function buildWorkspaceSessionSummary(
  user: AuthUser,
  activeJob?: WorkspaceActiveJob | null
): WorkspaceSessionSummary {
  const userName = user.name.trim() || user.email;
  return {
    userId: user.user_id,
    userName,
    userEmail: user.email,
    userInitials: deriveUserInitials(userName, user.email),
    avatarUrl: user.avatar_url,
    authProviders: [...user.auth_providers],
    notifyJobFinished: user.notify_job_finished,
    notifyProductUpdates: user.notify_product_updates,
    hasPassword: user.has_password,
    creditsRemaining: 240,
    creditsMonthlyLimit: 300,
    activeJob: activeJob ?? null,
  };
}
