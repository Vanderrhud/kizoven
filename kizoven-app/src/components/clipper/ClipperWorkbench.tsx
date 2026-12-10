"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  SiInstagram,
  SiTiktok,
  SiYoutube,
} from "@icons-pack/react-simple-icons";
import {
  AlertCircle,
  ChevronDown,
  ChevronUp,
  Clock,
  Film,
  Link2,
  Loader2,
  Scissors,
  Sparkles,
  Upload,
} from "lucide-react";
import { motion } from "motion/react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { BorderBeam } from "@/components/ui/border-beam";
import { Button } from "@/components/ui/button";
import { DotPattern } from "@/components/ui/dot-pattern";
import { Input } from "@/components/ui/input";
import { ShimmerButton } from "@/components/ui/shimmer-button";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { TextShimmer } from "@/components/ui/text-shimmer";
import { InsufficientCreditsError } from "@/lib/billing-api";
import { ClipperApiError, clipperApi } from "@/lib/clipper-api";
import { isDeduplicatedOrExistingJob } from "@/components/clipper/clipper-helpers";
import { cn } from "@/lib/utils";
import type {
  AnglePreset,
  FramingMode,
  JobConfig,
  JobSnapshot,
  OutputResolution,
  ProbeResponse,
  SubtitlePreset,
} from "@/types/clipper";

/**
 * Only genuinely enqueued or running jobs count as active.
 * Unstarted `"created"` drafts are never running and must not trigger the active banner.
 */
const ACTIVE_JOB_STATUSES = new Set([
  "queued",
  "running",
  "in_progress",
  "awaiting_selection",
]);

const ease = [0.22, 1, 0.36, 1] as const;

function isHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw.trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function isYoutubeUrl(raw: string): boolean {
  try {
    const host = new URL(raw.trim()).hostname.toLowerCase();
    return host.includes("youtube.com") || host.includes("youtu.be");
  } catch {
    return false;
  }
}

