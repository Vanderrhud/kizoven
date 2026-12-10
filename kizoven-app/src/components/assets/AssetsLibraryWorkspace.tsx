/* eslint-disable @next/next/no-img-element */
"use client";

import * as React from "react";
import Link from "next/link";
import {
  Clock,
  Copy,
  Download,
  ExternalLink,
  Film,
  FolderOpen,
  Grid2x2,
  Image as ImageIcon,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  Scissors,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { Badge } from "@/components/ui/badge";
import { BlurFade } from "@/components/ui/blur-fade";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NumberTicker } from "@/components/ui/number-ticker";
import { Skeleton } from "@/components/ui/skeleton";
import { clipperApi, resolveArtifactUrl } from "@/lib/clipper-api";
import {
  getSavedUpscaledAssetsServerSnapshot,
  loadSavedUpscaledAssets,
  removeUpscaledAsset,
  subscribeUpscaledAssets,
  type SavedUpscaledAsset,
} from "@/lib/upscaler-store";
import { cn } from "@/lib/utils";
import type { ClipSummary, JobSnapshot, JobStatus } from "@/types/clipper";

type TypeFilter = "all" | "clips" | "images" | "projects";
type StatusFilter = "all" | "ready" | "in_progress" | "attention";
type ViewMode = "grouped" | "grid";
type SortMode = "newest" | "score";

interface FlattenedClipItem {
  clip: ClipSummary;
  job: JobSnapshot;
  projectTitle: string;
  posterUrl: string | null;
  videoUrl: string;
}

type PreviewTarget =
  | { kind: "clip"; item: FlattenedClipItem }
  | { kind: "image"; item: SavedUpscaledAsset }
  | null;

function isActiveStatus(status: JobStatus): boolean {
  return (
    status === "created" ||
    status === "queued" ||
    status === "running" ||
    status === "in_progress" ||
    status === "awaiting_selection"
  );
}

function isAttentionStatus(status: JobStatus): boolean {
  return status === "failed" || status === "cancelled";
}

