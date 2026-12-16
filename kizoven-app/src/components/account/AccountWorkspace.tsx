"use client";

import * as React from "react";
import {
  Bell,
  Eye,
  EyeOff,
  Laptop,
  LockKeyhole,
  LogOut,
  ShieldAlert,
  User,
} from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { Badge } from "@/components/ui/badge";
import { BlurFade } from "@/components/ui/blur-fade";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import {
  changeAccountPassword,
  AccountHasActiveJobsError,
  deleteAccount,
  describeSessionDevice,
  fetchAccountSessions,
  revokeAccountSession,
  revokeAllAccountSessions,
  updateAccountProfile,
  type AccountProfileUpdate,
  type AccountSessionItem,
} from "@/lib/account-api";
import { AuthApiError, type AuthUser } from "@/lib/auth-api";
import { removeSavedUpscaledAssets } from "@/lib/upscaler-store";
import { deriveUserInitials } from "@/lib/workspace-adapter";

function PasswordField({
  name,
  label,
  autoComplete,
  minLength,
}: {
  name: string;
  label: string;
  autoComplete: "current-password" | "new-password";
  minLength?: number;
}) {
  const t = useTranslations("account");
  const [visible, setVisible] = React.useState(false);
  const id = `account-${name}`;
  const Icon = visible ? EyeOff : Eye;

  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="text-xs font-medium text-foreground">
        {label}
      </label>
      <div className="relative">
        <Input
          id={id}
          name={name}
          type={visible ? "text" : "password"}
          autoComplete={autoComplete}
          minLength={minLength}
          required
          className="h-10 rounded-xl pr-12"
        />
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="absolute inset-y-0 right-0 h-10 w-10"
          aria-label={t(visible ? "hidePassword" : "showPassword", { label })}
          onClick={() => setVisible(!visible)}
        >
          <Icon className="size-4" />
        </Button>
      </div>
    </div>
  );
}

export function AccountWorkspace() {
  const { user } = useAuthSession();

  return user ? <AccountWorkspaceInner key={user.user_id} user={user} /> : null;
}

