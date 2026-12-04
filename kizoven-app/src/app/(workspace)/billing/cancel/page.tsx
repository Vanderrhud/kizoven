"use client";

import Link from "next/link";
import { CircleX } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";

export default function BillingCancelPage() {
  const t = useTranslations("billing");

  return (
    <div className="mx-auto flex min-h-[65vh] w-full max-w-lg items-center justify-center py-10">
      <section className="studio-surface flex w-full flex-col items-center gap-5 px-6 py-10 text-center sm:px-8">
        <div className="flex size-14 items-center justify-center rounded-2xl bg-muted text-muted-foreground">
          <CircleX className="size-7" />
        </div>
        <div className="space-y-2">
          <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground">
            {t("cancelTitle")}
          </h1>
          <p className="text-sm leading-relaxed text-muted-foreground">
            {t("cancelBody")}
          </p>
        </div>
        <div className="flex w-full flex-col gap-2.5 pt-1 sm:flex-row sm:justify-center">
          <Button
            render={<Link href="/billing" />}
            className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
          >
            {t("cancelPrimary")}
          </Button>
          <Button
            render={<Link href="/" />}
            variant="outline"
            className="rounded-full"
          >
            {t("cancelSecondary")}
          </Button>
        </div>
      </section>
    </div>
  );
}
