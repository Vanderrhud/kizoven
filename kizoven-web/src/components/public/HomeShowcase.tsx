"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { SiInstagram, SiTiktok, SiYoutube } from "@icons-pack/react-simple-icons";
import { Play, Scissors, Sparkles } from "lucide-react";
import { motion } from "motion/react";
import { useTranslations } from "next-intl";
import { AnimatedShinyText } from "@/components/ui/animated-shiny-text";
import { BorderBeam } from "@/components/ui/border-beam";
import { buttonVariants } from "@/components/ui/button";
import { DotPattern } from "@/components/ui/dot-pattern";
import { ShimmerButton } from "@/components/ui/shimmer-button";
import { TextLoop } from "@/components/ui/text-loop";
import { cn } from "@/lib/utils";

interface HomeShowcaseProps {
  appUrl: string;
}

const ease = [0.22, 1, 0.36, 1] as const;

export function HomeShowcase({ appUrl }: HomeShowcaseProps) {
  const tHero = useTranslations("hero");
  const tShowcase = useTranslations("showcase");
  const router = useRouter();

  return (
    <div className="relative overflow-x-clip bg-background">
      {/* Subtle Ambient DotPattern + Soft Top Light */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-0 right-0 left-0 h-[440px] overflow-hidden [mask-image:radial-gradient(ellipse_at_top,black_32%,transparent_76%)]"
      >
        <DotPattern
          width={24}
          height={24}
          cr={1}
          className="text-primary/25 dark:text-primary/30"
        />
      </div>

      {/* Open-Canvas Split Asymmetric Hero (no outer card wrapper) */}
      <section className="relative mx-auto max-w-6xl px-4 py-12 sm:px-6 md:py-16">
        <div className="grid items-center gap-12 lg:grid-cols-12">
          <motion.div
            initial={{ opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.42, ease }}
            className="flex flex-col items-start gap-6 lg:col-span-7"
          >
            <div className="inline-flex items-center gap-2 rounded-full border border-border/80 bg-card/85 px-3.5 py-1 text-xs font-semibold tracking-wider uppercase backdrop-blur-sm">
              <span className="size-1.5 rounded-full bg-primary" />
              <AnimatedShinyText className="text-primary dark:text-blue-300">
                {tHero("eyebrow")}
              </AnimatedShinyText>
            </div>

            <h1 className="font-heading text-[34px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
              {tHero("heading")}
            </h1>

            <p className="max-w-xl text-[15px] leading-relaxed text-muted-foreground">
              {tHero("body")}
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <a href={`${appUrl}/signup`} className="inline-flex">
                <ShimmerButton
                  type="button"
                  background="#3B82F6"
                  shimmerColor="#dbeafe"
                  borderRadius="9999px"
                  shimmerDuration="2.6s"
                  className="h-11 px-7 text-sm font-semibold shadow-[0_10px_28px_-8px_rgba(59,130,246,0.65)]"
                >
                  <span>{tHero("primaryAction")}</span>
                </ShimmerButton>
              </a>

              <Link
                href="/tools"
                className={cn(
                  buttonVariants({ variant: "outline", size: "lg" }),
                  "h-11 rounded-full border-border/80 bg-card/70 px-6 font-medium hover:border-primary/40"
                )}
              >
                {tHero("secondaryAction")}
              </Link>
            </div>

            <div className="flex items-center gap-3 pt-1 text-muted-foreground/75">
              <SiYoutube className="size-4" />
              <SiTiktok className="size-3.5" />
              <SiInstagram className="size-3.5" />
            </div>
          </motion.div>

          {/* Standalone Dark 9:16 Stage with MagicUI BorderBeam + Live Motion Primitives TextLoop */}
          <motion.div
            initial={{ opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.48, delay: 0.1, ease }}
            className="flex justify-center lg:col-span-5 lg:justify-end"
          >
            <div className="studio-stage relative flex aspect-[9/16] w-full max-w-[290px] flex-col justify-between overflow-hidden bg-slate-950 p-5 text-white hover:-translate-y-1">
              <BorderBeam
                size={160}
                duration={7}
                borderWidth={2}
                colorFrom="#3B82F6"
                colorTo="#93C5FD"
              />
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_24%,rgba(59,130,246,0.34),transparent_62%)]"
              />

              <div className="relative flex items-center justify-between text-xs">
                <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
                  <Scissors className="size-3.5 text-primary" />
                  {tHero("stageClipLabel")}
                </span>
                <span className="font-tabular text-slate-400">
                  {tHero("stageDuration")}
                </span>
              </div>

              <div className="relative flex flex-1 flex-col items-center justify-center gap-5">
                <motion.div
                  animate={{ scale: [1, 1.08, 1] }}
                  transition={{
                    duration: 3.2,
                    repeat: Infinity,
                    ease: "easeInOut",
                  }}
                  className="cta-pill flex size-13 items-center justify-center bg-primary/95 text-white"
                >
                  <Play className="ml-0.5 size-5 fill-white text-white" />
                </motion.div>

                <div className="flex items-end gap-1.5">
                  {[0.5, 1, 0.7, 0.95, 0.45, 0.85, 0.6].map((h, i) => (
                    <motion.span
                      key={i}
                      animate={{ scaleY: [0.35, h, 0.3] }}
                      transition={{
                        duration: 1.05 + i * 0.12,
                        repeat: Infinity,
                        ease: "easeInOut",
                      }}
                      className="h-6 w-1 origin-bottom rounded-full bg-primary/85"
                    />
                  ))}
                </div>
              </div>

              <div className="relative space-y-2.5 text-center">
                <div className="overflow-hidden rounded-full bg-primary px-3.5 py-1.5 text-xs font-semibold text-white">
                  <TextLoop interval={2.4}>
                    <span>{tHero("stageCaption")}</span>
                    <span>{tHero("stageCaption2")}</span>
                    <span>{tHero("stageCaption3")}</span>
                  </TextLoop>
                </div>
                <div className="flex items-center justify-center gap-1 opacity-75">
                  <span className="h-1 w-8 rounded-full bg-primary" />
                  <span className="h-1 w-3 rounded-full bg-white/30" />
                  <span className="h-1 w-3 rounded-full bg-white/30" />
                </div>
              </div>
            </div>
          </motion.div>
        </div>
      </section>

      <div className="mx-auto max-w-6xl px-4 sm:px-6">
        <div className="luminous-divider" />
      </div>

      {/* Alternating Editorial Showcase with MagicUI BorderBeam + ShimmerButton */}
      <section className="mx-auto max-w-6xl px-4 py-12 sm:px-6 md:py-16">
        <div className="mb-12 max-w-xl space-y-2">
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground sm:text-3xl">
            {tShowcase("sectionTitle")}
          </h2>
          <p className="text-[15px] leading-relaxed text-muted-foreground">
            {tShowcase("sectionSubtitle")}
          </p>
        </div>

        <div className="space-y-14">
          {/* Row 01: Video Clipper */}
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.42, delay: 0.14, ease }}
            className="grid items-center gap-10 md:grid-cols-12"
          >
            <div className="space-y-4 md:col-span-6">
              <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
                {tShowcase("video.index")}
              </p>
              <h3 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
                {tShowcase("video.title")}
              </h3>
              <p className="text-[15px] leading-relaxed text-muted-foreground">
                {tShowcase("video.body")}
              </p>
              <div className="pt-1">
                <ShimmerButton
                  type="button"
                  onClick={() => router.push("/tools/video-clipper")}
                  background="#3B82F6"
                  shimmerColor="#dbeafe"
                  borderRadius="9999px"
                  shimmerDuration="2.8s"
                  className="h-10 px-6 text-sm font-semibold shadow-[0_8px_24px_-8px_rgba(59,130,246,0.65)]"
                >
                  <span>{tShowcase("video.cta")}</span>
                </ShimmerButton>
              </div>
            </div>

            <div className="md:col-span-6">
              <div className="studio-stage relative flex aspect-[16/10] w-full flex-col justify-between overflow-hidden bg-slate-950 p-6 text-white hover:-translate-y-1">
                <BorderBeam
                  size={160}
                  duration={8}
                  borderWidth={1.5}
                  colorFrom="#3B82F6"
                  colorTo="#93C5FD"
                />
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_80%_20%,rgba(59,130,246,0.28),transparent_58%)]"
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

                <div className="relative mx-auto flex h-32 w-32 flex-col items-center justify-between rounded-xl border border-primary/70 bg-white/5 p-2.5 shadow-[0_0_24px_-4px_rgba(59,130,246,0.5)]">
                  <div className="flex items-end gap-1 pt-2">
                    {[0.6, 1, 0.55, 0.9, 0.5].map((h, i) => (
                      <motion.span
                        key={i}
                        animate={{ scaleY: [0.35, h, 0.35] }}
                        transition={{
                          duration: 1.1 + i * 0.14,
                          repeat: Infinity,
                          ease: "easeInOut",
                        }}
                        className="h-5 w-1 origin-bottom rounded-full bg-primary"
                      />
                    ))}
                  </div>
                  <span className="rounded-full bg-primary px-2.5 py-0.5 text-center text-[10px] font-semibold text-white">
                    {tShowcase("video.previewSubtitle")}
                  </span>
                </div>

                <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-white/10">
                  <motion.div
                    animate={{ x: ["-40%", "140%"] }}
                    transition={{
                      duration: 3.4,
                      repeat: Infinity,
                      ease: "linear",
                    }}
                    className="h-full w-1/2 rounded-full bg-gradient-to-r from-transparent via-primary to-sky-300"
                  />
                </div>
              </div>
            </div>
          </motion.div>

          <div className="luminous-divider" />

          {/* Row 02: Image Upscaler */}
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.42, delay: 0.22, ease }}
            className="grid items-center gap-10 md:grid-cols-12"
          >
            <div className="order-2 md:order-1 md:col-span-6">
              <div className="studio-stage relative grid aspect-[16/10] w-full grid-cols-2 overflow-hidden bg-slate-950 text-white hover:-translate-y-1">
                <BorderBeam
                  size={160}
                  duration={8}
                  delay={4}
                  borderWidth={1.5}
                  colorFrom="#3B82F6"
                  colorTo="#93C5FD"
                />
                {/* Animated 4x Scan Beam */}
                <motion.div
                  aria-hidden="true"
                  animate={{ left: ["16%", "84%", "16%"] }}
                  transition={{
                    duration: 4.4,
                    repeat: Infinity,
                    ease: "easeInOut",
                  }}
                  className="pointer-events-none absolute inset-y-0 z-10 w-px bg-primary shadow-[0_0_18px_2px_rgba(59,130,246,0.9)]"
                />

                <div className="flex flex-col justify-between bg-slate-900/80 p-5">
                  <span className="font-tabular text-[11px] font-medium text-slate-400 uppercase">
                    {tShowcase("image.beforeLabel")}
                  </span>
                  <div className="mx-auto size-14 rounded-full bg-white/10 blur-[2px]" />
                  <span className="font-tabular text-xs text-slate-500">
                    480 × 600
                  </span>
                </div>

                <div className="relative flex flex-col justify-between bg-slate-950 p-5">
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_50%_50%,rgba(59,130,246,0.3),transparent_65%)]"
                  />
                  <span className="relative inline-flex items-center gap-1 font-tabular text-[11px] font-semibold text-primary uppercase">
                    <Sparkles className="size-3" />
                    {tShowcase("image.afterLabel")}
                  </span>
                  <div className="relative mx-auto size-14 rounded-full bg-white/25 ring-2 ring-primary/80" />
                  <span className="relative font-tabular text-xs text-slate-200">
                    1920 × 2400
                  </span>
                </div>
              </div>
            </div>

            <div className="order-1 space-y-4 md:order-2 md:col-span-6">
              <p className="font-tabular text-xs font-semibold tracking-wider text-primary uppercase">
                {tShowcase("image.index")}
              </p>
              <h3 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
                {tShowcase("image.title")}
              </h3>
              <p className="text-[15px] leading-relaxed text-muted-foreground">
                {tShowcase("image.body")}
              </p>
              <div className="pt-1">
                <ShimmerButton
                  type="button"
                  onClick={() => router.push("/tools/image-upscaler")}
                  background="#3B82F6"
                  shimmerColor="#dbeafe"
                  borderRadius="9999px"
                  shimmerDuration="2.8s"
                  className="h-10 px-6 text-sm font-semibold shadow-[0_8px_24px_-8px_rgba(59,130,246,0.65)]"
                >
                  <span>{tShowcase("image.cta")}</span>
                </ShimmerButton>
              </div>
            </div>
          </motion.div>
        </div>
      </section>
    </div>
  );
}
