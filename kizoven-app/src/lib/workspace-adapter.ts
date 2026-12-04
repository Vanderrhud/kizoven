export interface WorkspaceActiveJob {
  id: string;
  title: string;
  progressPct: number;
}

export interface WorkspaceSessionSummary {
  userName: string;
  userEmail: string;
  userInitials: string;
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

/**
 * Typed placeholder adapter for user profile, credit balance, and active job state.
 * Replaced by live Auth & Credit Ledger APIs in Stage #2 without refactoring shell components.
 */
export function getWorkspaceSummaryPlaceholder(): WorkspaceSessionSummary {
  return {
    userName: "Creator Account",
    userEmail: "creator@kizoven.com",
    userInitials: "CA",
    creditsRemaining: 240,
    creditsMonthlyLimit: 300,
    activeJob: null,
  };
}
