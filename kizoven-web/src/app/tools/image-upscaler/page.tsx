import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { PublicShell } from "@/components/layout/PublicShell";
import { BeforeAfterPreview } from "@/components/public/BeforeAfterPreview";
import { JsonLdScript } from "@/components/public/JsonLdScript";
import { buttonVariants } from "@/components/ui/button";
import { getAppUrl, getWebUrl } from "@/lib/env";
import { cn } from "@/lib/utils";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("imageUpscalerPage");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "/tools/image-upscaler" },
  };
}

export default async function ImageUpscalerLandingPage() {
  const t = await getTranslations("imageUpscalerPage");
  const tHub = await getTranslations("toolsHub");
  const appUrl = getAppUrl();
  const webUrl = getWebUrl();

  const faqs = [
    { q: t("faq1Q"), a: t("faq1A") },
    { q: t("faq2Q"), a: t("faq2A") },
  ];

  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "SoftwareApplication",
        name: "Kizoven Image Upscaler",
        applicationCategory: "MultimediaApplication",
        operatingSystem: "Web",
        url: `${webUrl.replace(/\/+$/, "")}/tools/image-upscaler`,
        description: t("metaDescription"),
      },
      {
        "@type": "FAQPage",
        mainEntity: faqs.map((item) => ({
          "@type": "Question",
          name: item.q,
          acceptedAnswer: {
            "@type": "Answer",
            text: item.a,
          },
        })),
      },
    ],
  };

  return (
    <PublicShell>
      <JsonLdScript data={jsonLd} />

      <div className="mx-auto max-w-6xl space-y-12 px-4 py-12 sm:px-6 md:py-16">
        {/* Open-Canvas Split Asymmetric Hero */}
        <section className="grid items-center gap-12 lg:grid-cols-12">
          <div className="space-y-6 lg:col-span-6">
            <nav
              aria-label="Breadcrumb"
              className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground"
            >
              <Link href="/" className="hover:text-foreground">
                {tHub("breadcrumbHome")}
              </Link>
              <span>/</span>
              <Link href="/tools" className="hover:text-foreground">
                {tHub("breadcrumbTools")}
              </Link>
              <span>/</span>
              <span className="font-medium text-foreground">
                {t("breadcrumb")}
              </span>
            </nav>

            <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
              {t("eyebrow")}
            </p>

            <h1 className="font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
              {t("heading")}
            </h1>

            <p className="max-w-xl text-[15px] leading-relaxed text-muted-foreground">
              {t("body")}
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <a
                href={`${appUrl.replace(/\/+$/, "")}/upscaler`}
                className={cn(
                  buttonVariants({ variant: "default", size: "lg" }),
                  "cta-pill h-11 px-7 font-semibold hover:bg-[var(--primary-hover)]"
                )}
              >
                {t("primaryAction")}
              </a>

              <Link
                href="/pricing"
                className={cn(
                  buttonVariants({ variant: "outline", size: "lg" }),
                  "h-11 rounded-full border-border/80 bg-card/70 px-6 font-medium hover:border-primary/40"
                )}
              >
                {t("secondaryAction")}
              </Link>
            </div>
          </div>

          <div className="lg:col-span-6">
            <BeforeAfterPreview />
          </div>
        </section>

        <div className="luminous-divider" />

        {/* Editorial 3-Step Workflow */}
        <section className="space-y-8">
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground sm:text-3xl">
            {t("stepsTitle")}
          </h2>

          <div className="grid gap-8 md:grid-cols-3">
            {[
              {
                index: t("step1Index"),
                title: t("step1Title"),
                body: t("step1Body"),
              },
              {
                index: t("step2Index"),
                title: t("step2Title"),
                body: t("step2Body"),
              },
              {
                index: t("step3Index"),
                title: t("step3Title"),
                body: t("step3Body"),
              },
            ].map((step) => (
              <div
                key={step.index}
                className="space-y-2 border-t border-border/80 pt-5"
              >
                <p className="font-tabular text-xs font-semibold text-primary">
                  {step.index}
                </p>
                <h3 className="font-heading text-lg font-bold tracking-[-0.02em] text-foreground">
                  {step.title}
                </h3>
                <p className="text-[15px] leading-relaxed text-muted-foreground">
                  {step.body}
                </p>
              </div>
            ))}
          </div>
        </section>

        <div className="luminous-divider" />

        {/* Editorial Use Cases */}
        <section className="space-y-8">
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground sm:text-3xl">
            {t("useCasesTitle")}
          </h2>

          <div className="grid gap-8 md:grid-cols-3">
            {[
              { title: t("useCase1Title"), body: t("useCase1Body") },
              { title: t("useCase2Title"), body: t("useCase2Body") },
              { title: t("useCase3Title"), body: t("useCase3Body") },
            ].map((item) => (
              <div key={item.title} className="space-y-1.5">
                <h3 className="font-heading text-lg font-bold tracking-[-0.02em] text-foreground">
                  {item.title}
                </h3>
                <p className="text-[15px] leading-relaxed text-muted-foreground">
                  {item.body}
                </p>
              </div>
            ))}
          </div>
        </section>

        <div className="luminous-divider" />

        {/* Clean Hairline FAQ */}
        <section className="max-w-3xl space-y-6">
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
            {t("faqTitle")}
          </h2>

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