function AccountWorkspaceInner({ user }: { user: AuthUser }) {
  const t = useTranslations("account");
  const format = useFormatter();
  const { updateAuthenticatedUser, clearAuthenticatedSession, signingOut } =
    useAuthSession();

  const [nameDraft, setNameDraft] = React.useState<string | null>(null);
  const [savingProfile, setSavingProfile] = React.useState<
    "name" | "notifications" | null
  >(null);
  const displayName = nameDraft ?? user.name;
  const userEmail = user.email;

  const [passwordFormVersion, setPasswordFormVersion] = React.useState(0);
  const [savingPassword, setSavingPassword] = React.useState(false);
  const [sessions, setSessions] = React.useState<AccountSessionItem[] | null>(
    null
  );
  const [sessionsError, setSessionsError] = React.useState(false);
  const [sessionsVersion, setSessionsVersion] = React.useState(0);
  const [revokingSession, setRevokingSession] = React.useState<string | null>(
    null
  );

  const [signOutDialogOpen, setSignOutDialogOpen] = React.useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false);
  const [deleteConfirmText, setDeleteConfirmText] = React.useState("");
  const [deleteConflict, setDeleteConflict] = React.useState(false);
  const [endingSession, setEndingSession] = React.useState(false);
  const securityBusy =
    savingPassword || revokingSession !== null || endingSession || signingOut;

  React.useEffect(() => {
    const controller = new AbortController();
    void fetchAccountSessions({ signal: controller.signal })
      .then((items) => {
        if (!controller.signal.aborted) setSessions(items);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof AuthApiError && error.status === 401) {
          clearAuthenticatedSession();
        } else {
          setSessionsError(true);
        }
      });
    return () => controller.abort();
  }, [clearAuthenticatedSession, sessionsVersion]);

  function refreshSessions() {
    setSessions(null);
    setSessionsError(false);
    setSessionsVersion((version) => version + 1);
  }

  function showRequestError(error: unknown, fallback: string) {
    if (error instanceof AuthApiError && error.status === 401) {
      clearAuthenticatedSession();
    } else {
      toast.error(fallback);
    }
  }

  async function saveProfile(
    payload: AccountProfileUpdate,
    field: "name" | "notifications"
  ) {
    if (savingProfile || endingSession || signingOut) return;
    setSavingProfile(field);
    try {
      const updated = await updateAccountProfile(payload);
      updateAuthenticatedUser(updated);
      if (field === "name") setNameDraft(null);
      toast.success(
        t(field === "name" ? "profileSavedToast" : "notificationSavedToast")
      );
    } catch (error) {
      showRequestError(
        error,
        t(field === "name" ? "profileSaveError" : "notificationSaveError")
      );
    } finally {
      setSavingProfile(null);
    }
  }

  function handleSaveProfile(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = displayName.trim();
    const length = Array.from(name).length;
    if (length < 2 || length > 120) {
      toast.error(t("nameLengthError"));
      return;
    }
    void saveProfile({ name }, "name");
  }

  async function handleSavePassword(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (securityBusy) return;
    const form = new FormData(event.currentTarget);
    const currentPassword = String(form.get("current-password") ?? "");
    const newPassword = String(form.get("new-password") ?? "");

    if (Array.from(newPassword).length < 8) {
      toast.error(t("passwordLengthError"));
      return;
    }
    if (newPassword !== form.get("confirm-password")) {
      toast.error(t("passwordMismatchError"));
      return;
    }

    setSavingPassword(true);
    try {
      const result = await changeAccountPassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setPasswordFormVersion((version) => version + 1);
      refreshSessions();
      toast.success(
        t(
          result.revoked_other_sessions > 0
            ? "passwordSavedAndSignedOutToast"
            : "passwordSavedToast"
        )
      );
    } catch (error) {
      showRequestError(
        error,
        error instanceof AuthApiError && error.status === 400
          ? error.detail
          : t("passwordSaveError")
      );
    } finally {
      setSavingPassword(false);
    }
  }

  async function handleRevokeSession(sessionId: string) {
    if (securityBusy) return;
    setRevokingSession(sessionId);
    try {
      const result = await revokeAccountSession(sessionId);
      if (result.revoked_current) {
        clearAuthenticatedSession(t("sessionRevokedToast"));
        return;
      }
      setSessions(
        (items) =>
          items?.filter((item) => item.session_id !== sessionId) ?? null
      );
      toast.success(t("sessionRevokedToast"));
    } catch (error) {
      if (error instanceof AuthApiError && error.status === 404)
        refreshSessions();
      showRequestError(error, t("sessionRevokeError"));
    } finally {
      setRevokingSession(null);
    }
  }

  async function handleEndSession(action: "signOut" | "delete") {
    if (
      securityBusy ||
      savingProfile ||
      (action === "delete" && deleteConfirmText !== "DELETE")
    )
      return;
    const userId = user.user_id;
    setEndingSession(true);
    setDeleteConflict(false);
    try {
      if (action === "signOut") {
        await revokeAllAccountSessions();
        clearAuthenticatedSession(t("signOutAllToast"));
      } else {
        const result = await deleteAccount("DELETE");
        const message = t(
          result.cleanup_pending ? "deletePendingToast" : "deleteToast"
        );
        if (removeSavedUpscaledAssets(userId)) {
          clearAuthenticatedSession(message);
        } else {
          clearAuthenticatedSession();
          toast.warning(`${message} ${t("deleteBrowserCleanupError")}`);
        }
      }
    } catch (error) {
      setEndingSession(false);
      if (error instanceof AccountHasActiveJobsError) {
        setDeleteConflict(true);
      } else {
        showRequestError(
          error,
          t(action === "signOut" ? "signOutAllError" : "deleteError")
        );
      }
    }
  }

  function formatTimestamp(timestamp: string) {
    return format.dateTime(new Date(timestamp), {
      dateStyle: "medium",
      timeStyle: "short",
    });
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 pb-12">
      <BlurFade delay={0.02} duration={0.35}>
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-xs font-semibold tracking-wider text-primary uppercase">
              {t("eyebrow")}
            </p>
          </div>
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            {t("heading")}
          </h1>
          <p className="text-sm text-muted-foreground">{t("body")}</p>
        </div>
      </BlurFade>

      {/* Profile Section */}
      <section className="studio-surface p-5 sm:p-6">
        <form onSubmit={handleSaveProfile} className="flex flex-col gap-5">
          <div className="flex items-start gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent text-primary">
              <User className="size-5" />
            </span>
            <div>
              <h2 className="font-heading text-lg font-semibold text-foreground">
                {t("profileHeading")}
              </h2>
              <p className="text-xs text-muted-foreground">
                {t("profileBody")}
              </p>
            </div>
          </div>

          <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
            <div className="flex size-14 shrink-0 items-center justify-center rounded-full bg-primary/15 font-heading text-lg font-bold text-primary">
              {deriveUserInitials(displayName, userEmail)}
            </div>
            <div className="grid flex-1 grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor="account-display-name"
                  className="text-xs font-medium text-foreground"
                >
                  {t("nameLabel")}
                </label>
                <Input
                  id="account-display-name"
                  value={displayName}
                  onChange={(e) => setNameDraft(e.target.value)}
                  disabled={savingProfile === "name" || endingSession}
                  placeholder={t("namePlaceholder")}
                  className="h-10 rounded-xl"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="account-email"
                  className="text-xs font-medium text-foreground"
                >
                  {t("emailLabel")}
                </label>
                <Input
                  id="account-email"
                  value={userEmail}
                  readOnly
                  disabled
                  className="h-10 rounded-xl"
                />
                <p className="text-[11px] text-muted-foreground">
                  {t("emailNote")}
                </p>
              </div>
            </div>
          </div>

          <div className="flex justify-end">
            <Button
              type="submit"
              disabled={savingProfile !== null || endingSession || signingOut}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              {t(savingProfile === "name" ? "saving" : "saveProfile")}
            </Button>
          </div>
        </form>
      </section>

      {/* Notifications Section */}
      <section className="studio-surface flex flex-col gap-4 p-5 sm:p-6">
        <div className="flex items-start gap-3">
          <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-secondary text-foreground">
            <Bell className="size-5" />
          </span>
          <div>
            <h2 className="font-heading text-lg font-semibold text-foreground">
              {t("notificationsHeading")}
            </h2>
            <p className="text-xs text-muted-foreground">
              {t("notificationsBody")}
            </p>
          </div>
        </div>

        <div className="divide-y divide-border/70">
          <div className="flex items-center justify-between gap-4 py-3.5">
            <div className="space-y-0.5">
              <p className="text-sm font-medium text-foreground">
                {t("notifyFinishedTitle")}
              </p>
              <p className="text-xs text-muted-foreground">
                {t("notifyFinishedBody")}
              </p>
            </div>
            <Switch
              checked={user.notify_job_finished}
              disabled={savingProfile !== null || endingSession || signingOut}
              onCheckedChange={(checked) =>
                void saveProfile(
                  { notify_job_finished: checked },
                  "notifications"
                )
              }
              aria-label={t("notifyFinishedTitle")}
            />
          </div>

          <div className="flex items-center justify-between gap-4 py-3.5">
            <div className="space-y-0.5">
              <p className="text-sm font-medium text-foreground">
                {t("notifyUpdatesTitle")}
              </p>
              <p className="text-xs text-muted-foreground">
                {t("notifyUpdatesBody")}
              </p>
            </div>
            <Switch
              checked={user.notify_product_updates}
              disabled={savingProfile !== null || endingSession || signingOut}
              onCheckedChange={(checked) =>
                void saveProfile(
                  { notify_product_updates: checked },
                  "notifications"
                )
              }
              aria-label={t("notifyUpdatesTitle")}
            />
          </div>
        </div>
      </section>

      <section className="studio-surface flex flex-col gap-4 p-5 sm:p-6">
        <div className="flex items-start gap-3">
          <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-secondary text-foreground">
            <LockKeyhole className="size-5" />
          </span>
          <div>
            <h2 className="font-heading text-lg font-semibold text-foreground">
              {t("passwordHeading")}
            </h2>
            {user.has_password && (
              <p className="text-xs text-muted-foreground">
                {t("passwordBody")}
              </p>
            )}
          </div>
        </div>

        {user.has_password ? (
          <form key={passwordFormVersion} onSubmit={handleSavePassword}>
            <fieldset
              disabled={securityBusy}
              className="flex min-w-0 flex-col gap-4"
            >
              <PasswordField
                name="current-password"
                label={t("currentPasswordLabel")}
                autoComplete="current-password"
              />
              <div className="grid gap-4 sm:grid-cols-2">
                <PasswordField
                  name="new-password"
                  label={t("newPasswordLabel")}
                  autoComplete="new-password"
                  minLength={8}
                />
                <PasswordField
                  name="confirm-password"
                  label={t("confirmPasswordLabel")}
                  autoComplete="new-password"
                  minLength={8}
                />
              </div>
              <Button
                type="submit"
                className="cta-pill self-end bg-primary text-primary-foreground hover:bg-primary-hover"
              >
                {t(savingPassword ? "saving" : "changePassword")}
              </Button>
            </fieldset>
          </form>
        ) : (
          <p className="text-sm text-muted-foreground">
            {t("passwordlessNote")}
          </p>
        )}
      </section>

      {/* Active Sessions Section */}
      <section className="studio-surface flex flex-col gap-4 p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-secondary text-foreground">
              <Laptop className="size-5" />
            </span>
            <div>
              <h2 className="font-heading text-lg font-semibold text-foreground">
                {t("sessionsHeading")}
              </h2>
              <p className="text-xs text-muted-foreground">
                {t("sessionsBody")}
              </p>
            </div>
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={securityBusy || savingProfile !== null}
            onClick={() => setSignOutDialogOpen(true)}
            className="rounded-full"
          >
            <LogOut className="size-3.5" />
            {t("signOutAllAction")}
          </Button>
        </div>

        {sessionsError ? (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3"
          >
            <p className="text-sm text-muted-foreground">
              {t("sessionsError")}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={refreshSessions}
            >
              {t("retrySessions")}
            </Button>
          </div>
        ) : !sessions?.length ? (
          <p role="status" className="text-sm text-muted-foreground">
            {t(sessions ? "sessionsEmpty" : "sessionsLoading")}
          </p>
        ) : (
          <ul className="space-y-2">
            {sessions.map((session) => (
              <li
                key={session.session_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-muted/60 px-4 py-3"
              >
                <div className="space-y-1">
                  <p className="text-sm font-medium text-foreground">
                    {describeSessionDevice(session.user_agent)}
                  </p>
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
                    {session.ip_address && (
                      <span>{t("sessionIp", { ip: session.ip_address })}</span>
                    )}
                    <span>
                      {t("sessionLastActive", {
                        date: formatTimestamp(session.last_seen_at),
                      })}
                    </span>
                    <span>
                      {t("sessionSignedIn", {
                        date: formatTimestamp(session.created_at),
                      })}
                    </span>
                  </div>
                </div>
                {session.is_current ? (
                  <Badge
                    variant="outline"
                    className="rounded-full border-emerald-500/30 bg-emerald-500/10 text-[11px] text-emerald-700 dark:text-emerald-300"
                  >
                    {t("currentDeviceBadge")}
                  </Badge>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={securityBusy}
                    onClick={() => void handleRevokeSession(session.session_id)}
                    className="rounded-full"
                  >
                    {t(
                      revokingSession === session.session_id
                        ? "revokingSession"
                        : "revokeSession"
                    )}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Danger Zone */}
      <section className="rounded-2xl border border-destructive/30 bg-destructive/[0.03] p-5 sm:p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-destructive/12 text-destructive">
              <ShieldAlert className="size-5" />
            </span>
            <div className="space-y-0.5">
              <h2 className="font-heading text-lg font-semibold text-foreground">
                {t("dangerHeading")}
              </h2>
              <p className="max-w-md text-xs leading-relaxed text-muted-foreground">
                {t("dangerBody")}
              </p>
            </div>
          </div>

          <Button
            type="button"
            variant="destructive"
            disabled={securityBusy || savingProfile !== null}
            onClick={() => {
              setDeleteConflict(false);
              setDeleteDialogOpen(true);
            }}
            className="shrink-0 rounded-full"
          >
            {t("deleteAccountAction")}
          </Button>
        </div>
      </section>

      {/* Sign out all devices dialog */}
      <Dialog
        open={signOutDialogOpen}
        onOpenChange={(open) => {
          if (!endingSession) setSignOutDialogOpen(open);
        }}
      >
        <DialogContent className="sm:max-w-md" showCloseButton={!endingSession}>
          <DialogHeader>
            <DialogTitle className="font-heading">
              {t("signOutAllTitle")}
            </DialogTitle>
            <DialogDescription>{t("signOutAllBody")}</DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={endingSession}
              onClick={() => setSignOutDialogOpen(false)}
              className="rounded-full"
            >
              {t("deleteCancelAction")}
            </Button>
            <Button
              type="button"
              disabled={securityBusy || savingProfile !== null}
              onClick={() => void handleEndSession("signOut")}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              {t(endingSession ? "signingOutAll" : "signOutAllConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Account typed confirmation dialog */}
      <Dialog
        open={deleteDialogOpen}
        onOpenChange={(open) => {
          if (endingSession) return;
          setDeleteDialogOpen(open);
          if (!open) setDeleteConfirmText("");
        }}
      >
        <DialogContent className="sm:max-w-md" showCloseButton={!endingSession}>
          <DialogHeader>
            <DialogTitle className="font-heading">
              {t("deleteDialogTitle")}
            </DialogTitle>
            <DialogDescription>{t("deleteDialogBody")}</DialogDescription>
          </DialogHeader>

          <div className="space-y-1.5">
            <label
              htmlFor="delete-account-confirm"
              className="text-xs font-medium text-foreground"
            >
              {t("deleteInputLabel")}
            </label>
            <Input
              id="delete-account-confirm"
              value={deleteConfirmText}
              disabled={endingSession}
              onChange={(e) => setDeleteConfirmText(e.target.value)}
              placeholder={t("deleteInputPlaceholder")}
              className="h-10 rounded-xl font-mono"
            />
            {deleteConflict && (
              <p role="alert" className="text-sm text-destructive">
                {t("deleteActiveJobs")}
              </p>
            )}
          </div>

          <DialogFooter className="gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={endingSession}
              onClick={() => {
                setDeleteDialogOpen(false);
                setDeleteConfirmText("");
              }}
              className="rounded-full"
            >
              {t("deleteCancelAction")}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={
                securityBusy ||
                savingProfile !== null ||
                deleteConfirmText !== "DELETE"
              }
              onClick={() => void handleEndSession("delete")}
              className="rounded-full"
            >
              {t(endingSession ? "deletingAccount" : "deleteConfirmAction")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
