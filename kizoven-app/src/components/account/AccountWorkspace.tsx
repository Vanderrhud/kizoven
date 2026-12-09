"use client";

import * as React from "react";
import { Bell, Laptop, LogOut, ShieldAlert, User } from "lucide-react";
import { useTranslations } from "next-intl";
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
import { deriveUserInitials } from "@/lib/workspace-adapter";

interface AccountLocalPrefs {
  displayName: string;
  notifyFinished: boolean;
  notifyUpdates: boolean;
}

const ACCOUNT_PREFS_PREFIX = "kizoven.account.prefs.v1";

function prefsStorageKey(userId?: string): string {
  return userId ? `${ACCOUNT_PREFS_PREFIX}.${userId}` : ACCOUNT_PREFS_PREFIX;
}

function readInitialPrefs(
  defaultName: string,
  userId?: string
): AccountLocalPrefs {
  if (typeof window === "undefined") {
    return {
      displayName: defaultName,
      notifyFinished: true,
      notifyUpdates: false,
    };
  }
  try {
    const raw = window.localStorage.getItem(prefsStorageKey(userId));
    if (!raw) {
      return {
        displayName: defaultName,
        notifyFinished: true,
        notifyUpdates: false,
      };
    }
    const parsed = JSON.parse(raw) as Partial<AccountLocalPrefs>;
    return {
      displayName:
        typeof parsed.displayName === "string" && parsed.displayName.trim()
          ? parsed.displayName
          : defaultName,
      notifyFinished:
        typeof parsed.notifyFinished === "boolean"
          ? parsed.notifyFinished
          : true,
      notifyUpdates:
        typeof parsed.notifyUpdates === "boolean"
          ? parsed.notifyUpdates
          : false,
    };
  } catch {
    return {
      displayName: defaultName,
      notifyFinished: true,
      notifyUpdates: false,
    };
  }
}

export function AccountWorkspace() {
  const { summary, signOut, signingOut } = useAuthSession();
  const userId = summary?.userId;
  const userName = summary?.userName || "";
  const userEmail = summary?.userEmail || "";

  return (
    <AccountWorkspaceInner
      key={userId || "anon"}
      userId={userId}
      userName={userName}
      userEmail={userEmail}
      signOut={signOut}
      signingOut={signingOut}
    />
  );
}

function AccountWorkspaceInner({
  userId,
  userName,
  userEmail,
  signOut,
  signingOut,
}: {
  userId?: string;
  userName: string;
  userEmail: string;
  signOut: () => Promise<void>;
  signingOut: boolean;
}) {
  const t = useTranslations("account");

  const [displayName, setDisplayName] = React.useState(
    () => readInitialPrefs(userName, userId).displayName
  );
  const [notifyFinished, setNotifyFinished] = React.useState(
    () => readInitialPrefs(userName, userId).notifyFinished
  );
  const [notifyUpdates, setNotifyUpdates] = React.useState(
    () => readInitialPrefs(userName, userId).notifyUpdates
  );

  const [signOutDialogOpen, setSignOutDialogOpen] = React.useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false);
  const [deleteConfirmText, setDeleteConfirmText] = React.useState("");

  function persistPrefs(next: AccountLocalPrefs) {
    try {
      window.localStorage.setItem(
        prefsStorageKey(userId),
        JSON.stringify(next)
      );
    } catch {
      // ignore local storage write failures
    }
  }

  function handleSaveProfile(ev: React.FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    const cleaned = displayName.trim();
    if (cleaned.length < 2) {
      toast.error(t("nameRequiredError"));
      return;
    }
    setDisplayName(cleaned);
    persistPrefs({
      displayName: cleaned,
      notifyFinished,
      notifyUpdates,
    });
    toast.success(t("profileSavedToast"));
  }

  function handleToggleFinished(checked: boolean) {
    setNotifyFinished(checked);
    persistPrefs({
      displayName,
      notifyFinished: checked,
      notifyUpdates,
    });
    toast.success(t("notificationSavedToast"));
  }

  function handleToggleUpdates(checked: boolean) {
    setNotifyUpdates(checked);
    persistPrefs({
      displayName,
      notifyFinished,
      notifyUpdates: checked,
    });
    toast.success(t("notificationSavedToast"));
  }

  async function handleSignOutAllConfirm() {
    setSignOutDialogOpen(false);
    await signOut();
  }

  function handleDeleteAccountConfirm() {
    if (deleteConfirmText.trim() !== "DELETE") return;
    setDeleteDialogOpen(false);
    setDeleteConfirmText("");
    toast.info(t("deleteToast"));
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
                  onChange={(e) => setDisplayName(e.target.value)}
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
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              {t("saveProfile")}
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
              checked={notifyFinished}
              onCheckedChange={handleToggleFinished}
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
              checked={notifyUpdates}
              onCheckedChange={handleToggleUpdates}
              aria-label={t("notifyUpdatesTitle")}
            />
          </div>
        </div>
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
            onClick={() => setSignOutDialogOpen(true)}
            className="rounded-full"
          >
            <LogOut className="size-3.5" />
            {t("signOutAllAction")}
          </Button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-muted/60 px-4 py-3">
          <div className="space-y-0.5">
            <p className="text-sm font-medium text-foreground">
              {t("currentDeviceLabel")}
            </p>
            <p className="text-xs text-muted-foreground">{userEmail}</p>
          </div>
          <Badge
            variant="outline"
            className="rounded-full border-emerald-500/30 bg-emerald-500/10 text-[11px] text-emerald-700 dark:text-emerald-300"
          >
            {t("currentDeviceBadge")}
          </Badge>
        </div>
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
            onClick={() => setDeleteDialogOpen(true)}
            className="shrink-0 rounded-full"
          >
            {t("deleteAccountAction")}
          </Button>
        </div>
      </section>

      {/* Sign out all devices dialog */}
      <Dialog open={signOutDialogOpen} onOpenChange={setSignOutDialogOpen}>
        <DialogContent className="sm:max-w-md">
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
              onClick={() => setSignOutDialogOpen(false)}
              className="rounded-full"
            >
              {t("deleteCancelAction")}
            </Button>
            <Button
              type="button"
              disabled={signingOut}
              onClick={() => void handleSignOutAllConfirm()}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              {t("signOutAllConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Account typed confirmation dialog */}
      <Dialog
        open={deleteDialogOpen}
        onOpenChange={(open) => {
          setDeleteDialogOpen(open);
          if (!open) setDeleteConfirmText("");
        }}
      >
        <DialogContent className="sm:max-w-md">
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
              onChange={(e) => setDeleteConfirmText(e.target.value)}
              placeholder={t("deleteInputPlaceholder")}
              className="h-10 rounded-xl font-mono"
            />
          </div>

          <DialogFooter className="gap-2">
            <Button
              type="button"
              variant="outline"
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
              disabled={deleteConfirmText.trim() !== "DELETE"}
              onClick={handleDeleteAccountConfirm}
              className="rounded-full"
            >
              {t("deleteConfirmAction")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
