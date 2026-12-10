"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { type AuthUser, fetchAuthMe, logoutSession } from "@/lib/auth-api";
import { clipperApi } from "@/lib/clipper-api";
import {
  buildWorkspaceSessionSummary,
  type WorkspaceActiveJob,
  type WorkspaceSessionSummary,
} from "@/lib/workspace-adapter";
import type { JobSnapshot } from "@/types/clipper";

export type AuthSessionStatus =
  "loading" | "authenticated" | "unauthenticated" | "error";

const ACTIVE_JOB_STATUSES = new Set([
  "queued",
  "running",
  "in_progress",
  "awaiting_selection",
]);

function mapActiveJob(jobs: JobSnapshot[]): WorkspaceActiveJob | null {
  const active = jobs.find((job) => ACTIVE_JOB_STATUSES.has(job.status));
  if (!active) return null;

  const totalBlocks = active.blocks.length;
  const completedBlocks = active.blocks.filter(
    (block) => block.status === "completed"
  ).length;
  const progressPct =
    totalBlocks > 0
      ? Math.min(99, Math.round((completedBlocks / totalBlocks) * 100))
      : active.status === "awaiting_selection"
        ? 50
        : 0;

  return {
    id: active.job_id,
    title: active.title?.trim() || "Video Project",
    progressPct,
  };
}

interface AuthSessionContextValue {
  status: AuthSessionStatus;
  user: AuthUser | null;
  activeJob: WorkspaceActiveJob | null;
  summary: WorkspaceSessionSummary | null;
  signingOut: boolean;
  refreshSession: () => Promise<AuthUser | null>;
  setAuthenticatedUser: (user: AuthUser) => void;
  updateAuthenticatedUser: (user: AuthUser) => void;
  clearAuthenticatedSession: (toastMessage?: string) => void;
  signOut: () => Promise<void>;
}

const AuthSessionContext = React.createContext<AuthSessionContextValue | null>(
  null
);

export function AuthSessionProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const tAvatar = useTranslations("avatar");

  const [status, setStatus] = React.useState<AuthSessionStatus>("loading");
  const [user, setUser] = React.useState<AuthUser | null>(null);
  const [activeJob, setActiveJob] = React.useState<WorkspaceActiveJob | null>(
    null
  );
  const [signingOut, setSigningOut] = React.useState(false);

  const refreshSession =
    React.useCallback(async (): Promise<AuthUser | null> => {
      setStatus((prev) => (prev === "authenticated" ? prev : "loading"));
      try {
        const me = await fetchAuthMe();
        if (me) {
          setUser(me);
          setStatus("authenticated");
          return me;
        }
        setUser(null);
        setActiveJob(null);
        setStatus("unauthenticated");
        return null;
      } catch {
        setUser(null);
        setActiveJob(null);
        setStatus("error");
        return null;
      }
    }, []);

  const setAuthenticatedUser = React.useCallback((nextUser: AuthUser) => {
    setUser(nextUser);
    setActiveJob(null);
    setStatus("authenticated");
  }, []);

  const updateAuthenticatedUser = React.useCallback((nextUser: AuthUser) => {
    setUser((current) =>
      current?.user_id === nextUser.user_id ? nextUser : current
    );
  }, []);

  const clearAuthenticatedSession = React.useCallback(
    (toastMessage?: string) => {
      React.startTransition(() => {
        setUser(null);
        setActiveJob(null);
        setStatus("unauthenticated");
        router.replace("/login");
      });
      if (toastMessage) toast.success(toastMessage);
    },
    [router]
  );

  const signOut = React.useCallback(async () => {
    if (signingOut) return;
    setSigningOut(true);
    try {
      await logoutSession();
    } catch {
      // Complete local sign-out even when the request fails.
    } finally {
      clearAuthenticatedSession(tAvatar("signedOutToast"));
      setSigningOut(false);
    }
  }, [clearAuthenticatedSession, signingOut, tAvatar]);

  React.useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const me = await fetchAuthMe();
        if (cancelled) return;
        if (me) {
          setUser(me);
          setStatus("authenticated");
        } else {
          setUser(null);
          setActiveJob(null);
          setStatus("unauthenticated");
        }
      } catch {
        if (cancelled) return;
        setUser(null);
        setActiveJob(null);
        setStatus("error");
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  React.useEffect(() => {
    if (status !== "authenticated") {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const res = await clipperApi.listJobs();
        if (!cancelled) {
          setActiveJob(mapActiveJob(res.jobs ?? []));
        }
      } catch {
        // Non-blocking sidebar indicator: ignore background list failure
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [status, user?.user_id]);

  const resolvedActiveJob = status === "authenticated" ? activeJob : null;

  const summary = React.useMemo(
    () => (user ? buildWorkspaceSessionSummary(user, resolvedActiveJob) : null),
    [resolvedActiveJob, user]
  );

  const value = React.useMemo<AuthSessionContextValue>(
    () => ({
      status,
      user,
      activeJob: resolvedActiveJob,
      summary,
      signingOut,
      refreshSession,
      setAuthenticatedUser,
      updateAuthenticatedUser,
      clearAuthenticatedSession,
      signOut,
    }),
    [
      clearAuthenticatedSession,
      refreshSession,
      resolvedActiveJob,
      setAuthenticatedUser,
      signOut,
      signingOut,
      status,
      summary,
      updateAuthenticatedUser,
      user,
    ]
  );

  return (
    <AuthSessionContext.Provider value={value}>
      {children}
    </AuthSessionContext.Provider>
  );
}

export function useAuthSession(): AuthSessionContextValue {
  const ctx = React.useContext(AuthSessionContext);
  if (!ctx) {
    throw new Error("useAuthSession must be used within AuthSessionProvider");
  }
  return ctx;
}
