import type { Metadata } from "next";
import Link from "next/link";
import { Mail } from "lucide-react";
import { getTranslations } from "next-intl/server";
import { PublicShell } from "@/components/layout/PublicShell";
import { ContactForm } from "@/components/public/ContactForm";
import { BorderBeam } from "@/components/ui/border-beam";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("contactPage");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "/contact" },
  };
}

export default async function ContactPage() {
  const t = await getTranslations("contactPage");

  return (
    <PublicShell>
      <div className="mx-auto max-w-5xl space-y-10 px-4 py-12 sm:px-6 md:py-16">
        <header className="max-w-2xl space-y-4">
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
        </header>

        <div className="luminous-divider" />

        <div className="grid gap-10 md:grid-cols-12">
          {/* Open editorial support details on left */}
          <div className="space-y-6 md:col-span-5">
            <div className="space-y-2">
              <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                {t("directHeading")}
              </p>
              <a
                href={`mailto:${t("directEmail")}`}
                className="inline-flex items-center gap-2 text-base font-semibold text-primary hover:text-[var(--primary-hover)]"
              >
                <Mail className="size-4" />
                <span>{t("directEmail")}</span>
              </a>
            </div>

            <div className="space-y-1.5 border-t border-border/80 pt-5">
              <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                {t("responseLabel")}
              </p>
              <p className="text-[15px] text-foreground">
                {t("responseValue")}
              </p>
            </div>

            <div className="space-y-2.5 border-t border-border/80 pt-5">
              <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                {t("helpfulHeading")}
              </p>
              <ul className="space-y-2 text-sm">
                <li>
                  <Link
                    href="/pricing"
                    className="text-muted-foreground hover:text-primary"
                  >
                    {t("pricingLink")}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/legal/refund"
                    className="text-muted-foreground hover:text-primary"
                  >
                    {t("refundLink")}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/legal/privacy"
                    className="text-muted-foreground hover:text-primary"
                  >
                    {t("privacyLink")}
                  </Link>
                </li>
              </ul>
            </div>
          </div>

          {/* Single focal form surface on right */}
          <div className="studio-surface relative space-y-5 overflow-hidden p-6 sm:p-8 md:col-span-7">
            <BorderBeam
              size={180}
              duration={9}
              borderWidth={1.5}
              colorFrom="#3B82F6"
              colorTo="#93C5FD"
            />
            <h2 className="font-heading text-xl font-bold tracking-[-0.02em] text-foreground">
              {t("formHeading")}
            </h2>
            <ContactForm />
          </div>
        </div>
      </div>
    </PublicShell>
  );
}
