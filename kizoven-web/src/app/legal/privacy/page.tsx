import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { LegalPageLayout } from "@/components/public/LegalPageLayout";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("legalPages");
  return {
    title: t("privacyTitle"),
    description: t("privacyDescription"),
    alternates: { canonical: "/legal/privacy" },
  };
}

export default async function PrivacyPage() {
  const t = await getTranslations("legalPages");

  return (
    <LegalPageLayout
      activeSlug="privacy"
      title={t("privacyTitle")}
      description={t("privacyDescription")}
      sections={[
        { title: t("privacy.s1Title"), body: t("privacy.s1Body") },
        { title: t("privacy.s2Title"), body: t("privacy.s2Body") },
        { title: t("privacy.s3Title"), body: t("privacy.s3Body") },
      ]}
    />
  );
}
