import type { Metadata } from "next";
import Link from "next/link";
import { Scissors } from "lucide-react";
import { getTranslations } from "next-intl/server";
import { PublicShell } from "@/components/layout/PublicShell";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("toolsHub");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "/tools" },
  };
}

export default async function ToolsHubPage() {
  const t = await getTranslations("toolsHub");
  const tShowcase = await getTranslations("showcase");

  return (
    <PublicShell>
      <div className="mx-auto max-w-6xl space-y-12 px-4 py-12 sm:px-6 md:py-16">
        <header className="space-y-5">
          <nav
            aria-label="Breadcrumb"
            className="flex items-center gap-2 text-xs text-muted-foreground"
          >
            <Link href="/" className="hover:text-foreground">
              {t("breadcrumbHome")}
            </Link>
            <span>/</span>
            <span className="font-medium text-foreground">
              {t("breadcrumbTools")}
            </span>
          </nav>

          <div className="inline-flex items-center gap-2 rounded-full border border-border/80 bg-card/80 px-3.5 py-1 text-xs font-semibold tracking-wider text-primary uppercase">
            <span className="size-1.5 rounded-full bg-primary" />
            <span>{t("eyebrow")}</span>
          </div>

          <h1 className="max-w-2xl font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
            {t("heading")}
          </h1>
          <p className="max-w-xl text-[15px] leading-relaxed text-muted-foreground">
            {t("body")}
          </p>

          <div className="pt-1">
            <Link
              href="/pricing"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 bg-card/70 px-6 font-medium hover:border-primary/40"
              )}
            >
              {t("openPricing")}
            </Link>
          </div>
        </header>

        <div className="luminous-divider" />

        <section className="space-y-14">
          {/* Tool 01: Video Clipper (open alternating row, zero nested boxes) */}
          <div className="grid items-center gap-10 md:grid-cols-12">
            <div className="space-y-4 md:col-span-6">
              <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
                {tShowcase("video.index")}
              </p>
              <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
                {tShowcase("video.title")}
              </h2>
              <p className="text-[15px] leading-relaxed text-muted-foreground">
                {tShowcase("video.body")}
              </p>
              <div className="pt-1">
                <Link
                  href="/tools/video-clipper"
                  className={cn(
                    buttonVariants({ variant: "default", size: "lg" }),
                    "cta-pill h-11 px-6 font-semibold hover:bg-[var(--primary-hover)]"
                  )}
                >
                  {tShowcase("video.cta")}
                </Link>
              </div>
            </div>

            <Link href="/tools/video-clipper" className="block md:col-span-6">
              <div className="studio-stage relative flex aspect-[16/10] w-full flex-col justify-between overflow-hidden bg-slate-950 p-6 text-white hover:-translate-y-1">
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_80%_20%,rgba(59,130,246,0.28),transparent_55%)]"
                />
                <div className="relative flex items-center justify-between text-xs text-slate-300">
                  <span className="inline-flex items-center gap-1.5 font-medium">
                    <Scissors className="size-3.5 text-primary" />
                    {tShowcase("video.previewBadge")}
                  </span>
                  <span className="font-tabular text-slate-400">
                    {tShowcase("video.previewMetric")}
                  </span>
                </div>
                <div className="relative mx-auto flex h-32 w-24 items-end justify-center rounded-lg border border-primary/70 bg-white/5 p-2 shadow-[0_0_24px_-4px_rgba(59,130,246,0.5)]">
                  <span className="rounded-full bg-primary px-2.5 py-0.5 text-[10px] font-semibold text-white">
                    {tShowcase("video.previewSubtitle")}
                  </span>
                </div>
                <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-white/10">
                  <div className="h-full w-2/3 rounded-full bg-primary" />
                </div>
              </div>
            </Link>
          </div>
        </section>
      </div>
    </PublicShell>
  );
}