function formatDuration(sec: number): string {
  const total = Math.max(0, Math.round(sec));
  const mins = Math.floor(total / 60);
  const rem = total % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "—";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatRelativeDate(iso: string): string {
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return "";
  const diffMin = Math.max(0, Math.floor((Date.now() - parsed) / 60000));
  if (diffMin < 1) return "Just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDays = Math.floor(diffHr / 24);
  return `${diffDays}d ago`;
}

function statusPillTone(status: JobStatus): string {
  if (status === "completed") {
    return "border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
  }
  if (isActiveStatus(status)) {
    return "border-primary/30 bg-primary/10 text-primary";
  }
  return "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300";
}

function statusLabelText(status: JobStatus): string {
  switch (status) {
    case "completed":
      return "Ready";
    case "awaiting_selection":
      return "Shortlist ready";
    case "queued":
      return "Queued";
    case "running":
    case "in_progress":
      return "Processing";
    case "created":
      return "Draft";
    case "cancelled":
      return "Stopped";
    case "failed":
      return "Needs attention";
    default:
      return status;
  }
}

export function AssetsLibraryWorkspace() {
  const { user } = useAuthSession();
  const userId = user?.user_id;
  return <AssetsLibrary key={userId} userId={userId} />;
}

function AssetsLibrary({ userId }: { userId?: string }) {
  const t = useTranslations("assets");

  const [jobs, setJobs] = React.useState<JobSnapshot[]>([]);
  const savedImages = React.useSyncExternalStore(
    subscribeUpscaledAssets,
    () => loadSavedUpscaledAssets(userId),
    getSavedUpscaledAssetsServerSnapshot
  );
  const [loading, setLoading] = React.useState(true);
  const [loadError, setLoadError] = React.useState(false);

  const [query, setQuery] = React.useState("");
  const [typeFilter, setTypeFilter] = React.useState<TypeFilter>("all");
  const [statusFilter, setStatusFilter] = React.useState<StatusFilter>("all");
  const [viewMode, setViewMode] = React.useState<ViewMode>("grouped");
  const [sortMode, setSortMode] = React.useState<SortMode>("newest");

  const [previewTarget, setPreviewTarget] = React.useState<PreviewTarget>(null);
  const [deleteTarget, setDeleteTarget] = React.useState<JobSnapshot | null>(
    null
  );
  const [deleting, setDeleting] = React.useState(false);

  const reloadLibrary = React.useCallback(async () => {
    setLoading(true);
    setLoadError(false);
    try {
      const res = await clipperApi.listJobs();
      setJobs(res.jobs ?? []);
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await clipperApi.listJobs();
        if (!cancelled) {
          setJobs(res.jobs ?? []);
          setLoadError(false);
        }
      } catch {
        if (!cancelled) {
          setLoadError(true);
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const normalizedQuery = query.trim().toLowerCase();

  const allClipItems = React.useMemo<FlattenedClipItem[]>(() => {
    const items: FlattenedClipItem[] = [];
    for (const job of jobs) {
      const projectTitle = job.title?.trim() || t("untitledProject");
      for (const clip of job.clips ?? []) {
        const posterUrl = clip.poster_key
          ? resolveArtifactUrl(job.job_id, clip.poster_key, "")
          : null;
        const videoUrl = resolveArtifactUrl(
          job.job_id,
          clip.video_key,
          `clips/${clip.clip_id}.mp4`
        );
        items.push({
          clip,
          job,
          projectTitle,
          posterUrl,
          videoUrl,
        });
      }
    }
    return items;
  }, [jobs, t]);

  const filteredJobs = React.useMemo(() => {
    return jobs.filter((job) => {
      if (statusFilter === "ready" && job.status !== "completed") return false;
      if (statusFilter === "in_progress" && !isActiveStatus(job.status))
        return false;
      if (statusFilter === "attention" && !isAttentionStatus(job.status))
        return false;

      if (!normalizedQuery) return true;
      const titleMatch = (job.title || "")
        .toLowerCase()
        .includes(normalizedQuery);
      const clipMatch = (job.clips ?? []).some(
        (c) =>
          c.title.toLowerCase().includes(normalizedQuery) ||
          c.hook.toLowerCase().includes(normalizedQuery)
      );
      return titleMatch || clipMatch;
    });
  }, [jobs, statusFilter, normalizedQuery]);

  const filteredClips = React.useMemo(() => {
    const matched = allClipItems.filter(({ clip, job, projectTitle }) => {
      if (statusFilter === "ready" && clip.render_status !== "ready")
        return false;
      if (
        statusFilter === "in_progress" &&
        clip.render_status !== "rendering" &&
        !isActiveStatus(job.status)
      ) {
        return false;
      }
      if (
        statusFilter === "attention" &&
        clip.render_status !== "failed" &&
        !isAttentionStatus(job.status)
      ) {
        return false;
      }
      if (!normalizedQuery) return true;
      return (
        clip.title.toLowerCase().includes(normalizedQuery) ||
        clip.hook.toLowerCase().includes(normalizedQuery) ||
        projectTitle.toLowerCase().includes(normalizedQuery)
      );
    });

    return [...matched].sort((a, b) => {
      if (sortMode === "score") {
        return b.clip.virality_score - a.clip.virality_score;
      }
      return Date.parse(b.clip.created_at) - Date.parse(a.clip.created_at);
    });
  }, [allClipItems, statusFilter, normalizedQuery, sortMode]);

  const filteredImages = React.useMemo(() => {
    if (statusFilter === "in_progress" || statusFilter === "attention") {
      return [];
    }
    return savedImages.filter((img) => {
      if (!normalizedQuery) return true;
      return (
        img.name.toLowerCase().includes(normalizedQuery) ||
        `${img.scale}x`.includes(normalizedQuery)
      );
    });
  }, [savedImages, statusFilter, normalizedQuery]);

  const hasAnyAssets = jobs.length > 0 || savedImages.length > 0;
  const showProjectsOrClips =
    typeFilter === "all" || typeFilter === "clips" || typeFilter === "projects";
  const showImages = typeFilter === "all" || typeFilter === "images";

  const visibleCount =
    (typeFilter === "clips"
      ? filteredClips.length
      : showProjectsOrClips
        ? filteredJobs.length
        : 0) + (showImages ? filteredImages.length : 0);

  async function handleCopyCaption(clip: ClipSummary) {
    const caption = [
      clip.social_caption || clip.hook || clip.title,
      clip.hashtags?.length ? clip.hashtags.join(" ") : "",
    ]
      .filter(Boolean)
      .join("\n\n");
    try {
      await navigator.clipboard.writeText(caption);
      toast.success(t("captionCopied"));
    } catch {
      toast.error("Could not copy caption to clipboard.");
    }
  }

  async function handleConfirmDeleteProject() {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await clipperApi.deleteJob(deleteTarget.job_id);
      setJobs((prev) =>
        prev.filter((item) => item.job_id !== deleteTarget.job_id)
      );
      toast.success(t("deletedToast"));
      setDeleteTarget(null);
    } catch {
      toast.error("Could not delete project right now.");
    } finally {
      setDeleting(false);
    }
  }

  function handleDeleteImage(id: string) {
    removeUpscaledAsset(id, userId);
    if (previewTarget?.kind === "image" && previewTarget.item.id === id) {
      setPreviewTarget(null);
    }
    toast.success(t("deleteImageToast"));
  }

  function resetAllFilters() {
    setQuery("");
    setTypeFilter("all");
    setStatusFilter("all");
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6 pb-12">
      {/* Studio Header */}
      <BlurFade delay={0.02} duration={0.35}>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div className="space-y-1.5">
            <p className="text-xs font-semibold tracking-wider text-primary uppercase">
              {t("eyebrow")}
            </p>
            <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              {t("heading")}
            </h1>
            <p className="max-w-xl text-sm text-muted-foreground">
              {t("body")}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <Button
              render={<Link href="/upscaler" />}
              variant="outline"
              className="rounded-full"
            >
              <Sparkles className="size-4 text-primary" />
              {t("openUpscalerAction")}
            </Button>
            <Button
              render={<Link href="/clipper" />}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              <Scissors className="size-4" />
              {t("newVideoAction")}
            </Button>
          </div>
        </div>
      </BlurFade>

      {/* Summary metrics strip */}
      {!loading && !loadError && hasAnyAssets && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-y border-border/70 py-3">
          <div className="flex flex-wrap items-center gap-5 text-sm">
            <div className="flex items-center gap-2">
              <Film className="size-4 text-primary" />
              <span className="font-tabular font-semibold text-foreground">
                <NumberTicker value={allClipItems.length} />
              </span>
              <span className="text-muted-foreground">{t("statClips")}</span>
            </div>
            <div className="flex items-center gap-2">
              <Layers className="size-4 text-muted-foreground" />
              <span className="font-tabular font-semibold text-foreground">
                <NumberTicker value={jobs.length} />
              </span>
              <span className="text-muted-foreground">{t("statProjects")}</span>
            </div>
            <div className="flex items-center gap-2">
              <ImageIcon className="size-4 text-muted-foreground" />
              <span className="font-tabular font-semibold text-foreground">
                <NumberTicker value={savedImages.length} />
              </span>
              <span className="text-muted-foreground">{t("statImages")}</span>
            </div>
          </div>
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <Clock className="size-3.5" />
            {t("retentionBadge")}
          </span>
        </div>
      )}

      {/* Search & Filter Toolbar */}
      {hasAnyAssets && !loadError && (
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
            <div className="relative w-full md:max-w-sm">
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("searchPlaceholder")}
                className="h-10 rounded-full bg-card pl-9"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {/* View mode toggle */}
              <div className="inline-flex items-center rounded-full border border-border bg-card p-0.5">
                <button
                  type="button"
                  onClick={() => setViewMode("grouped")}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                    viewMode === "grouped"
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Layers className="size-3.5" />
                  {t("viewGrouped")}
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("grid")}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                    viewMode === "grid"
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Grid2x2 className="size-3.5" />
                  {t("viewGrid")}
                </button>
              </div>

              {/* Sort toggle for clip grid */}
              <div className="inline-flex items-center rounded-full border border-border bg-card p-0.5">
                <button
                  type="button"
                  onClick={() => setSortMode("newest")}
                  className={cn(
                    "rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                    sortMode === "newest"
                      ? "bg-secondary text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {t("sortNewest")}
                </button>
                <button
                  type="button"
                  onClick={() => setSortMode("score")}
                  className={cn(
                    "rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                    sortMode === "score"
                      ? "bg-secondary text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {t("sortScore")}
                </button>
              </div>

              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                onClick={() => void reloadLibrary()}
                aria-label={t("reloadAction")}
                className="rounded-full"
              >
                <RefreshCw
                  className={cn("size-4", loading && "animate-spin")}
                />
              </Button>
            </div>
          </div>

          {/* Type & Status Pills */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: t("filterAll") },
                  { id: "clips", label: t("filterClips") },
                  { id: "images", label: t("filterImages") },
                  { id: "projects", label: t("filterProjects") },
                ] as const
              ).map((pill) => (
                <button
                  key={pill.id}
                  type="button"
                  onClick={() => setTypeFilter(pill.id)}
                  className={cn(
                    "rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors",
                    typeFilter === pill.id
                      ? "border-primary/40 bg-accent text-accent-foreground"
                      : "border-border bg-card text-muted-foreground hover:text-foreground"
                  )}
                >
                  {pill.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: t("statusAll") },
                  { id: "ready", label: t("statusReady") },
                  { id: "in_progress", label: t("statusInProgress") },
                  { id: "attention", label: t("statusAttention") },
                ] as const
              ).map((pill) => (
                <button
                  key={pill.id}
                  type="button"
                  onClick={() => setStatusFilter(pill.id)}
                  className={cn(
                    "rounded-full px-2.5 py-1 text-xs font-medium transition-colors",
                    statusFilter === pill.id
                      ? "bg-foreground text-background"
                      : "text-muted-foreground hover:bg-muted hover:text-foreground"
                  )}
                >
                  {pill.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Loading Skeleton */}
      {loading && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div
              key={idx}
              className="studio-surface flex flex-col gap-3 overflow-hidden p-4"
            >
              <Skeleton className="aspect-[9/12] w-full rounded-xl" />
              <Skeleton className="h-4 w-3/4" />
              <Skeleton className="h-3 w-1/2" />
            </div>
          ))}
        </div>
      )}

      {/* Connection Error State */}
      {!loading && loadError && (
        <div className="studio-surface flex flex-col items-center justify-center gap-4 px-6 py-14 text-center">
          <div className="flex size-12 items-center justify-center rounded-2xl bg-muted text-muted-foreground">
            <FolderOpen className="size-6" />
          </div>
          <div className="space-y-1">
            <h2 className="font-heading text-lg font-semibold text-foreground">
              {t("loadErrorTitle")}
            </h2>
            <p className="max-w-md text-sm text-muted-foreground">
              {t("loadErrorBody")}
            </p>
          </div>
          <Button
            type="button"
            onClick={() => void reloadLibrary()}
            className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
          >
            <RefreshCw className="size-4" />
            {t("reloadAction")}
          </Button>
        </div>
      )}

      {/* Universal Tool-Agnostic Empty State */}
      {!loading && !loadError && !hasAnyAssets && (
        <div className="studio-surface flex flex-col items-center justify-center gap-5 px-6 py-16 text-center">
          <div className="flex size-14 items-center justify-center rounded-2xl bg-accent text-primary">
            <FolderOpen className="size-7" />
          </div>
          <div className="space-y-1.5">
            <h2 className="font-heading text-xl font-semibold text-foreground">
              {t("emptyTitle")}
            </h2>
            <p className="max-w-md text-sm text-muted-foreground">
              {t("emptyBody")}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-3">
            <Button
              render={<Link href="/clipper" />}
              className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
            >
              <Scissors className="size-4" />
              {t("newVideoAction")}
            </Button>
            <Button
              render={<Link href="/upscaler" />}
              variant="outline"
              className="rounded-full"
            >
              <Sparkles className="size-4 text-primary" />
              {t("openUpscalerAction")}
            </Button>
          </div>
        </div>
      )}

      {/* Filter No-Match State */}
      {!loading && !loadError && hasAnyAssets && visibleCount === 0 && (
        <div className="studio-surface flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
          <p className="font-heading text-lg font-semibold text-foreground">
            {t("noMatchTitle")}
          </p>
          <p className="max-w-md text-sm text-muted-foreground">
            {t("noMatchBody")}
          </p>
          <Button
            type="button"
            variant="outline"
            onClick={resetAllFilters}
            className="mt-1 rounded-full"
          >
            {t("resetFilters")}
          </Button>
        </div>
      )}

      {/* Main Content: Grouped by Project OR Flat Grid */}
      {!loading && !loadError && hasAnyAssets && visibleCount > 0 && (
        <div className="flex flex-col gap-8">
          {/* Enhanced Images Section (shown at top when Images filter active, or cleanly below projects) */}
          {showImages &&
            filteredImages.length > 0 &&
            typeFilter === "images" && (
              <UpscaledImagesSection
                images={filteredImages}
                onPreview={(item) => setPreviewTarget({ kind: "image", item })}
                onDelete={handleDeleteImage}
                t={t}
              />
            )}

          {/* Video Clipper Projects / Clips */}
          {showProjectsOrClips && (
            <>
              {viewMode === "grouped" && typeFilter !== "clips" ? (
                <div className="flex flex-col gap-6">
                  {filteredJobs.map((job) => {
                    const projectTitle =
                      job.title?.trim() || t("untitledProject");
                    const jobClips = (job.clips ?? []).filter((clip) => {
                      if (!normalizedQuery) return true;
                      return (
                        projectTitle.toLowerCase().includes(normalizedQuery) ||
                        clip.title.toLowerCase().includes(normalizedQuery) ||
                        clip.hook.toLowerCase().includes(normalizedQuery)
                      );
                    });
                    const sortedClips = [...jobClips].sort((a, b) =>
                      sortMode === "score"
                        ? b.virality_score - a.virality_score
                        : Date.parse(b.created_at) - Date.parse(a.created_at)
                    );

                    return (
                      <section
                        key={job.job_id}
                        className="studio-surface flex flex-col gap-4 p-4 sm:p-5"
                      >
                        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Link
                                href={`/clipper/${encodeURIComponent(job.job_id)}`}
                                className="truncate font-heading text-base font-semibold text-foreground transition-colors hover:text-primary sm:text-lg"
                              >
                                {projectTitle}
                              </Link>
                              <Badge
                                variant="outline"
                                className={cn(
                                  "rounded-full text-[11px] font-medium",
                                  statusPillTone(job.status)
                                )}
                              >
                                {isActiveStatus(job.status) && (
                                  <span className="mr-1 inline-block size-1.5 animate-pulse rounded-full bg-primary" />
                                )}
                                {statusLabelText(job.status)}
                              </Badge>
                            </div>
                            <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                              <span>
                                {t("clipCount", {
                                  count: job.clips?.length ?? 0,
                                })}
                              </span>
                              <span>•</span>
                              <span>{formatRelativeDate(job.created_at)}</span>
                            </div>
                          </div>

                          <div className="flex shrink-0 items-center gap-2">
                            <Button
                              render={
                                <Link
                                  href={`/clipper/${encodeURIComponent(job.job_id)}`}
                                />
                              }
                              variant="outline"
                              size="sm"
                              className="rounded-full"
                            >
                              <ExternalLink className="size-3.5" />
                              {t("openProject")}
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => setDeleteTarget(job)}
                              className="rounded-full text-muted-foreground hover:text-destructive"
                            >
                              <Trash2 className="size-3.5" />
                              <span className="sr-only sm:not-sr-only">
                                {t("deleteProject")}
                              </span>
                            </Button>
                          </div>
                        </div>

                        {sortedClips.length > 0 && typeFilter !== "projects" ? (
                          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                            {sortedClips.map((clip) => {
                              const posterUrl = clip.poster_key
                                ? resolveArtifactUrl(
                                    job.job_id,
                                    clip.poster_key,
                                    ""
                                  )
                                : null;
                              const videoUrl = resolveArtifactUrl(
                                job.job_id,
                                clip.video_key,
                                `clips/${clip.clip_id}.mp4`
                              );
                              const item: FlattenedClipItem = {
                                clip,
                                job,
                                projectTitle,
                                posterUrl,
                                videoUrl,
                              };
                              return (
                                <ClipAssetCard
                                  key={`${job.job_id}-${clip.clip_id}`}
                                  item={item}
                                  showProjectName={false}
                                  onPreview={() =>
                                    setPreviewTarget({ kind: "clip", item })
                                  }
                                  onCopyCaption={() =>
                                    void handleCopyCaption(clip)
                                  }
                                  t={t}
                                />
                              );
                            })}
                          </div>
                        ) : (
                          <div className="flex flex-col gap-2 rounded-xl bg-muted/50 px-4 py-3 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
                            <span>
                              {job.status === "awaiting_selection"
                                ? t("awaitingSelectionHint")
                                : isActiveStatus(job.status)
                                  ? t("inProgressHint")
                                  : job.clips?.length
                                    ? t("clipCount", {
                                        count: job.clips.length,
                                      })
                                    : t("failedHint")}
                            </span>
                            <Link
                              href={`/clipper/${encodeURIComponent(job.job_id)}`}
                              className="font-medium text-primary hover:underline"
                            >
                              {t("openProject")}
                            </Link>
                          </div>
                        )}
                      </section>
                    );
                  })}
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {filteredClips.map((item) => (
                    <ClipAssetCard
                      key={`${item.job.job_id}-${item.clip.clip_id}`}
                      item={item}
                      showProjectName
                      onPreview={() => setPreviewTarget({ kind: "clip", item })}
                      onCopyCaption={() => void handleCopyCaption(item.clip)}
                      t={t}
                    />
                  ))}
                </div>
              )}
            </>
          )}

          {/* Enhanced Images Section when viewing All */}
          {showImages &&
            filteredImages.length > 0 &&
            typeFilter !== "images" && (
              <UpscaledImagesSection
                images={filteredImages}
                onPreview={(item) => setPreviewTarget({ kind: "image", item })}
                onDelete={handleDeleteImage}
                t={t}
              />
            )}
        </div>
      )}

      {/* On-Demand Quick Preview Dialog (0 MB MP4 preload until opened) */}
      <Dialog
        open={previewTarget !== null}
        onOpenChange={(open) => {
          if (!open) setPreviewTarget(null);
        }}
      >
        <DialogContent className="sm:max-w-2xl">
          {previewTarget?.kind === "clip" && (
            <>
              <DialogHeader>
                <DialogTitle className="pr-8 font-heading text-lg">
                  {previewTarget.item.clip.title}
                </DialogTitle>
                <DialogDescription className="flex flex-wrap items-center gap-2 text-xs">
                  <span>{previewTarget.item.projectTitle}</span>
                  <span>•</span>
                  <span className="font-tabular">
                    {formatDuration(previewTarget.item.clip.duration_sec)}
                  </span>
                  <span>•</span>
                  <span className="font-tabular">
                    {formatBytes(previewTarget.item.clip.file_size_bytes)}
                  </span>
                </DialogDescription>
              </DialogHeader>

              <div className="mx-auto flex max-h-[62vh] w-full items-center justify-center overflow-hidden rounded-xl bg-slate-950">
                <video
                  key={previewTarget.item.videoUrl}
                  src={previewTarget.item.videoUrl}
                  poster={previewTarget.item.posterUrl || undefined}
                  crossOrigin="use-credentials"
                  controls
                  autoPlay
                  playsInline
                  className="max-h-[62vh] w-auto max-w-full"
                />
              </div>

              {previewTarget.item.clip.hook && (
                <p className="text-xs leading-relaxed text-muted-foreground">
                  {previewTarget.item.clip.hook}
                </p>
              )}

              <DialogFooter className="flex-wrap gap-2 sm:justify-between">
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      void handleCopyCaption(previewTarget.item.clip)
                    }
                    className="rounded-full"
                  >
                    <Copy className="size-3.5" />
                    {t("copyCaption")}
                  </Button>
                  <Button
                    render={
                      <Link
                        href={`/clipper/${encodeURIComponent(previewTarget.item.job.job_id)}`}
                      />
                    }
                    variant="outline"
                    size="sm"
                    className="rounded-full"
                  >
                    <ExternalLink className="size-3.5" />
                    {t("openProject")}
                  </Button>
                </div>

                <Button
                  render={
                    <a
                      href={previewTarget.item.videoUrl}
                      download={`${previewTarget.item.clip.clip_id}.mp4`}
                    />
                  }
                  size="sm"
                  className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
                >
                  <Download className="size-3.5" />
                  {t("downloadAction")}
                </Button>
              </DialogFooter>
            </>
          )}

          {previewTarget?.kind === "image" && (
            <>
              <DialogHeader>
                <DialogTitle className="pr-8 font-heading text-lg">
                  {previewTarget.item.name}
                </DialogTitle>
                <DialogDescription className="font-tabular text-xs">
                  {previewTarget.item.scale}x • {previewTarget.item.outputWidth}
                  ×{previewTarget.item.outputHeight} •{" "}
                  {formatBytes(previewTarget.item.fileSizeBytes)}
                </DialogDescription>
              </DialogHeader>

              <div className="flex max-h-[62vh] w-full items-center justify-center overflow-hidden rounded-xl bg-slate-950 p-2">
                <img
                  src={previewTarget.item.enhancedDataUrl}
                  alt={previewTarget.item.name}
                  className="max-h-[58vh] w-auto max-w-full rounded-lg object-contain"
                />
              </div>

              <DialogFooter className="flex-wrap gap-2 sm:justify-between">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => handleDeleteImage(previewTarget.item.id)}
                  className="rounded-full text-destructive hover:text-destructive"
                >
                  <Trash2 className="size-3.5" />
                  {t("deleteProject")}
                </Button>
                <Button
                  render={
                    <a
                      href={previewTarget.item.enhancedDataUrl}
                      download={`kizoven-${previewTarget.item.scale}x-${previewTarget.item.name.replace(/\.[^.]+$/, "")}.${previewTarget.item.format}`}
                    />
                  }
                  size="sm"
                  className="cta-pill bg-primary text-primary-foreground hover:bg-primary-hover"
                >
                  <Download className="size-3.5" />
                  {t("downloadAction")}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Delete Project Confirmation Dialog */}
      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deleting) setDeleteTarget(null);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="font-heading">
              {t("deleteDialogTitle")}
            </DialogTitle>
            <DialogDescription>
              {t("deleteDialogBody", {
                title: deleteTarget?.title?.trim() || t("untitledProject"),
              })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={deleting}
              onClick={() => setDeleteTarget(null)}
              className="rounded-full"
            >
              {t("deleteCancel")}
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={deleting}
              onClick={() => void handleConfirmDeleteProject()}
              className="rounded-full"
            >
              {deleting && <Loader2 className="size-3.5 animate-spin" />}
              {t("deleteConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

interface ClipAssetCardProps {
  item: FlattenedClipItem;
  showProjectName: boolean;
  onPreview: () => void;
  onCopyCaption: () => void;
  t: ReturnType<typeof useTranslations<"assets">>;
}

function ClipAssetCard({
  item,
  showProjectName,
  onPreview,
  onCopyCaption,
  t,
}: ClipAssetCardProps) {
  const { clip, job, projectTitle, posterUrl, videoUrl } = item;

  return (
    <article className="group flex flex-col overflow-hidden rounded-2xl border border-border/80 bg-card transition-all duration-200 hover:border-primary/40">
      {/* Poster Viewport — strictly 0 MB MP4 preload */}
      <button
        type="button"
        onClick={onPreview}
        className="relative aspect-[9/12] w-full overflow-hidden bg-slate-950 text-left focus-visible:outline-2 focus-visible:outline-primary"
      >
        {posterUrl ? (
          <img
            src={posterUrl}
            alt={clip.title}
            crossOrigin="use-credentials"
            loading="lazy"
            className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
          />
        ) : (
          <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-b from-slate-900 to-slate-950 text-slate-400">
            <Film className="size-7 text-primary/80" />
            <span className="text-xs font-medium">9:16 Clip</span>
          </div>
        )}

        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/70 via-black/10 to-black/25" />

        {/* Top badges */}
        <div className="absolute top-2.5 right-2.5 left-2.5 flex items-center justify-between gap-2">
          <span className="font-tabular rounded-full bg-black/65 px-2.5 py-0.5 text-[11px] font-semibold text-white backdrop-blur-sm">
            {t("scoreLabel", { score: Math.round(clip.virality_score) })}
          </span>
          <span className="font-tabular rounded-full bg-black/65 px-2 py-0.5 text-[11px] font-medium text-white backdrop-blur-sm">
            {formatDuration(clip.duration_sec)}
          </span>
        </div>

        {/* Center Play indicator */}
        <div className="absolute inset-0 flex items-center justify-center">
          <span className="flex size-11 items-center justify-center rounded-full bg-primary/90 text-white shadow-lg transition-transform duration-200 group-hover:scale-105">
            <Play className="ml-0.5 size-5 fill-current" />
          </span>
        </div>
      </button>

      {/* Metadata & Actions */}
      <div className="flex flex-1 flex-col gap-2.5 p-3.5">
        <div className="space-y-1">
          <h3 className="line-clamp-2 text-sm leading-snug font-semibold text-foreground">
            {clip.title}
          </h3>
          {showProjectName && (
            <Link
              href={`/clipper/${encodeURIComponent(job.job_id)}`}
              className="block truncate text-xs text-muted-foreground hover:text-primary"
            >
              {projectTitle}
            </Link>
          )}
        </div>

        <div className="mt-auto flex flex-wrap items-center justify-between gap-1.5 border-t border-border/60 pt-2.5">
          <div className="flex items-center gap-1">
            <Button
              render={<a href={videoUrl} download={`${clip.clip_id}.mp4`} />}
              variant="ghost"
              size="icon-sm"
              aria-label={t("downloadAction")}
              title={t("downloadAction")}
              className="rounded-full"
            >
              <Download className="size-3.5" />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={onCopyCaption}
              aria-label={t("copyCaption")}
              title={t("copyCaption")}
              className="rounded-full"
            >
              <Copy className="size-3.5" />
            </Button>
            {posterUrl && (
              <Button
                render={
                  <Link
                    href={`/upscaler?src=${encodeURIComponent(posterUrl)}&name=${encodeURIComponent(`${clip.clip_id}-poster.jpg`)}`}
                  />
                }
                variant="ghost"
                size="icon-sm"
                aria-label={t("enhancePoster")}
                title={t("enhancePoster")}
                className="rounded-full"
              >
                <Sparkles className="size-3.5 text-primary" />
              </Button>
            )}
          </div>

          <button
            type="button"
            onClick={onPreview}
            className="text-xs font-medium text-primary hover:underline"
          >
            {t("previewAction")}
          </button>
        </div>
      </div>
    </article>
  );
}

interface UpscaledImagesSectionProps {
  images: SavedUpscaledAsset[];
  onPreview: (item: SavedUpscaledAsset) => void;
  onDelete: (id: string) => void;
  t: ReturnType<typeof useTranslations<"assets">>;
}

function UpscaledImagesSection({
  images,
  onPreview,
  onDelete,
  t,
}: UpscaledImagesSectionProps) {
  return (
    <section className="studio-surface flex flex-col gap-4 p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <h2 className="font-heading text-base font-semibold text-foreground sm:text-lg">
            {t("imagesSectionTitle")}
          </h2>
          <p className="text-xs text-muted-foreground">
            {t("imagesSectionNote")}
          </p>
        </div>
        <Button
          render={<Link href="/upscaler" />}
          variant="outline"
          size="sm"
          className="rounded-full"
        >
          <Sparkles className="size-3.5 text-primary" />
          {t("openUpscalerAction")}
        </Button>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {images.map((item) => (
          <article
            key={item.id}
            className="group flex flex-col overflow-hidden rounded-2xl border border-border/80 bg-card transition-all duration-200 hover:border-primary/40"
          >
            <button
              type="button"
              onClick={() => onPreview(item)}
              className="relative aspect-[4/3] w-full overflow-hidden bg-slate-950"
            >
              <img
                src={item.enhancedDataUrl}
                alt={item.name}
                className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
              />
              <span className="font-tabular absolute top-2.5 left-2.5 rounded-full bg-primary px-2.5 py-0.5 text-[11px] font-semibold text-white">
                {item.scale}x
              </span>
            </button>
            <div className="flex flex-1 flex-col gap-2 p-3.5">
              <p className="truncate text-sm font-semibold text-foreground">
                {item.name}
              </p>
              <p className="font-tabular text-xs text-muted-foreground">
                {item.outputWidth}×{item.outputHeight} •{" "}
                {formatBytes(item.fileSizeBytes)}
              </p>
              <div className="mt-auto flex items-center justify-between border-t border-border/60 pt-2.5">
                <div className="flex items-center gap-1">
                  <Button
                    render={
                      <a
                        href={item.enhancedDataUrl}
                        download={`kizoven-${item.scale}x-${item.name.replace(/\.[^.]+$/, "")}.${item.format}`}
                      />
                    }
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t("downloadAction")}
                    className="rounded-full"
                  >
                    <Download className="size-3.5" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    onClick={() => onDelete(item.id)}
                    aria-label={t("deleteProject")}
                    className="rounded-full text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </Button>
                </div>
                <button
                  type="button"
                  onClick={() => onPreview(item)}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  {t("previewAction")}
                </button>
              </div>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}
