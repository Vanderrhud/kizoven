import Link from "next/link";
import { useTranslations } from "next-intl";
import { PublicShell } from "@/components/layout/PublicShell";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export default function NotFoundPage() {
  const t = useTranslations("errors");

  return (
    <PublicShell>
      <section className="mx-auto max-w-3xl px-4 py-20 sm:px-6 md:py-28">
        <div className="studio-surface space-y-6 p-8">
          <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
            {t("notFoundCode")}
          </p>
          <h1 className="font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
            {t("notFoundTitle")}
          </h1>
          <p className="max-w-md text-[15px] leading-relaxed text-muted-foreground">
            {t("notFoundBody")}
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Link
              href="/"
              className={cn(
                buttonVariants({ variant: "default", size: "lg" }),
                "cta-pill h-11 px-7 font-semibold hover:bg-[var(--primary-hover)]"
              )}
            >
              {t("backHome")}
            </Link>
            <Link
              href="/tools"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 px-6 font-medium"
              )}
            >
              {t("browseTools")}
            </Link>
          </div>
        </div>
      </section>
    </PublicShell>
  );
}
