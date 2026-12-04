"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { SiGoogle } from "@icons-pack/react-simple-icons";
import { Eye, EyeOff, Loader2, Mail, Scissors } from "lucide-react";
import { useTranslations } from "next-intl";
import { z } from "zod";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  buildAuthRoute,
  hasClipperUrlHandoff,
  sanitizeNextPath,
} from "@/lib/auth-handoff";

interface AuthFormCardProps {
  mode: "login" | "signup";
}

const emailSchema = z.string().trim().email();

export function AuthFormCard({ mode }: AuthFormCardProps) {
  const t = useTranslations("auth");
  const router = useRouter();
  const searchParams = useSearchParams();

  const rawNext = searchParams.get("next");
  const safeNext = sanitizeNextPath(rawNext);
  const nextParam = safeNext !== "/" ? safeNext : undefined;
  const hasVideoHandoff = hasClipperUrlHandoff(safeNext);

  const [fullName, setFullName] = React.useState("");
  const [email, setEmail] = React.useState(searchParams.get("email") || "");
  const [password, setPassword] = React.useState("");
  const [showPassword, setShowPassword] = React.useState(false);
  const [useMagicLink, setUseMagicLink] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const [submitting, setSubmitting] = React.useState(false);

  const isSignup = mode === "signup";
  const needsPassword = isSignup || !useMagicLink;

  function handleGoogleContinue() {
    setSubmitting(true);
    const target = buildAuthRoute("/auth/callback", {
      provider: "google",
      next: nextParam,
    });
    router.push(target);
  }

  function handleSubmit(ev: React.FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    setErrorMessage(null);

    if (isSignup && fullName.trim().length < 2) {
      setErrorMessage(t("invalidNameError"));
      return;
    }

    if (!emailSchema.safeParse(email).success) {
      setErrorMessage(t("invalidEmailError"));
      return;
    }

    if (needsPassword && password.length < 8) {
      setErrorMessage(t("invalidPasswordError"));
      return;
    }

    setSubmitting(true);

    if (isSignup || useMagicLink) {
      const verifyTarget = buildAuthRoute("/verify-email", {
        email: email.trim(),
        next: nextParam,
      });
      router.push(verifyTarget);
      return;
    }

    const callbackTarget = buildAuthRoute("/auth/callback", {
      provider: "email",
      next: nextParam,
    });
    router.push(callbackTarget);
  }

  const alternateHref = buildAuthRoute(isSignup ? "/login" : "/signup", {
    next: nextParam,
  });

  return (
    <div className="flex flex-col gap-5">
      <div className="space-y-2 text-center">
        <Badge
          variant="outline"
          className="rounded-full border-primary/30 bg-accent text-[11px] font-medium text-accent-foreground"
        >
          {t("previewBadge")}
        </Badge>
        <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
          {isSignup ? t("signupHeading") : t("loginHeading")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {isSignup ? t("signupBody") : t("loginBody")}
        </p>
      </div>

      {hasVideoHandoff && (
        <div className="flex items-start gap-2.5 rounded-xl border border-primary/25 bg-accent/70 px-3.5 py-2.5 text-xs text-accent-foreground">
          <Scissors className="mt-0.5 size-4 shrink-0 text-primary" />
          <span>{t("handoffBanner")}</span>
        </div>
      )}

      {/* Google OAuth Button */}
      <Button
        type="button"
        variant="outline"
        disabled={submitting}
        onClick={handleGoogleContinue}
        className="h-11 w-full rounded-full border-border bg-background text-sm font-medium hover:bg-muted"
      >
        <SiGoogle className="size-4" />
        {t("googleAction")}
      </Button>

      <div className="relative flex items-center justify-center">
        <span className="h-px w-full bg-border" />
        <span className="absolute bg-card px-3 text-xs text-muted-foreground">
          {t("orEmail")}
        </span>
      </div>

      {/* Email Form */}
      <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
        {isSignup && (
          <div className="space-y-1.5">
            <label
              htmlFor="auth-full-name"
              className="text-xs font-medium text-foreground"
            >
              {t("nameLabel")}
            </label>
            <Input
              id="auth-full-name"
              type="text"
              autoComplete="name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder={t("namePlaceholder")}
              className="h-10 rounded-xl"
            />
          </div>
        )}

        <div className="space-y-1.5">
          <label
            htmlFor="auth-email"
            className="text-xs font-medium text-foreground"
          >
            {t("emailLabel")}
          </label>
          <Input
            id="auth-email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder={t("emailPlaceholder")}
            className="h-10 rounded-xl"
          />
        </div>

        {needsPassword && (
          <div className="space-y-1.5">
            <label
              htmlFor="auth-password"
              className="text-xs font-medium text-foreground"
            >
              {t("passwordLabel")}
            </label>
            <div className="relative">
              <Input
                id="auth-password"
                type={showPassword ? "text" : "password"}
                autoComplete={isSignup ? "new-password" : "current-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={t("passwordPlaceholder")}
                className="h-10 rounded-xl pr-10"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={
                  showPassword ? t("hidePassword") : t("showPassword")
                }
                className="absolute top-1/2 right-3 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                {showPassword ? (
                  <EyeOff className="size-4" />
                ) : (
                  <Eye className="size-4" />
                )}
              </button>
            </div>
            {isSignup && (
              <p className="text-[11px] text-muted-foreground">
                {t("passwordHint")}
              </p>
            )}
          </div>
        )}

        {errorMessage && (
          <p
            role="alert"
            className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
          >
            {errorMessage}
          </p>
        )}

        <Button
          type="submit"
          disabled={submitting}
          className="cta-pill h-11 w-full bg-primary text-sm font-semibold text-primary-foreground hover:bg-primary-hover"
        >
          {submitting ? (
            <>
              <Loader2 className="size-4 animate-spin" />
              {t("submittingAction")}
            </>
          ) : isSignup ? (
            t("signupSubmit")
          ) : useMagicLink ? (
            <>
              <Mail className="size-4" />
              {t("magicLinkSubmit")}
            </>
          ) : (
            t("loginSubmit")
          )}
        </Button>

        {!isSignup && (
          <button
            type="button"
            onClick={() => {
              setUseMagicLink((prev) => !prev);
              setErrorMessage(null);
            }}
            className="text-center text-xs font-medium text-primary hover:underline"
          >
            {useMagicLink ? t("passwordToggle") : t("magicLinkToggle")}
          </button>
        )}
      </form>

      {isSignup && (
        <p className="text-center text-[11px] leading-relaxed text-muted-foreground">
          {t("termsNotice")}{" "}
          <a
            href="https://kizoven.com/terms"
            target="_blank"
            rel="noreferrer"
            className="text-foreground underline-offset-2 hover:underline"
          >
            {t("termsLink")}
          </a>{" "}
          ·{" "}
          <a
            href="https://kizoven.com/privacy"
            target="_blank"
            rel="noreferrer"
            className="text-foreground underline-offset-2 hover:underline"
          >
            {t("privacyLink")}
          </a>
        </p>
      )}

      <div className="luminous-divider" />

      <div className="space-y-2 text-center">
        <p className="text-xs text-muted-foreground">
          {isSignup ? t("hasAccountPrompt") : t("noAccountPrompt")}{" "}
          <Link
            href={alternateHref}
            className="font-semibold text-primary hover:underline"
          >
            {isSignup ? t("signInLink") : t("createAccountLink")}
          </Link>
        </p>
        <p className="text-[11px] text-muted-foreground/80">
          {t("previewFooter")}
        </p>
      </div>
    </div>
  );
}
