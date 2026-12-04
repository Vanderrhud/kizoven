"use client";

import Link from "next/link";
import { CheckCircle2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";

export default function BillingSuccessPage() {
  const t = useTranslations("billing");

  return (
    <div className="mx-auto flex min-h-[65vh] w-full max-w-lg items-center justify-center py-10">
      <section className="studio-surface flex w-full flex-col items-center gap-5 px-6 py-10 text-center sm:px-8">
        <div className="flex size-14 items-center justify-center rounded-2xl bg-emerald-500/12 text-emerald-600 dark:text-emerald-400">
          <CheckCircle2 className="size-7" />
        </div>
        <div className="space-y-2">
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
            {t("successTitle")}
          </h1>
          <p className="text-sm leading-relaxed text-muted-foreground">
            {t("successBody")}
          </p>
        </div>
        <div className="flex w-full flex-col gap-2.5 pt-1 sm:flex-row sm:justify-center">
          <Button
            render={<Link href="/" />}
            className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
          >
            {t("successPrimary")}
          </Button>
          <Button
            render={<Link href="/billing" />}
            variant="outline"
            className="rounded-full"
          >
            {t("successSecondary")}
          </Button>
        </div>
      </section>
    </div>
  );
}
