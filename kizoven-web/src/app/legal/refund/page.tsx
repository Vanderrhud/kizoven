import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { LegalPageLayout } from "@/components/public/LegalPageLayout";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("legalPages");
  return {
    title: t("refundTitle"),
    description: t("refundDescription"),
    alternates: { canonical: "/legal/refund" },
  };
}

export default async function RefundPage() {
  const t = await getTranslations("legalPages");

  return (
    <LegalPageLayout
      activeSlug="refund"
      title={t("refundTitle")}
      description={t("refundDescription")}
      sections={[
        { title: t("refund.s1Title"), body: t("refund.s1Body") },
        { title: t("refund.s2Title"), body: t("refund.s2Body") },
        { title: t("refund.s3Title"), body: t("refund.s3Body") },
      ]}
    />
  );
}
