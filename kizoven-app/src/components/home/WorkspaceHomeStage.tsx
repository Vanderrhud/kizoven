"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  SiInstagram,
  SiTiktok,
  SiYoutube,
} from "@icons-pack/react-simple-icons";
import { Scissors, Sparkles } from "lucide-react";
import { motion } from "motion/react";
import { useTranslations } from "next-intl";
import { buttonVariants } from "@/components/ui/button";
import { DotPattern } from "@/components/ui/dot-pattern";
import { Button } from "@/components/ui/button";
import { TextLoop } from "@/components/ui/text-loop";
import { cn } from "@/lib/utils";

const ease = [0.22, 1, 0.36, 1] as const;

export function WorkspaceHomeStage() {
  const t = useTranslations("home");
  const router = useRouter();

  return (
    <div className="relative mx-auto max-w-6xl space-y-8 overflow-x-clip px-4 py-10 sm:px-8 sm:py-14">
      {/* Subtle Ambient DotPattern + Top Light */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-8 right-0 left-0 h-64 overflow-hidden [mask-image:radial-gradient(ellipse_at_top,black_30%,transparent_75%)]"
      >
        <DotPattern
          width={22}
          height={22}
          cr={1}
          className="text-primary/10 dark:text-primary/15"
        />
      </div>

      {/* Open Header */}
      <motion.section
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, ease }}
        className="relative flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between"
      >
        <div className="max-w-xl space-y-2">
          <h1 className="font-heading text-[32px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
            {t("heading")}
          </h1>
          <p className="text-[15px] leading-relaxed text-muted-foreground">
            {t("body")}
          </p>
        </div>

        <Button
          type="button"
          onClick={() => router.push("/clipper")}
          className="h-11 w-fit shrink-0 px-6 text-sm font-semibold"
        >
          <span>{t("primaryAction")}</span>
        </Button>
      </motion.section>

      <div className="luminous-divider" />

      {/* Seamless Edge-to-Edge Tool Cards with MagicUI BorderBeam + Motion Primitives Spotlight & TextLoop */}
      <section className="grid gap-5 md:grid-cols-2 lg:gap-6">
        <motion.article
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.42, delay: 0.06, ease }}
          className="group relative flex flex-col overflow-hidden rounded-xl border border-border bg-card/85 shadow-elevated backdrop-blur-sm transition-[border-color,box-shadow] duration-200 hover:border-primary/35 hover:shadow-[0_0_18px_-10px_var(--primary)]"
        >
          <Link
            href="/clipper"
            className="relative flex aspect-[16/9] w-full flex-col justify-between overflow-hidden border-b border-border/60 bg-[#0b1018] p-5 text-white"
          >
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_75%_25%,color-mix(in_srgb,var(--primary)_18%,transparent),transparent_62%)]"
            />
            <div className="relative flex items-center justify-between text-xs text-slate-300">
              <span className="inline-flex items-center gap-1.5 font-medium">
                <Scissors className="size-3.5 text-primary" />
                {t("clipperTitle")}
              </span>
              <span className="inline-flex items-center gap-2 text-slate-400">
                <SiYoutube className="size-3.5" />
                <SiTiktok className="size-3" />
                <SiInstagram className="size-3" />
              </span>
            </div>

            <div className="relative mx-auto flex h-28 w-24 flex-col items-center justify-between rounded-xl border border-primary/65 bg-white/5 p-2 shadow-[0_0_26px_-4px_color-mix(in_srgb,var(--primary)_25%,transparent)]">
              <div className="flex items-end gap-1 pt-2">
                {[0.5, 1, 0.65, 0.9, 0.55].map((h, i) => (
                  <motion.span
                    key={i}
                    animate={{ scaleY: [0.4, h, 0.35] }}
                    transition={{
                      duration: 1.1 + i * 0.14,
                      repeat: Infinity,
                      ease: "easeInOut",
                    }}
                    className="h-5 w-1 origin-bottom rounded-full bg-primary/90"
                  />
                ))}
              </div>
              <div className="w-full overflow-hidden rounded-full bg-primary px-2 py-0.5 text-center font-mono text-[9px] font-semibold text-primary-foreground">
                <TextLoop interval={2.2}>
                  <span>{t("clipperStageCaption")}</span>
                  <span>{t("clipperStageCaption2")}</span>
                  <span>{t("clipperStageCaption3")}</span>
                </TextLoop>
              </div>
            </div>

            <div className="relative h-1 w-full overflow-hidden rounded-full bg-white/10">
              <motion.div
                animate={{ x: ["-40%", "140%"] }}
                transition={{ duration: 3.2, repeat: Infinity, ease: "linear" }}
                className="h-full w-1/2 rounded-full bg-gradient-to-r from-transparent via-primary to-primary-hover"
              />
            </div>
          </Link>

          <div className="relative z-10 flex flex-1 flex-col gap-4 p-5 sm:p-6">
            <div className="flex items-center justify-between gap-3">
              <h2 className="font-heading text-xl font-bold tracking-[-0.02em] text-foreground">
                {t("clipperTitle")}
              </h2>
              <Link
                href="/clipper"
                className={cn(
                  buttonVariants({ variant: "default", size: "sm" }),
                  "h-9 px-4 text-xs font-semibold hover:bg-[var(--primary-hover)]"
                )}
              >
                {t("clipperAction")}
              </Link>
            </div>
            <p className="text-[15px] leading-relaxed text-muted-foreground">
              {t("clipperBody")}
            </p>
          </div>
        </motion.article>

        <motion.article
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.42, delay: 0.14, ease }}
          className="group relative flex flex-col overflow-hidden rounded-xl border border-border bg-card/85 shadow-elevated backdrop-blur-sm transition-[border-color,box-shadow] duration-200 hover:border-primary/35 hover:shadow-[0_0_18px_-10px_var(--primary)]"
        >
          <Link
            href="/upscaler"
            className="relative grid aspect-[16/9] w-full grid-cols-2 overflow-hidden border-b border-border/60 bg-[#0b1018] text-white"
          >
            {/* Animated 4x Scan Beam */}
            <motion.div
              aria-hidden="true"
              animate={{ left: ["18%", "82%", "18%"] }}
              transition={{
                duration: 4.5,
                repeat: Infinity,
                ease: "easeInOut",
              }}
              className="pointer-events-none absolute inset-y-0 z-10 w-px bg-primary shadow-[0_0_16px_2px_color-mix(in_srgb,var(--primary)_40%,transparent)]"
            />

            <div className="flex flex-col justify-between bg-[#192535]/80 p-5">
              <span className="font-tabular text-[11px] font-medium text-slate-400 uppercase">
                {t("upscalerBefore")}
              </span>
              <div className="mx-auto size-12 rounded-full bg-white/10 blur-[2px]" />
              <span className="font-tabular text-[11px] text-slate-500">
                480p
              </span>
            </div>

            <div className="relative flex flex-col justify-between bg-[#0b1018] p-5">
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_50%,color-mix(in_srgb,var(--primary)_16%,transparent),transparent_65%)]"
              />
              <span className="font-tabular relative inline-flex items-center gap-1 text-[11px] font-semibold text-primary uppercase">
                <Sparkles className="size-3" />
                {t("upscalerAfter")}
              </span>
              <div className="relative mx-auto size-12 rounded-full bg-white/25 ring-2 ring-primary/80 transition-transform duration-300 group-hover:scale-105" />
              <span className="font-tabular relative text-[11px] text-slate-200">
                1920p
              </span>
            </div>
          </Link>

          <div className="relative z-10 flex flex-1 flex-col gap-4 p-5 sm:p-6">
            <div className="flex items-center justify-between gap-3">
              <h2 className="font-heading text-xl font-bold tracking-[-0.02em] text-foreground">
                {t("upscalerTitle")}
              </h2>
              <Link
                href="/upscaler"
                className={cn(
                  buttonVariants({ variant: "outline", size: "sm" }),
                  "h-9 rounded-lg border-border/80 px-4 text-xs font-semibold hover:border-primary/40"
                )}
              >
                {t("upscalerAction")}
              </Link>
            </div>
            <p className="text-[15px] leading-relaxed text-muted-foreground">
              {t("upscalerBody")}
            </p>
          </div>
        </motion.article>
      </section>

      <div className="luminous-divider" />

      {/* Open Hairline Assets Strip */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-border bg-card/85 p-5 backdrop-blur-sm">
        <div className="flex flex-wrap items-baseline gap-3">
          <span className="text-xs font-semibold tracking-wider text-primary uppercase">
            {t("assetsLabel")}
          </span>
          <span className="text-[15px] text-muted-foreground">
            {t("assetsEmpty")}
          </span>
        </div>

        <Link
          href="/assets"
          className={cn(
            buttonVariants({ variant: "outline", size: "sm" }),
            "h-9 rounded-lg border-border/80 px-5 text-xs font-semibold hover:border-primary/40"
          )}
        >
          {t("assetsBrowse")}
        </Link>
      </section>
    </div>
  );
}
