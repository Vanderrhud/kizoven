"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  Clock,
  Copy,
  Download,
  Loader2,
  Play,
  RefreshCw,
  Scissors,
  SlidersHorizontal,
  Sparkles,
  Trash2,
} from "lucide-react";
import { motion } from "motion/react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { ClipQuickEditDrawer } from "@/components/clipper/ClipQuickEditDrawer";
import { ProjectProcessingStage } from "@/components/clipper/ProjectProcessingStage";
import {
  startJobLiveSync,
  type JobLiveSyncHandle,
} from "@/components/clipper/clipper-helpers";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  INSUFFICIENT_CREDITS_CODE,
  InsufficientCreditsError,
} from "@/lib/billing-api";
import {
  ClipperApiError,
  clipperApi,
  resolveArtifactUrl,
} from "@/lib/clipper-api";
import { cn } from "@/lib/utils";
import type { ClipSummary, JobSnapshot } from "@/types/clipper";

interface ProjectWorkspaceProps {
  projectId: string;
}

const PROCESSING_STATUSES = new Set([
  "queued",
  "running",
  "in_progress",
  "awaiting_selection",
]);

const ease = [0.22, 1, 0.36, 1] as const;

function formatClipDuration(sec: number): string {
  const rounded = Math.max(0, Math.round(sec));
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function ProjectWorkspace({ projectId }: ProjectWorkspaceProps) {
  const t = useTranslations("project");
  const tCredits = useTranslations("credits");
  const { refreshBilling } = useAuthSession();
  const router = useRouter();

  const [job, setJob] = React.useState<JobSnapshot | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [notFound, setNotFound] = React.useState(false);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [reloadTick, setReloadTick] = React.useState(0);
  const [startingDraft, setStartingDraft] = React.useState(false);
  const [playingClipIds, setPlayingClipIds] = React.useState<
    Record<string, boolean>
  >({});
  const [editingClipId, setEditingClipId] = React.useState<string | null>(null);
  const [deleting, setDeleting] = React.useState(false);

  const tRef = React.useRef(t);
  React.useEffect(() => {
    tRef.current = t;
  }, [t]);

  const liveSyncRef = React.useRef<JobLiveSyncHandle | null>(null);

  const handleCloseQuickEdit = React.useCallback(() => {
    setEditingClipId(null);
  }, []);

  const handleJobUpdated = React.useCallback((snap: JobSnapshot) => {
    liveSyncRef.current?.invalidateInFlight();
    setJob(snap);
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();

    clipperApi
      .getJob(projectId, { signal: controller.signal })
      .then((snap) => {
        if (cancelled) return;
        setJob(snap);
        setNotFound(false);
        setLoadError(null);
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return;
        if (err instanceof ClipperApiError && err.status === 404) {
          setNotFound(true);
          setLoadError(null);
        } else {
          setNotFound(false);
          setLoadError(
            err instanceof ClipperApiError
              ? err.detail
              : tRef.current("loadErrorTitle")
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [projectId, reloadTick]);

  const hasUpdatingClip = React.useMemo(
    () =>
      job?.clips.some((clip) => clip.render_status === "rendering") ?? false,
    [job]
  );

  const shouldListen =
    job !== null && (PROCESSING_STATUSES.has(job.status) || hasUpdatingClip);

  React.useEffect(() => {
    if (!shouldListen) return;
    let previousState: string | undefined;
    const sync = startJobLiveSync({
      jobId: projectId,
      subscribeJobEvents: clipperApi.subscribeJobEvents,
      getJob: clipperApi.getJob,
      onSnapshot: (snap) => {
        setJob(snap);
        // Charges and refunds can land after the job action returns.
        const state = [
          snap.status,
          snap.blocks.find((block) => block.block_name === "transcriber")
            ?.status,
          snap.blocks.find((block) => block.block_name === "clip_fetcher")
            ?.status,
          snap.clips.filter((clip) => clip.render_status === "rendering")
            .length,
        ].join(":");
        if (state !== previousState) {
          previousState = state;
          refreshBilling();
        }
      },
      pollIntervalMs: 5000,
    });
    liveSyncRef.current = sync;

    return () => {
      sync.dispose();
      if (liveSyncRef.current === sync) {
        liveSyncRef.current = null;
      }
    };
  }, [projectId, refreshBilling, shouldListen]);

  async function handleStartDraft() {
    setStartingDraft(true);
    try {
      const updated = await clipperApi.enqueueJob(projectId, "run_all");
      handleJobUpdated(updated);
    } catch (err) {
      toast.error(
        err instanceof InsufficientCreditsError
          ? tCredits("insufficient")
          : err instanceof ClipperApiError
            ? err.detail
            : t("failedTitle")
      );
    } finally {
      refreshBilling();
      setStartingDraft(false);
    }
  }

  async function handleDeleteProject() {
    setDeleting(true);
    try {
      await clipperApi.deleteJob(projectId);
      toast.success(t("deletedToast"));
      router.push("/clipper");
    } catch (err) {
      toast.error(
        err instanceof ClipperApiError ? err.detail : t("failedTitle")
      );
      setDeleting(false);
    }
  }

  function handleCopyCaption(clip: ClipSummary) {
    const tags = clip.hashtags.length ? `\n\n${clip.hashtags.join(" ")}` : "";
    const text = `${clip.social_caption || clip.hook || clip.title}${tags}`;
    navigator.clipboard
      .writeText(text)
      .then(() => toast.success(t("captionCopiedToast")))
      .catch(() => {});
  }

  if (loading) {
    return (
      <div className="mx-auto flex max-w-5xl items-center justify-center px-4 py-24 sm:px-8">
        <Loader2 className="size-6 animate-spin text-primary" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-16 sm:px-8">
        <div className="studio-surface space-y-6 p-6 sm:p-8">
          <div className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider text-destructive uppercase">
            <AlertCircle className="size-4" />
            <span>{t("loadErrorTitle")}</span>
          </div>
          <p className="text-[15px] leading-relaxed text-muted-foreground">
            {loadError}
          </p>
          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              size="lg"
              onClick={() => {
                setLoading(true);
                setReloadTick((n) => n + 1);
              }}
              className="cta-pill h-11 px-6 font-semibold hover:bg-[var(--primary-hover)]"
            >
              <RefreshCw className="size-4" />
              <span>{t("retryLoad")}</span>
            </Button>
            <Link
              href="/clipper"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 px-5 font-medium"
              )}
            >
              {t("backToClipper")}
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (notFound || !job) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-16 sm:px-8">
        <div className="studio-surface space-y-6 p-6 sm:p-8">
          <h1 className="font-heading text-3xl font-bold tracking-[-0.02em] text-foreground">
            {t("notFoundTitle")}
          </h1>
          <p className="text-[15px] leading-relaxed text-muted-foreground">
            {t("notFoundBody")}
          </p>
          <div className="flex flex-wrap gap-3">
            <Link
              href="/clipper"
              className={cn(
                buttonVariants({ variant: "default", size: "lg" }),
                "cta-pill h-11 px-6 font-semibold hover:bg-[var(--primary-hover)]"
              )}
            >
              {t("tryAgain")}
            </Link>
            <Link
              href="/"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 px-5 font-medium"
              )}
            >
              {t("backHome")}
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (job.status === "created") {
    return (
      <div className="mx-auto max-w-3xl px-4 py-16 sm:px-8">
        <div className="studio-surface space-y-6 p-6 sm:p-8">
          <h1 className="font-heading text-3xl font-bold tracking-[-0.02em] text-foreground">
            {t("draftTitle")}
          </h1>
          <p className="text-[15px] leading-relaxed text-muted-foreground">
            {t("draftBody")}
          </p>
          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              size="lg"
              disabled={startingDraft}
              onClick={() => void handleStartDraft()}
              className="cta-pill h-11 px-6 font-semibold hover:bg-[var(--primary-hover)]"
            >
              {startingDraft ? (
                <Loader2 className="size-4 animate-spin" />
              ) : (
                <Sparkles className="size-4" />
              )}
              <span>{t("startNow")}</span>
            </Button>
            <Button
              type="button"
              variant="outline"
              size="lg"
              disabled={deleting}
              onClick={() => void handleDeleteProject()}
              className="h-11 rounded-full border-border/80 px-5 font-medium text-destructive"
            >
              {t("deleteProject")}
            </Button>
          </div>
        </div>
      </div>
    );
  }

  if (job.status === "failed" || job.status === "cancelled") {
    const insufficientCredits = job.error_code === INSUFFICIENT_CREDITS_CODE;
    return (
      <div className="mx-auto max-w-3xl px-4 py-16 sm:px-8">
        <div className="studio-surface space-y-6 p-6 sm:p-8">
          <div className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider text-destructive uppercase">
            <AlertCircle className="size-4" />
            <span>{job.status}</span>
          </div>
          <h1 className="font-heading text-3xl font-bold tracking-[-0.02em] text-foreground">
            {job.status === "cancelled"
              ? t("cancelledTitle")
              : t("failedTitle")}
          </h1>
          {(insufficientCredits || job.user_message) && (
            <p className="text-[15px] leading-relaxed text-muted-foreground">
              {insufficientCredits
                ? tCredits("insufficient")
                : job.user_message}
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            <Link
              href={insufficientCredits ? "/billing" : "/clipper"}
              className={cn(
                buttonVariants({ variant: "default", size: "lg" }),
                "cta-pill h-11 px-6 font-semibold hover:bg-[var(--primary-hover)]"
              )}
            >
              {insufficientCredits ? tCredits("viewBilling") : t("tryAgain")}
            </Link>
            <Link
              href="/"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "h-11 rounded-full border-border/80 px-5 font-medium"
              )}
            >
              {t("backHome")}
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl space-y-10 px-4 py-10 sm:px-8 sm:py-12">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Link
          href="/clipper"
          className="inline-flex h-9 items-center rounded-full border border-border/80 bg-card/70 px-4 text-xs font-semibold text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground"
        >
          {t("backToClipper")}
        </Link>

        <div className="flex flex-wrap items-center gap-2.5">
          <Link
            href="/clipper"
            className={cn(
              buttonVariants({ variant: "default", size: "sm" }),
              "cta-pill h-9 px-4 text-xs font-semibold hover:bg-[var(--primary-hover)]"
            )}
          >
            {t("newProject")}
          </Link>

          <Dialog>
            <DialogTrigger
              render={
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-9 rounded-full border-border/80 px-4 text-xs font-medium text-destructive hover:border-destructive/40 hover:bg-destructive/10 hover:text-destructive"
                />
              }
            >
              <Trash2 className="size-3.5" />
              <span>{t("deleteProject")}</span>
            </DialogTrigger>
            <DialogContent className="studio-surface rounded-2xl">
              <DialogHeader>
                <DialogTitle>{t("deleteConfirmTitle")}</DialogTitle>
                <DialogDescription>{t("deleteConfirmBody")}</DialogDescription>
              </DialogHeader>
              <DialogFooter>
                <DialogClose
                  render={
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="rounded-full"
                    />
                  }
                >
                  {t("deleteCancel")}
                </DialogClose>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  disabled={deleting}
                  onClick={() => void handleDeleteProject()}
                  className="rounded-full"
                >
                  {deleting && <Loader2 className="size-3.5 animate-spin" />}
                  <span>{t("deleteConfirm")}</span>
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>
      </div>

      {/* Phase A: Processing or Awaiting Selection */}
      {PROCESSING_STATUSES.has(job.status) ? (
        <ProjectProcessingStage job={job} onJobUpdated={handleJobUpdated} />
      ) : (
        /* Phase B: Completed Clips Gallery */
        <div className="space-y-8">
          {/* Open-Canvas Project Header (not trapped inside a box) */}
          <header className="space-y-2.5">
            <h1 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground sm:text-3xl">
              {job.title || job.source_uri}
            </h1>
            <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1.5 font-semibold text-primary">
                <Scissors className="size-3.5" />
                {t("clipsHeading", { count: job.clips.length })}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Clock className="size-3.5" />
                {t("retentionNote")}
              </span>
            </div>
          </header>

          <div className="luminous-divider" />

          {job.clips.length === 0 ? (
            <div className="studio-surface space-y-4 p-8 text-center">
              <p className="text-[15px] text-muted-foreground">
                {t("emptyClipsTitle")}
              </p>
              <Link
                href="/clipper"
                className={cn(
                  buttonVariants({ variant: "default", size: "lg" }),
                  "cta-pill h-11 px-6 font-semibold hover:bg-[var(--primary-hover)]"
                )}
              >
                {t("newProject")}
              </Link>
            </div>
          ) : (
            /* Seamless Edge-to-Edge Clip Cards (zero nested borders, strict 0 MB MP4 preload) */
            <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {job.clips.map((clip, idx) => {
                const videoUrl = resolveArtifactUrl(
                  job.job_id,
                  clip.video_key,
                  `clips/${clip.clip_id}.mp4`
                );
                const posterUrl = clip.poster_key
                  ? resolveArtifactUrl(
                      job.job_id,
                      clip.poster_key,
                      `posters/${clip.clip_id}.jpg`
                    )
                  : null;
                const isPlaying = Boolean(playingClipIds[clip.clip_id]);

                return (
                  <motion.article
                    key={clip.clip_id}
                    initial={{ opacity: 0, y: 14 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{
                      duration: 0.36,
                      delay: Math.min(idx * 0.05, 0.25),
                      ease,
                    }}
                    className="studio-surface studio-surface-interactive flex flex-col overflow-hidden hover:-translate-y-1"
                  >
                    {/* Flush Edge-to-Edge 9:16 Poster/Video Stage */}
                    <div className="relative aspect-[9/16] w-full overflow-hidden border-b border-border/60 bg-slate-950">
                      {isPlaying ? (
                        <video
                          src={videoUrl}
                          poster={posterUrl ?? undefined}
                          crossOrigin="use-credentials"
                          controls
                          autoPlay
                          playsInline
                          preload="metadata"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <>
                          {posterUrl ? (
                            // eslint-disable-next-line @next/next/no-img-element
                            <img
                              src={posterUrl}
                              alt={clip.title}
                              crossOrigin="use-credentials"
                              loading="lazy"
                              className="h-full w-full object-cover transition-transform duration-500 hover:scale-[1.03]"
                            />
                          ) : (
                            <div className="flex h-full w-full items-center justify-center bg-slate-950" />
                          )}

                          <button
                            type="button"
                            aria-label={`${t("playClip")}: ${clip.title}`}
                            onClick={() =>
                              setPlayingClipIds((prev) => ({
                                ...prev,
                                [clip.clip_id]: true,
                              }))
                            }
                            className="group absolute inset-0 flex items-center justify-center bg-black/25 transition-colors hover:bg-black/35"
                          >
                            <span className="cta-pill flex size-13 items-center justify-center bg-primary text-white transition-transform group-hover:scale-105">
                              <Play className="ml-0.5 size-5 fill-white" />
                            </span>
                          </button>
                        </>
                      )}

                      <div className="pointer-events-none absolute top-3 right-3 left-3 flex items-center justify-between text-[11px] font-semibold text-white">
                        <span className="font-tabular rounded-full bg-black/70 px-2.5 py-0.5 backdrop-blur-sm">
                          {t("scoreBadge", { score: clip.virality_score })}
                        </span>
                        <span className="font-tabular rounded-full bg-black/70 px-2.5 py-0.5 backdrop-blur-sm">
                          {formatClipDuration(clip.duration_sec)}
                        </span>
                      </div>

                      {clip.render_status === "rendering" && (
                        <div className="absolute right-3 bottom-3 left-3 flex items-center justify-center gap-1.5 rounded-full bg-primary px-3 py-1.5 text-xs font-semibold text-white">
                          <Loader2 className="size-3.5 animate-spin" />
                          <span>{t("updatingBadge")}</span>
                        </div>
                      )}
                      {clip.render_status === "failed" && (
                        <div className="absolute right-3 bottom-3 left-3 rounded-full bg-destructive px-3 py-1.5 text-center text-xs font-semibold text-white">
                          {t("failedBadge")}
                        </div>
                      )}
                    </div>

                    <div className="flex flex-1 flex-col gap-4 p-4">
                      <div className="space-y-1.5">
                        <h2 className="line-clamp-2 font-heading text-base font-bold tracking-[-0.02em] text-foreground">
                          {clip.title}
                        </h2>
                        <p className="line-clamp-2 text-xs leading-relaxed text-muted-foreground">
                          {clip.hook}
                        </p>
                      </div>

                      <div className="mt-auto flex flex-wrap items-center gap-2 pt-1">
                        <a
                          href={videoUrl}
                          download={`${clip.clip_id}.mp4`}
                          className={cn(
                            buttonVariants({ variant: "default", size: "sm" }),
                            "cta-pill h-9 flex-1 text-xs font-semibold hover:bg-[var(--primary-hover)]"
                          )}
                        >
                          <Download className="size-3.5" />
                          <span>{t("downloadAction")}</span>
                        </a>

                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setEditingClipId(clip.clip_id)}
                          className="h-9 rounded-full border-border/80 px-3.5 text-xs font-medium hover:border-primary/40"
                        >
                          <SlidersHorizontal className="size-3.5" />
                          <span>{t("quickEditAction")}</span>
                        </Button>

                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-sm"
                          aria-label={t("copyCaptionAction")}
                          onClick={() => handleCopyCaption(clip)}
                          className="rounded-full"
                        >
                          <Copy className="size-3.5" />
                        </Button>
                      </div>
                    </div>
                  </motion.article>
                );
              })}
            </div>
          )}
        </div>
      )}

      <ClipQuickEditDrawer
        jobId={job.job_id}
        clipId={editingClipId}
        onClose={handleCloseQuickEdit}
        onUpdated={handleJobUpdated}
      />
    </div>
  );
}
