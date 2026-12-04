import type { Metadata } from "next";
import Link from "next/link";
import { Play, Scissors } from "lucide-react";
import { getTranslations } from "next-intl/server";
import { PublicShell } from "@/components/layout/PublicShell";
import { JsonLdScript } from "@/components/public/JsonLdScript";
import { VideoUrlHandoffForm } from "@/components/public/VideoUrlHandoffForm";
import { getAppUrl, getWebUrl } from "@/lib/env";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("videoClipperPage");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "/tools/video-clipper" },
  };
}

export default async function VideoClipperLandingPage() {
  const t = await getTranslations("videoClipperPage");
  const tHub = await getTranslations("toolsHub");
  const appUrl = getAppUrl();
  const webUrl = getWebUrl();

  const faqs = [
    { q: t("faq1Q"), a: t("faq1A") },
    { q: t("faq2Q"), a: t("faq2A") },
    { q: t("faq3Q"), a: t("faq3A") },
  ];

  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "SoftwareApplication",
        name: "Kizoven Video Clipper",
        applicationCategory: "MultimediaApplication",
        operatingSystem: "Web",
        url: `${webUrl.replace(/\/+$/, "")}/tools/video-clipper`,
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
          <div className="space-y-6 lg:col-span-7">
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

            <VideoUrlHandoffForm appUrl={appUrl} />
          </div>

          <div className="flex justify-center lg:col-span-5 lg:justify-end">
            <div className="studio-stage relative flex aspect-[9/16] w-full max-w-[290px] flex-col justify-between overflow-hidden bg-slate-950 p-5 text-white">
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_24%,rgba(59,130,246,0.34),transparent_60%)]"
              />
              <div className="relative flex items-center justify-between text-xs">
                <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
                  <Scissors className="size-3.5 text-primary" />
                  {t("stageTitle")}
                </span>
                <span className="font-tabular text-slate-400">
                  {t("stageDuration")}
                </span>
              </div>

              <div className="relative flex flex-1 items-center justify-center">
                <div className="cta-pill flex size-12 items-center justify-center bg-primary/95 text-white">
                  <Play className="ml-0.5 size-5 fill-white text-white" />
                </div>
              </div>

              <p className="relative rounded-full bg-primary px-3 py-1.5 text-center text-xs font-semibold text-white">
                {t("stageQuote")}
              </p>
            </div>
          </div>
        </section>

        <div className="luminous-divider" />

        {/* Editorial 3-Step Workflow (open hairline layout, no box wall) */}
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

        {/* Editorial Capabilities */}
        <section className="space-y-8">
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground sm:text-3xl">
            {t("capabilitiesTitle")}
          </h2>

          <div className="grid gap-8 sm:grid-cols-2">
            {[
              { title: t("cap1Title"), body: t("cap1Body") },
              { title: t("cap2Title"), body: t("cap2Body") },
              { title: t("cap3Title"), body: t("cap3Body") },
              { title: t("cap4Title"), body: t("cap4Body") },
            ].map((cap) => (
              <div key={cap.title} className="space-y-1.5">
                <h3 className="font-heading text-lg font-bold tracking-[-0.02em] text-foreground">
                  {cap.title}
                </h3>
                <p className="text-[15px] leading-relaxed text-muted-foreground">
                  {cap.body}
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
