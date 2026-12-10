"use client";

import * as React from "react";
import Link from "next/link";
import {
  ChevronUp,
  Coins,
  Globe,
  LogOut,
  Moon,
  Sun,
  UserCog,
} from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  SUPPORTED_UI_LANGUAGES,
  type WorkspaceSessionSummary,
} from "@/lib/workspace-adapter";
import { cn } from "@/lib/utils";

const emptySubscribe = () => () => {};

interface UserAvatarMenuProps {
  summary: WorkspaceSessionSummary;
  onSignOut: () => void | Promise<void>;
  signingOut?: boolean;
  compact?: boolean;
}

export function UserAvatarMenu({
  summary,
  onSignOut,
  signingOut = false,
  compact = false,
}: UserAvatarMenuProps) {
  const t = useTranslations("avatar");
  const tCredits = useTranslations("credits");
  const format = useFormatter();
  const { resolvedTheme, setTheme } = useTheme();
  const [localeCode, setLocaleCode] = React.useState("en");
  const mounted = React.useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );

  const isDark = mounted && resolvedTheme === "dark";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label={summary.userName}
        className={cn(
          "flex items-center gap-2.5 rounded-lg border border-transparent text-left transition-colors outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring",
          compact ? "p-1" : "w-full p-2"
        )}
      >
        <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
          {summary.userInitials}
        </span>
        {!compact && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium text-foreground">
                {summary.userName}
              </span>
              <span className="block truncate text-xs text-muted-foreground">
                {summary.userEmail}
              </span>
            </span>
            <ChevronUp className="size-4 shrink-0 text-muted-foreground" />
          </>
        )}
      </DropdownMenuTrigger>

      <DropdownMenuContent
        align={compact ? "end" : "start"}
        side={compact ? "bottom" : "top"}
        sideOffset={8}
        className="w-60 rounded-xl border border-border bg-popover p-1.5 shadow-elevated"
      >
        <DropdownMenuGroup>
          <DropdownMenuLabel className="px-2 py-1.5">
            <span className="block truncate text-sm font-semibold text-foreground">
              {summary.userName}
            </span>
            <span className="block truncate text-xs font-normal text-muted-foreground">
              {summary.userEmail}
            </span>
          </DropdownMenuLabel>
        </DropdownMenuGroup>

        <DropdownMenuSeparator />

        <DropdownMenuItem
          onClick={() => setTheme(isDark ? "light" : "dark")}
          className="flex cursor-pointer items-center justify-between rounded-lg px-2 py-2"
        >
          <span className="flex items-center gap-2">
            {isDark ? (
              <Moon className="size-4 text-primary" />
            ) : (
              <Sun className="size-4 text-primary" />
            )}
            <span>{t("theme")}</span>
          </span>
          <span className="rounded-md bg-muted px-2 py-0.5 text-xs font-medium text-foreground">
            {isDark ? t("dark") : t("light")}
          </span>
        </DropdownMenuItem>

        <DropdownMenuSub>
          <DropdownMenuSubTrigger className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-2">
            <Globe className="size-4 text-muted-foreground" />
            <span>{t("language")}</span>
          </DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="w-40 rounded-xl border border-border bg-popover p-1 shadow-elevated">
            <DropdownMenuRadioGroup
              value={localeCode}
              onValueChange={(value) => {
                setLocaleCode(value);
                const selected = SUPPORTED_UI_LANGUAGES.find(
                  (lang) => lang.code === value
                );
                if (selected) {
                  toast.success(
                    t("languageUpdatedToast", { language: selected.label })
                  );
                }
              }}
            >
              {SUPPORTED_UI_LANGUAGES.map((lang) => (
                <DropdownMenuRadioItem
                  key={lang.code}
                  value={lang.code}
                  className="cursor-pointer rounded-lg px-2 py-1.5"
                >
                  {lang.label}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuSubContent>
        </DropdownMenuSub>

        <DropdownMenuSeparator />

        <DropdownMenuItem
          render={<Link href="/billing" />}
          className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-2"
        >
          <Coins className="size-4 text-muted-foreground" />
          <span>{tCredits("label")}</span>
          <span className="font-tabular ml-auto text-xs font-medium">
            {summary.creditsRemaining === null
              ? tCredits("unknown")
              : format.number(summary.creditsRemaining)}
          </span>
        </DropdownMenuItem>

        <DropdownMenuItem
          render={<Link href="/account" />}
          className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-2"
        >
          <UserCog className="size-4 text-muted-foreground" />
          <span>{t("account")}</span>
        </DropdownMenuItem>

        <DropdownMenuItem
          variant="destructive"
          disabled={signingOut}
          onClick={() => void onSignOut()}
          className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-2"
        >
          <LogOut className="size-4" />
          <span>{t("signOut")}</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
