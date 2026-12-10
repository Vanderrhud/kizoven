"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertCircle,
  Check,
  Loader2,
  RefreshCw,
  Sparkles,
  X,
} from "lucide-react";
import { motion } from "motion/react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { BorderBeam } from "@/components/ui/border-beam";
import { Button } from "@/components/ui/button";
import { TextShimmer } from "@/components/ui/text-shimmer";
import {
  InsufficientCreditsError,
  quoteClipSelection,
} from "@/lib/billing-api";
import { ClipperApiError, clipperApi } from "@/lib/clipper-api";
import { cn } from "@/lib/utils";
import type {
  ClipsPlanArtifact,
  CuratedClipCandidate,
  JobSnapshot,
} from "@/types/clipper";

const ORDERED_STAGE_KEYS = [
  "ingestor",
  "transcriber",
  "curator",
  "clip_fetcher",
  "reframer",
  "renderer",
] as const;

interface ProjectProcessingStageProps {
  job: JobSnapshot;
  onJobUpdated: (snap: JobSnapshot) => void;
}

export function ProjectProcessingStage({
  job,
  onJobUpdated,
}: ProjectProcessingStageProps) {
  const t = useTranslations("project");
  const tCredits = useTranslations("credits");
  const { billing, billingError, refreshBilling } = useAuthSession();
  const [cancelling, setCancelling] = React.useState(false);
  const [candidates, setCandidates] = React.useState<CuratedClipCandidate[]>(
    []
  );
  const [selectedIds, setSelectedIds] = React.useState<string[]>([]);
  const [confirming, setConfirming] = React.useState(false);
  const [selectionRejected, setSelectionRejected] = React.useState(false);
  const [planLoading, setPlanLoading] = React.useState(false);
  const [planError, setPlanError] = React.useState<string | null>(null);
  const [planReloadTick, setPlanReloadTick] = React.useState(0);

  const isReviewPause = job.status === "awaiting_selection";
  const resolution = job.job_config?.output_resolution;
  const quote =
    billing && resolution
      ? quoteClipSelection(billing, resolution, selectedIds.length)
      : null;
  const cannotAffordSelection = quote?.canAfford === false;
  const confirmDisabled =
    planLoading ||
    confirming ||
    cancelling ||
    selectedIds.length === 0 ||
    !quote?.canAfford;

  const tRef = React.useRef(t);
  React.useEffect(() => {
    tRef.current = t;
  }, [t]);

  React.useEffect(() => {
    if (!isReviewPause) return;
    let cancelled = false;
    const controller = new AbortController();

    Promise.resolve().then(() => {
      if (!cancelled) {
        setPlanLoading(true);
        setPlanError(null);
      }
    });

    clipperApi
      .getArtifactJson<ClipsPlanArtifact>(job.job_id, "03_clips_plan.json", {
        signal: controller.signal,
      })
      .then((plan) => {
        if (cancelled) return;
        const list = Array.isArray(plan?.clips) ? plan.clips : [];
        setCandidates(list);
        setSelectedIds(list.map((c) => c.clip_id));
        setPlanError(null);
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return;
        setCandidates([]);
        setSelectedIds([]);
        setPlanError(
          err instanceof ClipperApiError
            ? err.detail
            : tRef.current("planLoadError")
        );
      })
      .finally(() => {
        if (!cancelled) {
          setPlanLoading(false);
        }
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [isReviewPause, job.job_id, planReloadTick]);

  function handleRetryPlanLoad() {
    setPlanError(null);
    setPlanLoading(true);
    setPlanReloadTick((n) => n + 1);
  }

  const completedCount = job.blocks.filter(
    (b) => b.status === "completed"
  ).length;
  const totalCount = ORDERED_STAGE_KEYS.length;
  const pct = isReviewPause
    ? 55
    : job.status === "queued"
      ? 5
      : Math.min(
          96,
          Math.max(8, Math.round((completedCount / totalCount) * 100))
        );

  async function handleCancel() {
    setCancelling(true);
    try {
      const updated = await clipperApi.cancelJob(job.job_id);
      onJobUpdated(updated);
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
      setCancelling(false);
    }
  }

  async function handleConfirmSelection() {
    if (confirmDisabled) return;
    setSelectionRejected(false);
    setConfirming(true);
    try {
      const updated = await clipperApi.selectClips(job.job_id, selectedIds);
      onJobUpdated(updated);
    } catch (err) {
      if (err instanceof InsufficientCreditsError) {
        setSelectionRejected(true);
      } else {
        toast.error(
          err instanceof ClipperApiError ? err.detail : t("failedTitle")
        );
      }
    } finally {
      refreshBilling();
      setConfirming(false);
    }
  }

  if (isReviewPause) {
    return (
      <div className="studio-surface space-y-8 p-6 sm:p-8">
        <div className="space-y-2">
          <div className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider text-primary uppercase">
            <Sparkles className="size-3.5" />
            <span>{t("statusAwaitingSelection")}</span>
          </div>
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
            {job.title || job.source_uri}
          </h2>
          <p className="text-[15px] text-muted-foreground">
            {t("selectionHint")}
          </p>
        </div>

        {planLoading ? (
          <div className="flex items-center justify-center gap-2.5 py-10 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin text-primary" />
            <span>{t("loadingMoments")}</span>
          </div>
        ) : planError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-destructive/30 bg-destructive/10 px-4 py-3.5 text-sm text-destructive"
          >
            <span className="flex items-center gap-2">
              <AlertCircle className="size-4 shrink-0" />
              <span>{planError}</span>
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleRetryPlanLoad}
              className="h-9 rounded-full border-destructive/30 bg-background/80 px-4 text-xs font-semibold text-foreground hover:border-destructive/60"
            >
              <RefreshCw className="size-3.5" />
              <span>{t("retryLoad")}</span>
            </Button>
          </div>
        ) : candidates.length === 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-border/80 bg-background/60 px-4 py-3.5 text-sm text-muted-foreground">
            <span>{t("planEmptyError")}</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleRetryPlanLoad}
              className="h-9 rounded-full border-border/80 px-4 text-xs font-semibold text-foreground"
            >
              <RefreshCw className="size-3.5" />
              <span>{t("retryLoad")}</span>
            </Button>
          </div>
        ) : (
          <div className="space-y-3">
            {candidates.map((cand) => {
              const checked = selectedIds.includes(cand.clip_id);
              return (
                <button
                  key={cand.clip_id}
                  type="button"
                  aria-pressed={checked}
                  disabled={confirming}
                  onClick={() => {
                    setSelectionRejected(false);
                    setSelectedIds((prev) =>
                      prev.includes(cand.clip_id)
                        ? prev.filter((id) => id !== cand.clip_id)
                        : [...prev, cand.clip_id]
                    );
                  }}
                  className={cn(
                    "flex w-full items-start justify-between gap-4 rounded-xl border p-4 text-left transition-all",
                    checked
                      ? "border-primary bg-accent/60 shadow-[0_0_18px_-6px_rgba(59,130,246,0.45)]"
                      : "border-primary/20 bg-background/60 hover:border-primary/45"
                  )}
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-2.5">
                      <span className="font-semibold text-foreground">
                        {cand.title}
                      </span>
                      <span className="font-tabular text-xs font-semibold text-primary">
                        {cand.virality_score}
                      </span>
                    </div>
                    <p className="text-sm text-muted-foreground">{cand.hook}</p>
                  </div>

                  <span
                    className={cn(
                      "mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border",
                      checked
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-primary/30 bg-background"
                    )}
                  >
                    {checked && <Check className="size-3.5" />}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        <div className="space-y-3">
          {(cannotAffordSelection || selectionRejected) && (
            <p role="status" className="text-sm text-destructive">
              {tCredits("insufficient")}{" "}
              <Link
                href="/billing"
                className="font-medium underline underline-offset-2"
              >
                {tCredits("viewBilling")}
              </Link>
            </p>
          )}
          {!quote && selectedIds.length > 0 && (
            <div className="flex flex-wrap items-center gap-3">
              <p role="status" className="text-sm text-muted-foreground">
                {t(
                  !resolution || billingError
                    ? "selectionCostError"
                    : "selectionCostLoading"
                )}
              </p>
              {billingError && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={refreshBilling}
                >
                  {t("retryLoad")}
                </Button>
              )}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="button"
              size="lg"
              disabled={confirmDisabled}
              onClick={() => void handleConfirmSelection()}
              className="cta-pill h-11 px-7 font-semibold hover:bg-[var(--primary-hover)]"
            >
              {confirming && <Loader2 className="size-4 animate-spin" />}
              <span>
                {quote && selectedIds.length > 0
                  ? t("confirmSelectionWithCost", {
                      count: selectedIds.length,
                      credits: quote.cost,
                    })
                  : t("confirmSelection")}
              </span>
            </Button>
            <Button
              type="button"
              variant="outline"
              size="lg"
              disabled={cancelling || confirming}
              onClick={() => void handleCancel()}
              className="h-11 rounded-full border-border/80 px-5 font-medium"
            >
              {t("cancelAction")}
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: "easeOut" }}
      className="studio-surface relative space-y-8 overflow-hidden p-6 sm:p-8"
    >
      <BorderBeam
        size={180}
        duration={5}
        borderWidth={2}
        colorFrom="#3B82F6"
        colorTo="#93C5FD"
      />
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2">
          <div className="inline-flex items-center gap-2 text-xs font-semibold tracking-wider uppercase">
            <Loader2 className="size-3.5 animate-spin text-primary" />
            <TextShimmer
              as="span"
              duration={2}
              className="font-semibold [--base-color:#3b82f6] [--base-gradient-color:#93c5fd] dark:[--base-color:#60a5fa] dark:[--base-gradient-color:#ffffff]"
            >
              {job.status === "queued"
                ? job.queue_position
                  ? t("statusQueued", { pos: job.queue_position })
                  : t("statusQueuedNoPos")
                : t("statusProcessing")}
            </TextShimmer>
          </div>
          <h2 className="font-heading text-2xl font-bold tracking-[-0.02em] text-foreground">
            {job.title || job.source_uri}
          </h2>
        </div>

        <span className="font-tabular text-2xl font-bold text-primary">
          {pct}%
        </span>
      </div>

      {/* Smooth Glowing Azure Progress Line */}
      <div className="h-2 w-full overflow-hidden rounded-full bg-border">
        <motion.div
          className="h-full rounded-full bg-primary shadow-[0_0_16px_rgba(59,130,246,0.8)]"
          initial={{ width: "6%" }}
          animate={{ width: `${pct}%` }}
          transition={{ duration: 0.4, ease: "easeOut" }}
        />
      </div>

      {/* Creator-friendly stage list */}
      <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3">
        {ORDERED_STAGE_KEYS.map((key) => {
          const block = job.blocks.find((b) => b.block_name === key);
          const status = block?.status ?? "pending";
          return (
            <div
              key={key}
              className="flex items-center gap-3 border-t border-border/70 pt-3"
            >
              <span
                className={cn(
                  "flex size-5 shrink-0 items-center justify-center rounded-full text-xs",
                  status === "completed"
                    ? "bg-primary text-primary-foreground"
                    : status === "running"
                      ? "bg-accent text-primary"
                      : "bg-muted text-muted-foreground"
                )}
              >
                {status === "completed" ? (
                  <Check className="size-3" />
                ) : status === "running" ? (
                  <Loader2 className="size-3 animate-spin" />
                ) : (
                  <span className="size-1.5 rounded-full bg-current" />
                )}
              </span>
              <span
                className={cn(
                  "text-sm",
                  status === "completed" || status === "running"
                    ? "font-medium text-foreground"
                    : "text-muted-foreground"
                )}
              >
                {t(`stages.${key}`)}
              </span>
            </div>
          );
        })}
      </div>

      <div>
        <Button
          type="button"
          variant="outline"
          disabled={cancelling}
          onClick={() => void handleCancel()}
          className="h-10 rounded-full border-border/80 px-5 text-sm font-medium"
        >
          <X className="size-4" />
          <span>{t("cancelAction")}</span>
        </Button>
      </div>
    </motion.div>
  );
}
