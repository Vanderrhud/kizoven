"use client";

import Link from "next/link";
import { AlertTriangle, Compass, Lock, RefreshCw } from "lucide-react";
import { useTranslations } from "next-intl";
import { KizovenLogo } from "@/components/brand/KizovenLogo";
import { Button } from "@/components/ui/button";

interface AccessGuardStateProps {
  variant: "not-found" | "error" | "forbidden";
  onRetry?: () => void;
}

export function AccessGuardState({ variant, onRetry }: AccessGuardStateProps) {
  const t = useTranslations("guards");

  const config =
    variant === "not-found"
      ? {
          code: t("notFoundCode"),
          title: t("notFoundTitle"),
          body: t("notFoundBody"),
          icon: Compass,
          tone: "bg-accent text-primary",
        }
      : variant === "forbidden"
        ? {
            code: t("forbiddenCode"),
            title: t("forbiddenTitle"),
            body: t("forbiddenBody"),
            icon: Lock,
            tone: "bg-amber-500/12 text-amber-600 dark:text-amber-400",
          }
        : {
            code: t("errorCode"),
            title: t("errorTitle"),
            body: t("errorBody"),
            icon: AlertTriangle,
            tone: "bg-destructive/12 text-destructive",
          };

  const Icon = config.icon;

  return (
    <div className="flex min-h-[75vh] w-full flex-col items-center justify-center px-4 py-12">
      <div className="studio-surface flex w-full max-w-md flex-col items-center gap-5 px-6 py-10 text-center sm:px-8">
        <KizovenLogo size="md" />

        <div
          className={`flex size-14 items-center justify-center rounded-2xl ${config.tone}`}
        >
          <Icon className="size-7" />
        </div>

        <div className="space-y-2">
          <span className="font-tabular inline-block rounded-full border border-border bg-muted px-3 py-0.5 text-xs font-semibold text-muted-foreground">
            {config.code}
          </span>
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
            {config.title}
          </h1>
          <p className="text-sm leading-relaxed text-muted-foreground">
            {config.body}
          </p>
        </div>

        <div className="flex w-full flex-col gap-2.5 pt-1 sm:flex-row sm:justify-center">
          {variant === "error" && onRetry ? (
            <Button
              type="button"
              onClick={onRetry}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              <RefreshCw className="size-4" />
              {t("retryAction")}
            </Button>
          ) : (
            <Button
              render={<Link href="/" />}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              {t("backWorkspace")}
            </Button>
          )}

          {variant === "forbidden" ? (
            <Button
              render={<Link href="/login" />}
              variant="outline"
              className="rounded-full"
            >
              {t("switchAccount")}
            </Button>
          ) : variant === "error" ? (
            <Button
              render={<Link href="/" />}
              variant="outline"
              className="rounded-full"
            >
              {t("backWorkspace")}
            </Button>
          ) : (
            <Button
              render={<Link href="/clipper" />}
              variant="outline"
              className="rounded-full"
            >
              {t("openClipper")}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