function formatDuration(sec: number): string {
  const rounded = Math.max(0, Math.round(sec));
  const hrs = Math.floor(rounded / 3600);
  const mins = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ClipperWorkbench() {
  const t = useTranslations("clipper");
  const tCredits = useTranslations("credits");
  const { refreshBilling } = useAuthSession();
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialUrlParam = searchParams.get("url")?.trim() ?? "";

  const [inputMode, setInputMode] = React.useState<"link" | "upload">("link");
  const [videoUrl, setVideoUrl] = React.useState(initialUrlParam);
  const [selectedFile, setSelectedFile] = React.useState<File | null>(null);

  const [probing, setProbing] = React.useState(false);
  const [probeData, setProbeData] = React.useState<ProbeResponse | null>(null);
  const [probeError, setProbeError] = React.useState<string | null>(null);

  const [minClips, setMinClips] = React.useState(1);
  const [maxClips, setMaxClips] = React.useState(5);
  const [framingMode, setFramingMode] =
    React.useState<FramingMode>("single_smart");
  const [subtitlePreset, setSubtitlePreset] =
    React.useState<SubtitlePreset>("viral_pop");
  const [anglePreset, setAnglePreset] =
    React.useState<AnglePreset>("auto_viral");
  const [durationBucket, setDurationBucket] = React.useState<
    "short" | "balanced" | "deep"
  >("balanced");
  const [resolution, setResolution] = React.useState<OutputResolution>("720p");
  const [customBrief, setCustomBrief] = React.useState("");
  const [keytermsRaw, setKeytermsRaw] = React.useState("");
  const [reviewMode, setReviewMode] = React.useState(false);
  const [showMoreOptions, setShowMoreOptions] = React.useState(false);

  const [submitting, setSubmitting] = React.useState(false);
  const [submitStatusText, setSubmitStatusText] = React.useState<string | null>(
    null
  );
  const [formError, setFormError] = React.useState<string | null>(null);

  const [recentJobs, setRecentJobs] = React.useState<JobSnapshot[]>([]);
  const [activeJob, setActiveJob] = React.useState<JobSnapshot | null>(null);

  const probeSourceUrl = React.useCallback(
    async (rawUrl: string) => {
      if (!isHttpUrl(rawUrl)) return;
      setProbing(true);
      setProbeError(null);
      try {
        const res = await clipperApi.probeSource({
          source_url: rawUrl.trim(),
          min_clip_sec: 30,
          max_clip_sec: 75,
        });
        setProbeData(res);
        const rec =
          res.clip_range_options.find((opt) => opt.recommended) ??
          res.clip_range_options[0];
        if (rec) {
          setMinClips(rec.min_clips);
          setMaxClips(rec.max_clips);
        }
      } catch {
        setProbeError(t("probeError"));
      } finally {
        setProbing(false);
      }
    },
    [t]
  );

  React.useEffect(() => {
    let cancelled = false;
    clipperApi
      .listJobs()
      .then((res) => {
        if (cancelled) return;
        const jobs = (res.jobs ?? []).filter((j) => j.status !== "created");
        setRecentJobs(jobs.slice(0, 6));
        const active =
          jobs.find((j) => ACTIVE_JOB_STATUSES.has(j.status)) ?? null;
        setActiveJob(active);
      })
      .catch(() => {
        // Silent if API temporarily unreachable
      });

    return () => {
      cancelled = true;
    };
  }, []);

  React.useEffect(() => {
    if (!initialUrlParam || !isHttpUrl(initialUrlParam)) return;
    const timer = window.setTimeout(() => {
      void probeSourceUrl(initialUrlParam);
    }, 60);
    return () => window.clearTimeout(timer);
  }, [initialUrlParam, probeSourceUrl]);

  async function handleFileSelect(ev: React.ChangeEvent<HTMLInputElement>) {
    const file = ev.target.files?.[0] ?? null;
    setSelectedFile(file);
    setFormError(null);
    if (!file) return;

    try {
      const objectUrl = URL.createObjectURL(file);
      const probeEl = document.createElement("video");
      probeEl.preload = "metadata";
      probeEl.src = objectUrl;
      probeEl.onloadedmetadata = () => {
        const dur = Number(probeEl.duration || 0);
        URL.revokeObjectURL(objectUrl);
        if (dur >= 10 && dur <= 10800) {
          clipperApi
            .probeSource({ duration_sec: dur, title: file.name })
            .then((res) => {
              setProbeData(res);
              const rec =
                res.clip_range_options.find((opt) => opt.recommended) ??
                res.clip_range_options[0];
              if (rec) {
                setMinClips(rec.min_clips);
                setMaxClips(rec.max_clips);
              }
            })
            .catch(() => {
              // ignore local probe fallback error
            });
        }
      };
    } catch {
      // ignore metadata read error
    }
  }

  async function handleGenerate(ev: React.FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    setFormError(null);

    if (inputMode === "link" && !isHttpUrl(videoUrl)) {
      setFormError(t("invalidUrlError"));
      return;
    }
    if (inputMode === "upload" && !selectedFile) {
      setFormError(t("missingFileError"));
      return;
    }

    const durationBounds =
      durationBucket === "short"
        ? { min: 15, max: 35 }
        : durationBucket === "deep"
          ? { min: 45, max: 120 }
          : { min: 30, max: 75 };

    const keyterms = keytermsRaw
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);

    const jobConfig: JobConfig = {
      process_mode: reviewMode ? "review" : "auto",
      min_clips: minClips,
      max_clips: Math.max(minClips, maxClips),
      min_clip_sec: durationBounds.min,
      max_clip_sec: durationBounds.max,
      angle_preset: anglePreset,
      custom_brief: customBrief.trim(),
      keyterms,
      framing_mode: framingMode,
      subtitle_preset: subtitlePreset,
      output_resolution: resolution,
    };

    setSubmitting(true);
    setSubmitStatusText(t("creatingAction"));
    let ownedCreatedJobId: string | null = null;

    try {
      const sourceType =
        inputMode === "upload"
          ? "uploaded_media"
          : isYoutubeUrl(videoUrl)
            ? "youtube_url"
            : "external_url";

      const job = await clipperApi.createJob({
        source_type: sourceType,
        source_uri:
          inputMode === "upload" && selectedFile
            ? selectedFile.name
            : videoUrl.trim(),
        title:
          probeData?.title ||
          (inputMode === "upload" && selectedFile ? selectedFile.name : null),
        min_clip_sec: durationBounds.min,
        max_clip_sec: durationBounds.max,
        job_config: jobConfig,
      });

      if (isDeduplicatedOrExistingJob(job)) {
        toast.info(t("existingProjectToast"));
        router.push(`/clipper/${job.job_id}`);
        return;
      }

      ownedCreatedJobId = job.job_id;

      if (inputMode === "upload" && selectedFile) {
        try {
          const uploadSpec = await clipperApi.getUploadUrl(
            job.job_id,
            selectedFile.name
          );
          await clipperApi.uploadFileWithProgress(
            uploadSpec.upload_url,
            selectedFile,
            uploadSpec.content_type || selectedFile.type || "video/mp4",
            (pct) => {
              setSubmitStatusText(t("uploadingAction", { pct }));
            }
          );
        } catch {
          await clipperApi.uploadLocalFallback(job.job_id, selectedFile);
        }
      }

      setSubmitStatusText(t("creatingAction"));
      await clipperApi.enqueueJob(job.job_id, "run_all");
      ownedCreatedJobId = null;
      router.push(`/clipper/${job.job_id}`);
    } catch (err) {
      if (ownedCreatedJobId) {
        void clipperApi.deleteJob(ownedCreatedJobId).catch(() => {});
      }
      const msg =
        err instanceof InsufficientCreditsError
          ? tCredits("insufficient")
          : err instanceof ClipperApiError
            ? err.detail
            : t("probeError");
      setFormError(msg);
      toast.error(msg);
      setSubmitting(false);
      setSubmitStatusText(null);
    } finally {
      refreshBilling();
    }
  }

  return (
    <div className="relative mx-auto max-w-4xl space-y-12 overflow-x-clip px-4 py-10 sm:px-8 sm:py-12">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-8 right-0 left-0 h-56 overflow-hidden [mask-image:radial-gradient(ellipse_at_top,black_30%,transparent_75%)]"
      >
        <DotPattern
          width={22}
          height={22}
          cr={1}
          className="text-primary/25 dark:text-primary/30"
        />
      </div>

      {/* Open Header */}
      <motion.header
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.36, ease }}
        className="relative space-y-3"
      >
        <div className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider uppercase">
          <Scissors className="size-3.5 text-primary" />
          <TextShimmer
            as="span"
            duration={2.4}
            className="font-semibold [--base-color:#3b82f6] [--base-gradient-color:#93c5fd] dark:[--base-color:#60a5fa] dark:[--base-gradient-color:#ffffff]"
          >
            {t("eyebrow")}
          </TextShimmer>
        </div>
        <h1 className="font-heading text-[32px] leading-[1.12] font-bold tracking-[-0.02em] text-foreground sm:text-[40px]">
          {t("heading")}
        </h1>
        <p className="max-w-xl text-[15px] leading-relaxed text-muted-foreground">
          {t("body")}
        </p>
      </motion.header>

      {/* Active-Job Notice (strictly queued/running/in_progress/awaiting_selection) */}
      {activeJob && (
        <Link
          href={`/clipper/${activeJob.job_id}`}
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-primary/30 bg-accent/60 px-5 py-3.5 text-sm transition-colors hover:border-primary/60"
        >
          <span className="flex items-center gap-2.5 font-medium text-foreground">
            <Loader2 className="size-4 animate-spin text-primary" />
            <span>
              {t("activeBannerTitle")}
              {activeJob.title ? ` — ${activeJob.title}` : ""}
            </span>
          </span>
          <span className="cta-pill inline-flex items-center bg-primary px-4 py-1.5 text-xs font-semibold text-primary-foreground">
            {t("activeBannerCta")}
          </span>
        </Link>
      )}

      {/* Single Focal Creation Workbench Surface with MagicUI BorderBeam */}
      <motion.form
        initial={{ opacity: 0, y: 14 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, delay: 0.06, ease }}
        onSubmit={handleGenerate}
        className="studio-surface relative space-y-8 overflow-hidden p-6 sm:p-8"
      >
        <BorderBeam
          size={180}
          duration={9}
          borderWidth={1.5}
          colorFrom="#3B82F6"
          colorTo="#93C5FD"
        />
        <Tabs
          value={inputMode}
          onValueChange={(val) => {
            setInputMode(val as "link" | "upload");
            setFormError(null);
          }}
          className="space-y-5"
        >
          <TabsList className="h-10 rounded-full bg-muted p-1">
            <TabsTrigger
              value="link"
              className="gap-1.5 rounded-full px-4 text-xs font-semibold"
            >
              <Link2 className="size-3.5" />
              <span>{t("tabLink")}</span>
            </TabsTrigger>
            <TabsTrigger
              value="upload"
              className="gap-1.5 rounded-full px-4 text-xs font-semibold"
            >
              <Upload className="size-3.5" />
              <span>{t("tabUpload")}</span>
            </TabsTrigger>
          </TabsList>

          <TabsContent value="link" className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="clipper-url-input"
                className="block text-xs font-semibold tracking-wider text-muted-foreground uppercase"
              >
                {t("urlLabel")}
              </label>
              <span className="inline-flex items-center gap-2.5 text-muted-foreground/70">
                <SiYoutube className="size-3.5" />
                <SiTiktok className="size-3" />
                <SiInstagram className="size-3" />
              </span>
            </div>
            <div className="flex flex-col gap-2.5 sm:flex-row">
              <Input
                id="clipper-url-input"
                type="url"
                value={videoUrl}
                onChange={(ev) => {
                  setVideoUrl(ev.target.value);
                  if (formError) setFormError(null);
                }}
                placeholder={t("urlPlaceholder")}
                className="h-11 flex-1 rounded-full border-border/80 bg-background/80 px-4 text-sm shadow-none focus-visible:border-primary"
              />
              <Button
                type="button"
                variant="outline"
                disabled={probing || !isHttpUrl(videoUrl)}
                onClick={() => void probeSourceUrl(videoUrl)}
                className="h-11 shrink-0 rounded-full border-border/80 px-5 font-semibold hover:border-primary/40"
              >
                {probing ? (
                  <>
                    <Loader2 className="size-4 animate-spin" />
                    <span>{t("analyzingLabel")}</span>
                  </>
                ) : (
                  <span>{t("analyzeAction")}</span>
                )}
              </Button>
            </div>
            {probeError && (
              <p className="text-xs text-muted-foreground">{probeError}</p>
            )}
          </TabsContent>

          <TabsContent value="upload" className="space-y-3">
            <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-border bg-muted/40 px-6 py-8 text-center transition-colors hover:border-primary/50">
              <Upload className="size-6 text-primary" />
              <span className="text-sm font-medium text-foreground">
                {selectedFile
                  ? t("uploadSelected", {
                      name: selectedFile.name,
                      size: formatFileSize(selectedFile.size),
                    })
                  : t("uploadPrompt")}
              </span>
              <input
                type="file"
                accept="video/mp4,video/webm,video/quicktime,video/x-matroska,.mp4,.webm,.mov,.mkv"
                onChange={(ev) => void handleFileSelect(ev)}
                className="sr-only"
              />
            </label>
          </TabsContent>
        </Tabs>

        {/* Inline Probe Summary (hairline seam, NOT a nested box) */}
        {probeData && (
          <div className="space-y-4 border-y border-border/70 py-5">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-0.5">
                <p className="text-sm font-semibold text-foreground">
                  {probeData.title || t("probeChannelFallback")}
                </p>
                {probeData.channel && (
                  <p className="text-xs text-muted-foreground">
                    {probeData.channel}
                  </p>
                )}
              </div>
              <span className="font-tabular inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
                <Clock className="size-3.5 text-primary" />
                {formatDuration(probeData.duration_sec)}
              </span>
            </div>

            {probeData.clip_range_options.length > 0 && (
              <div className="space-y-2">
                <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                  {t("clipRangeTitle")}
                </p>
                <div className="flex flex-wrap gap-2">
                  {probeData.clip_range_options.map((opt) => {
                    const selected =
                      minClips === opt.min_clips && maxClips === opt.max_clips;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          setMinClips(opt.min_clips);
                          setMaxClips(opt.max_clips);
                        }}
                        className={cn(
                          "rounded-full border px-4 py-1.5 text-xs font-medium transition-colors",
                          selected
                            ? "border-primary bg-accent text-primary"
                            : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Primary Creative Controls */}
        <div className="grid gap-6 border-t border-border/70 pt-6 md:grid-cols-2">
          <div className="space-y-2.5">
            <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
              {t("framingTitle")}
            </p>
            <div className="grid grid-cols-2 gap-2">
              {(
                [
                  { id: "single_smart", label: t("framingSpeaker") },
                  { id: "fit_blur", label: t("framingFull") },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setFramingMode(opt.id)}
                  className={cn(
                    "rounded-full border px-3.5 py-2 text-sm font-medium transition-colors",
                    framingMode === opt.id
                      ? "border-primary bg-accent text-primary"
                      : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-2.5">
            <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
              {t("captionTitle")}
            </p>
            <div className="grid grid-cols-2 gap-2">
              {(
                [
                  { id: "viral_pop", label: t("captionViral") },
                  { id: "clean_karaoke", label: t("captionKaraoke") },
                  { id: "boxed_highlight", label: t("captionBoxed") },
                  { id: "none", label: t("captionNone") },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setSubtitlePreset(opt.id)}
                  className={cn(
                    "rounded-full border px-3 py-2 text-xs font-medium transition-colors",
                    subtitlePreset === opt.id
                      ? "border-primary bg-accent text-primary"
                      : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Collapsible More Options */}
        <div className="space-y-5 border-t border-border/70 pt-5">
          <button
            type="button"
            onClick={() => setShowMoreOptions((prev) => !prev)}
            className="inline-flex items-center gap-2 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            {showMoreOptions ? (
              <ChevronUp className="size-4 text-primary" />
            ) : (
              <ChevronDown className="size-4 text-primary" />
            )}
            <span>{t("moreOptions")}</span>
          </button>

          {showMoreOptions && (
            <div className="space-y-6 pt-2">
              <div className="grid gap-6 md:grid-cols-3">
                <div className="space-y-2">
                  <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                    {t("angleTitle")}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {(
                      [
                        { id: "auto_viral", label: t("angleAuto") },
                        { id: "education", label: t("angleEducation") },
                        { id: "controversy", label: t("angleControversy") },
                        { id: "comedy", label: t("angleComedy") },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setAnglePreset(opt.id)}
                        className={cn(
                          "rounded-full border px-3 py-1.5 text-xs font-medium transition-colors",
                          anglePreset === opt.id
                            ? "border-primary bg-accent text-primary"
                            : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2">
                  <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                    {t("durationTitle")}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {(
                      [
                        { id: "short", label: t("durationShort") },
                        { id: "balanced", label: t("durationBalanced") },
                        { id: "deep", label: t("durationDeep") },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setDurationBucket(opt.id)}
                        className={cn(
                          "rounded-full border px-3 py-1.5 text-xs font-medium transition-colors",
                          durationBucket === opt.id
                            ? "border-primary bg-accent text-primary"
                            : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2">
                  <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                    {t("resolutionTitle")}
                  </p>
                  <div className="flex gap-2">
                    {(["720p", "1080p"] as const).map((resOpt) => (
                      <button
                        key={resOpt}
                        type="button"
                        onClick={() => setResolution(resOpt)}
                        className={cn(
                          "font-tabular rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors",
                          resolution === resOpt
                            ? "border-primary bg-accent text-primary"
                            : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {resOpt}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid gap-5 md:grid-cols-2">
                <div className="space-y-1.5">
                  <label
                    htmlFor="clipper-brief"
                    className="block text-xs font-semibold tracking-wider text-muted-foreground uppercase"
                  >
                    {t("briefLabel")}
                  </label>
                  <Input
                    id="clipper-brief"
                    value={customBrief}
                    onChange={(ev) => setCustomBrief(ev.target.value)}
                    placeholder={t("briefPlaceholder")}
                    className="h-10 rounded-full border-border/80 bg-background/80 px-4 shadow-none"
                  />
                </div>
                <div className="space-y-1.5">
                  <label
                    htmlFor="clipper-keyterms"
                    className="block text-xs font-semibold tracking-wider text-muted-foreground uppercase"
                  >
                    {t("keytermsLabel")}
                  </label>
                  <Input
                    id="clipper-keyterms"
                    value={keytermsRaw}
                    onChange={(ev) => setKeytermsRaw(ev.target.value)}
                    placeholder={t("keytermsPlaceholder")}
                    className="h-10 rounded-full border-border/80 bg-background/80 px-4 shadow-none"
                  />
                </div>
              </div>

              <label className="flex cursor-pointer items-center gap-3 text-sm text-foreground">
                <Switch
                  checked={reviewMode}
                  onCheckedChange={(checked) => setReviewMode(Boolean(checked))}
                />
                <span>{t("reviewToggleLabel")}</span>
              </label>
            </div>
          )}
        </div>

        {formError && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-xl border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive"
          >
            <AlertCircle className="size-4 shrink-0" />
            <span>{formError}</span>
          </div>
        )}

        <div>
          <ShimmerButton
            type="submit"
            disabled={submitting}
            background="#3B82F6"
            shimmerColor="#dbeafe"
            borderRadius="9999px"
            shimmerDuration="2.6s"
            className="h-11 gap-2 px-7 text-sm font-semibold shadow-[0_10px_28px_-8px_rgba(59,130,246,0.65)] disabled:opacity-60"
          >
            {submitting ? (
              <>
                <Loader2 className="size-4 animate-spin" />
                <span>{submitStatusText || t("creatingAction")}</span>
              </>
            ) : (
              <>
                <Sparkles className="size-4" />
                <span>{t("generateAction")}</span>
              </>
            )}
          </ShimmerButton>
        </div>
      </motion.form>

      <div className="luminous-divider" />

      {/* Open Editorial Recent Projects List (no redundant second card box) */}
      <section className="space-y-4">
        <h2 className="font-heading text-lg font-bold tracking-[-0.02em] text-foreground">
          {t("recentHeading")}
        </h2>

        {recentJobs.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("recentEmpty")}</p>
        ) : (
          <div className="divide-y divide-border/70">
            {recentJobs.map((job) => (
              <Link
                key={job.job_id}
                href={`/clipper/${job.job_id}`}
                className="flex flex-wrap items-center justify-between gap-3 py-3.5 text-sm transition-colors hover:text-primary"
              >
                <span className="flex min-w-0 items-center gap-2.5">
                  <Film className="size-4 shrink-0 text-primary" />
                  <span className="truncate font-medium text-foreground">
                    {job.title || job.source_uri}
                  </span>
                </span>
                <span className="font-tabular rounded-full border border-border/80 bg-card px-3 py-0.5 text-xs font-medium text-muted-foreground">
                  {job.status}
                </span>
              </Link>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
