"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import {
  buildAuthRoute,
  hasClipperUrlHandoff,
  sanitizeNextPath,
} from "@/lib/auth-handoff";

export function AuthCallbackView() {
  const t = useTranslations("auth");
  const router = useRouter();
  const searchParams = useSearchParams();

  const authError = searchParams.get("error")?.trim();
  const safeNext = sanitizeNextPath(searchParams.get("next"));
  const hasClipperHandoff = hasClipperUrlHandoff(safeNext);

  React.useEffect(() => {
    if (authError) return;
    const timer = window.setTimeout(() => {
      router.replace(safeNext);
    }, 1100);
    return () => window.clearTimeout(timer);
  }, [authError, router, safeNext]);

  if (authError) {
    const loginHref = buildAuthRoute("/login", {
      next: safeNext !== "/" ? safeNext : undefined,
    });
    return (
      <div className="flex flex-col items-center gap-5 text-center">
        <div className="flex size-14 items-center justify-center rounded-2xl bg-destructive/12 text-destructive">
          <AlertCircle className="size-7" />
        </div>
        <div className="space-y-2">
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
            {t("callbackErrorTitle")}
          </h1>
          <p className="text-sm leading-relaxed text-muted-foreground">
            {t("callbackErrorBody")}
          </p>
        </div>
        <Button
          render={<Link href={loginHref} />}
          className="cta-pill h-11 w-full bg-primary text-primary-foreground hover:bg-primary-hover"
        >
          {t("backToLogin")}
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center gap-5 py-2 text-center">
      <div className="relative flex size-14 items-center justify-center rounded-2xl bg-accent text-primary">
        <Loader2 className="size-7 animate-spin" />
        <CheckCircle2 className="absolute -right-1 -bottom-1 size-5 rounded-full bg-card text-emerald-500" />
      </div>

      <div className="space-y-2">
        <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
          {t("callbackTitle")}
        </h1>
        <p className="text-sm leading-relaxed text-muted-foreground">
          {hasClipperHandoff
            ? t("callbackClipperBody")
            : t("callbackDefaultBody")}
        </p>
      </div>

      <Button
        render={<Link href={safeNext} />}
        variant="outline"
        className="rounded-full"
      >
        {t("callbackContinueNow")}
      </Button>
    </div>
  );
}
