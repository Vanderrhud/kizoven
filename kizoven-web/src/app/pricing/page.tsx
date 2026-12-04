import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { PublicShell } from "@/components/layout/PublicShell";
import { buttonVariants } from "@/components/ui/button";
import { getAppUrl } from "@/lib/env";
import { cn } from "@/lib/utils";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("pricingPage");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "/pricing" },
  };
}

export default async function PricingPage() {
  const t = await getTranslations("pricingPage");
  const appUrl = getAppUrl();

  const faqs = [
    { q: t("faq1Q"), a: t("faq1A") },
    { q: t("faq2Q"), a: t("faq2A") },
    { q: t("faq3Q"), a: t("faq3A") },
  ];

  return (
    <PublicShell>
      <div className="mx-auto max-w-5xl space-y-12 px-4 py-12 sm:px-6 md:py-16">
        <header className="max-w-2xl space-y-5">
          <div className="inline-flex items-center gap-2 rounded-full border border-border/80 bg-card/80 px-3.5 py-1 text-xs font-semibold tracking-wider text-primary uppercase">
            <span className="size-1.5 rounded-full bg-primary" />
            <span>{t("eyebrow")}</span>
          </div>

          <h1 className="font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
            {t("heading")}
          </h1>

          <p className="text-[15px] leading-relaxed text-muted-foreground">
            {t("body")}
          </p>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <a
              href={`${appUrl.replace(/\/+$/, "")}/signup`}
              className={cn(
                buttonVariants({ variant: "default", size: "lg" }),
                "cta-pill h-11 px-7 font-semibold hover:bg-[var(--primary-hover)]"
              )}
            >
              {t("primaryAction")}
            </a>

            <Link
              href="/contact"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 bg-card/70 px-6 font-medium hover:border-primary/40"
              )}
            >
              {t("secondaryAction")}
            </Link>
          </div>
        </header>

        <div className="luminous-divider" />

        <section className="space-y-8">
          <div className="max-w-2xl space-y-2">
            <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
              {t("walletTitle")}
            </h2>
            <p className="text-[15px] leading-relaxed text-muted-foreground">
              {t("walletBody")}
            </p>
          </div>

          <div className="grid gap-8 md:grid-cols-3">
            {[
              { label: t("point1Label"), value: t("point1Value") },
              { label: t("point2Label"), value: t("point2Value") },
              { label: t("point3Label"), value: t("point3Value") },
            ].map((item) => (
              <div
                key={item.label}
                className="space-y-2 border-t border-border/80 pt-5"
              >
                <h3 className="font-heading text-lg font-bold tracking-[-0.02em] text-foreground">
                  {item.label}
                </h3>
                <p className="text-[15px] leading-relaxed text-muted-foreground">
                  {item.value}
                </p>
              </div>
            ))}
          </div>
        </section>

        <div className="luminous-divider" />

        <section className="max-w-3xl space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
              {t("faqTitle")}
            </h2>
            <Link
              href="/legal/refund"
              className={cn(
                buttonVariants({ variant: "outline", size: "sm" }),
                "h-9 rounded-full border-border/80 px-4 text-xs font-semibold text-primary hover:border-primary/40"
              )}
            >
              {t("refundLink")}
            </Link>
          </div>

          <div className="divide-y divide-border/80">
            {faqs.map((item) => (
              <div key={item.q} className="space-y-1.5 py-5 first:pt-0">
                <h3 className="font-heading text-base font-bold tracking-[-0.02em] text-foreground">
                  {item.q}
                </h3>
                <p className="text-[15px] leading-relaxed text-muted-foreground">
                  {item.a}
                </p>
              </div>
            ))}
          </div>
        </section>
      </div>
    </PublicShell>
  );
}
