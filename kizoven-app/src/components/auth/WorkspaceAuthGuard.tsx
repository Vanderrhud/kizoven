"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, Loader2, RefreshCw } from "lucide-react";
import { useTranslations } from "next-intl";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { Button } from "@/components/ui/button";
import { buildAuthRoute, sanitizeNextPath } from "@/lib/auth-handoff";

export function WorkspaceAuthGuard({
  children,
}: {
  children: React.ReactNode;
}) {
  const t = useTranslations("auth");
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { status, user, refreshSession } = useAuthSession();

  const search = searchParams.toString();
  const currentPath = React.useMemo(
    () => sanitizeNextPath(search ? `${pathname}?${search}` : pathname),
    [pathname, search]
  );
  const loginHref = React.useMemo(
    () => buildAuthRoute("/login", { next: currentPath }),
    [currentPath]
  );

  React.useEffect(() => {
    if (status === "unauthenticated") {
      router.replace(loginHref);
    }
  }, [loginHref, router, status]);

  if (status === "error") {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center bg-background px-4 py-10 text-center">
        <div className="studio-surface flex w-full max-w-md flex-col items-center gap-4 p-6 sm:p-8">
          <div className="flex size-12 items-center justify-center rounded-2xl bg-destructive/12 text-destructive">
            <AlertCircle className="size-6" />
          </div>
          <div className="space-y-1.5">
            <h1 className="font-heading text-xl font-bold tracking-tight text-foreground">
              {t("sessionErrorTitle")}
            </h1>
            <p className="text-sm text-muted-foreground">
              {t("sessionErrorBody")}
            </p>
          </div>
          <div className="flex w-full flex-col gap-2 sm:flex-row">
            <Button
              type="button"
              onClick={() => void refreshSession()}
              className="cta-pill h-10 flex-1 bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              <RefreshCw className="size-4" />
              {t("sessionRetryAction")}
            </Button>
            <Button
              render={<Link href={loginHref} />}
              variant="outline"
              className="h-10 flex-1 rounded-full"
            >
              {t("signInLink")}
            </Button>
          </div>
        </div>
      </div>
    );
  }

  if (status !== "authenticated" || !user) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background px-4 text-center">
        <Loader2 className="size-7 animate-spin text-primary" />
        <p className="text-sm text-muted-foreground">{t("sessionChecking")}</p>
      </div>
    );
  }

  return <>{children}</>;
}
