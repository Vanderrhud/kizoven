"use client";

import * as React from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { MailCheck, RefreshCw } from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { buildAuthRoute, sanitizeNextPath } from "@/lib/auth-handoff";

const RESEND_COOLDOWN_SECONDS = 60;

export function VerifyEmailView() {
  const t = useTranslations("auth");
  const searchParams = useSearchParams();

  const email = searchParams.get("email")?.trim() || t("verifyFallbackEmail");
  const safeNext = sanitizeNextPath(searchParams.get("next"));
  const nextParam = safeNext !== "/" ? safeNext : undefined;

  const [secondsLeft, setSecondsLeft] = React.useState(RESEND_COOLDOWN_SECONDS);

  React.useEffect(() => {
    if (secondsLeft <= 0) return;
    const timer = window.setInterval(() => {
      setSecondsLeft((prev) => (prev > 1 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [secondsLeft]);

  function handleResend() {
    if (secondsLeft > 0) return;
    setSecondsLeft(RESEND_COOLDOWN_SECONDS);
    toast.success(t("resentToast"));
  }

  const changeEmailHref = buildAuthRoute("/signup", {
    next: nextParam,
  });
  const previewCallbackHref = buildAuthRoute("/auth/callback", {
    provider: "email",
    next: nextParam,
  });

  return (
    <div className="flex flex-col items-center gap-5 text-center">
      <div className="flex size-14 items-center justify-center rounded-2xl bg-accent text-primary">
        <MailCheck className="size-7" />
      </div>

      <div className="space-y-2">
        <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
          {t("verifyHeading")}
        </h1>
        <p className="text-sm leading-relaxed text-muted-foreground">
          {t("verifyBody", { email })}
        </p>
      </div>

      <div className="flex w-full flex-col gap-2.5 pt-1">
        <Button
          type="button"
          variant="outline"
          disabled={secondsLeft > 0}
          onClick={handleResend}
          className="h-11 w-full rounded-full"
        >
          <RefreshCw className="size-4" />
          {secondsLeft > 0
            ? t("resendWaiting", { seconds: secondsLeft })
            : t("resendReady")}
        </Button>

        <Button
          render={<Link href={previewCallbackHref} />}
          className="cta-pill h-11 w-full bg-primary text-sm font-semibold text-primary-foreground hover:bg-primary-hover"
        >
          {t("continuePreview")}
        </Button>
      </div>

      <Link
        href={changeEmailHref}
        className="text-xs font-medium text-muted-foreground hover:text-primary hover:underline"
      >
        {t("useDifferentEmail")}
      </Link>
    </div>
  );
}
