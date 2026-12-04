"use client";

import * as React from "react";
import Link from "next/link";
import { RefreshCw } from "lucide-react";
import { useTranslations } from "next-intl";
import { PublicShell } from "@/components/layout/PublicShell";
import { Button, buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface ErrorPageProps {
  reset: () => void;
}

export default function ErrorPage({ reset }: ErrorPageProps) {
  const t = useTranslations("errors");

  return (
    <PublicShell>
      <section className="mx-auto max-w-3xl px-4 py-20 sm:px-6 md:py-28">
        <div className="studio-surface space-y-6 p-8">
          <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
            {t("serverCode")}
          </p>
          <h1 className="font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
            {t("serverTitle")}
          </h1>
          <p className="max-w-md text-[15px] leading-relaxed text-muted-foreground">
            {t("serverBody")}
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Button
              type="button"
              size="lg"
              onClick={reset}
              className="cta-pill h-11 px-7 font-semibold hover:bg-[var(--primary-hover)]"
            >
              <RefreshCw className="size-4" />
              <span>{t("tryAgain")}</span>
            </Button>
            <Link
              href="/"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 px-6 font-medium"
              )}
            >
              {t("backHome")}
            </Link>
          </div>
        </div>
      </section>
    </PublicShell>
  );
}
