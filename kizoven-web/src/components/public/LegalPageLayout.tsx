import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { PublicShell } from "@/components/layout/PublicShell";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface LegalSection {
  title: string;
  body: string;
}

interface LegalPageLayoutProps {
  title: string;
  description: string;
  sections: LegalSection[];
  activeSlug: "terms" | "privacy" | "refund";
}

export async function LegalPageLayout({
  title,
  description,
  sections,
  activeSlug,
}: LegalPageLayoutProps) {
  const tLegal = await getTranslations("legalPages");
  const tFooter = await getTranslations("footer");

  const navLinks = [
    { slug: "terms", href: "/legal/terms", label: tFooter("terms") },
    { slug: "privacy", href: "/legal/privacy", label: tFooter("privacy") },
    { slug: "refund", href: "/legal/refund", label: tFooter("refund") },
  ] as const;

  return (
    <PublicShell>
      <article className="mx-auto max-w-4xl space-y-10 px-4 py-12 sm:px-6 md:py-16">
        <header className="space-y-4">
          <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
            {tLegal("updatedLabel")}
          </p>
          <h1 className="font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
            {title}
          </h1>
          <p className="max-w-2xl text-[15px] leading-relaxed text-muted-foreground">
            {description}
          </p>

          <nav
            aria-label="Legal documents"
            className="flex flex-wrap items-center gap-2 pt-2 text-sm"
          >
            {navLinks.map((item) => (
              <Link
                key={item.slug}
                href={item.href}
                className={cn(
                  "rounded-full border px-4 py-1.5 text-xs font-semibold transition-colors",
                  item.slug === activeSlug
                    ? "border-primary bg-accent text-primary"
                    : "border-border/80 bg-card text-muted-foreground hover:border-primary/40 hover:text-foreground"
                )}
              >
                {item.label}
              </Link>
            ))}
          </nav>
        </header>

        <div className="luminous-divider" />

        {/* Open editorial legal body (no outer card box) */}
        <div className="max-w-3xl space-y-9">
          {sections.map((section) => (
            <section key={section.title} className="space-y-2.5">
              <h2 className="font-heading text-xl font-bold tracking-[-0.02em] text-foreground">
                {section.title}
              </h2>
              <p className="text-[15px] leading-relaxed text-muted-foreground">
                {section.body}
              </p>
            </section>
          ))}
        </div>

        <div className="luminous-divider" />

        <div>
          <Link
            href="/contact"
            className={cn(
              buttonVariants({ variant: "outline", size: "lg" }),
              "h-10 rounded-full border-border/80 px-6 text-sm font-semibold hover:border-primary/40"
            )}
          >
            {tFooter("contact")}
          </Link>
        </div>
      </article>
    </PublicShell>
  );
}
