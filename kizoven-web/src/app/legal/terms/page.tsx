import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { LegalPageLayout } from "@/components/public/LegalPageLayout";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("legalPages");
  return {
    title: t("termsTitle"),
    description: t("termsDescription"),
    alternates: { canonical: "/legal/terms" },
  };
}

export default async function TermsPage() {
  const t = await getTranslations("legalPages");

  return (
    <LegalPageLayout
      activeSlug="terms"
      title={t("termsTitle")}
      description={t("termsDescription")}
      sections={[
        { title: t("terms.s1Title"), body: t("terms.s1Body") },
        { title: t("terms.s2Title"), body: t("terms.s2Body") },
        { title: t("terms.s3Title"), body: t("terms.s3Body") },
      ]}
    />
  );
}
