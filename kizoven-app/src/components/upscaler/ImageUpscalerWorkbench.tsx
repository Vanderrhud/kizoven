/* eslint-disable @next/next/no-img-element */
"use client";

import * as React from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  BookmarkCheck,
  Check,
  Download,
  FolderOpen,
  ImagePlus,
  Loader2,
  Maximize2,
  Minimize2,
  MoveHorizontal,
  RefreshCw,
  Sparkles,
  Upload,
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
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ImageComparison,
  ImageComparisonImage,
  ImageComparisonSlider,
} from "@/components/ui/image-comparison";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  createStudioSampleImage,
  enhanceImageLocally,
  loadRemoteImageAsSource,
  readFileAsSourceImage,
  type EnhancedImageResult,
  type LoadedSourceImage,
} from "@/lib/canvas-upscaler";
import { clipperApi, resolveArtifactUrl } from "@/lib/clipper-api";
import {
  getSavedUpscaledAssetsServerSnapshot,
  loadSavedUpscaledAssets,
  saveUpscaledAsset,
  subscribeUpscaledAssets,
  type SavedUpscaledAsset,
  type UpscaleFormat,
  type UpscalePreset,
  type UpscaleScale,
} from "@/lib/upscaler-store";
import { cn } from "@/lib/utils";

interface AssetPickerPoster {
  id: string;
  title: string;
  projectTitle: string;
  posterUrl: string;
}

const MAX_FILE_BYTES = 15 * 1024 * 1024;
const ACCEPTED_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "—";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ImageUpscalerWorkbench() {
  const { user } = useAuthSession();
  const userId = user?.user_id;
  return <ImageUpscalerWorkspace key={userId} userId={userId} />;
}

function ImageUpscalerWorkspace({ userId }: { userId?: string }) {
  const t = useTranslations("upscaler");
  const searchParams = useSearchParams();

  const fileInputRef = React.useRef<HTMLInputElement | null>(null);

  const [source, setSource] = React.useState<LoadedSourceImage | null>(null);
  const [result, setResult] = React.useState<EnhancedImageResult | null>(null);
  const [resultSettingsKey, setResultSettingsKey] = React.useState<string>("");

  const [scale, setScale] = React.useState<UpscaleScale>(2);
  const [preset, setPreset] = React.useState<UpscalePreset>("balanced");
  const [format, setFormat] = React.useState<UpscaleFormat>("png");
  const [zoomed, setZoomed] = React.useState(false);

  const [isDraggingFile, setIsDraggingFile] = React.useState(false);
  const [enhancing, setEnhancing] = React.useState(false);
  const [savedCurrent, setSavedCurrent] = React.useState(false);

  const savedHistory = React.useSyncExternalStore(
    subscribeUpscaledAssets,
    () => loadSavedUpscaledAssets(userId),
    getSavedUpscaledAssetsServerSnapshot
  );
  const [sessionHistory, setSessionHistory] = React.useState<
    SavedUpscaledAsset[]
  >([]);
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [pickerLoading, setPickerLoading] = React.useState(false);
  const [clipPosters, setClipPosters] = React.useState<AssetPickerPoster[]>([]);

  const history = React.useMemo(() => {
    const seen = new Set<string>();
    const combined: SavedUpscaledAsset[] = [];
    for (const item of [...sessionHistory, ...savedHistory]) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      combined.push(item);
    }
    return combined.slice(0, 8);
  }, [sessionHistory, savedHistory]);

  // Optional handoff from /assets ("Enhance frame")
  React.useEffect(() => {
    const srcParam = searchParams.get("src");
    const nameParam = searchParams.get("name") || "clip-frame.jpg";
    if (!srcParam) return;

    let cancelled = false;
    void (async () => {
      try {
        const loaded = await loadRemoteImageAsSource(srcParam, nameParam);
        if (!cancelled) {
          setSource(loaded);
          setResult(null);
          setSavedCurrent(false);
          setZoomed(false);
        }
      } catch {
        if (!cancelled) {
          toast.error(t("processError"));
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [searchParams, t]);

  const currentSettingsKey = `${source?.name ?? ""}|${source?.width ?? 0}|${scale}|${preset}|${format}`;
  const isResultStale =
    result !== null && resultSettingsKey !== currentSettingsKey;

  const targetDims = React.useMemo(() => {
    if (!source) return null;
    const rawW = Math.round(source.width * scale);
    const rawH = Math.round(source.height * scale);
    const longest = Math.max(rawW, rawH);
    if (longest <= 2560) return { width: rawW, height: rawH };
    const ratio = 2560 / longest;
    return {
      width: Math.max(1, Math.round(rawW * ratio)),
      height: Math.max(1, Math.round(rawH * ratio)),
    };
  }, [source, scale]);

  async function handleFileSelect(file: File | undefined | null) {
    if (!file) return;
    if (!ACCEPTED_TYPES.has(file.type) || file.size > MAX_FILE_BYTES) {
      toast.error(t("invalidFileError"));
      return;
    }
    try {
      const loaded = await readFileAsSourceImage(file);
      setSource(loaded);
      setResult(null);
      setSavedCurrent(false);
      setZoomed(false);
    } catch {
      toast.error(t("processError"));
    }
  }

  function handleDrop(ev: React.DragEvent<HTMLDivElement>) {
    ev.preventDefault();
    setIsDraggingFile(false);
    const dropped = ev.dataTransfer.files?.[0];
    void handleFileSelect(dropped);
  }

  async function handleRunEnhance(overrideSource?: LoadedSourceImage) {
    const activeSource = overrideSource ?? source;
    if (!activeSource) return;

    setEnhancing(true);
    setSavedCurrent(false);
    try {
      // Allow UI paint before running synchronous canvas sharpening
      await new Promise((resolve) => window.setTimeout(resolve, 40));
      const enhanced = await enhanceImageLocally(
        activeSource,
        scale,
        preset,
        format
      );
      setResult(enhanced);
      setResultSettingsKey(
        `${activeSource.name}|${activeSource.width}|${scale}|${preset}|${format}`
      );

      const entry: SavedUpscaledAsset = {
        id: `upscale_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        name: activeSource.name,
        originalDataUrl: activeSource.dataUrl,
        enhancedDataUrl: enhanced.enhancedDataUrl,
        originalWidth: enhanced.originalWidth,
        originalHeight: enhanced.originalHeight,
        outputWidth: enhanced.outputWidth,
        outputHeight: enhanced.outputHeight,
        scale,
        preset,
        format,
        fileSizeBytes: enhanced.fileSizeBytes,
        createdAt: new Date().toISOString(),
      };
      setSessionHistory((prev) => [entry, ...prev.slice(0, 7)]);
      toast.success(t("enhancedToast", { scale }));
    } catch {
      toast.error(t("processError"));
    } finally {
      setEnhancing(false);
    }
  }

  async function handleLoadSample(variant: "portrait" | "scene") {
    const sample = createStudioSampleImage(variant);
    setSource(sample);
    setResult(null);
    setSavedCurrent(false);
    setZoomed(false);
    setPickerOpen(false);
    await handleRunEnhance(sample);
  }

  async function openAssetsPicker() {
    setPickerOpen(true);
    setPickerLoading(true);
    try {
      const res = await clipperApi.listJobs();
      const posters: AssetPickerPoster[] = [];
      for (const job of res.jobs ?? []) {
        const projectTitle = job.title?.trim() || "Video Project";
        for (const clip of job.clips ?? []) {
          if (!clip.poster_key) continue;
          posters.push({
            id: `${job.job_id}-${clip.clip_id}`,
            title: clip.title,
            projectTitle,
            posterUrl: resolveArtifactUrl(job.job_id, clip.poster_key, ""),
          });
        }
      }
      setClipPosters(posters);
    } catch {
      setClipPosters([]);
    } finally {
      setPickerLoading(false);
    }
  }

  async function handlePickPoster(poster: AssetPickerPoster) {
    setPickerOpen(false);
    try {
      const loaded = await loadRemoteImageAsSource(
        poster.posterUrl,
        `${poster.title.slice(0, 32).replace(/[^a-z0-9-_]+/gi, "-") || "clip-frame"}.jpg`
      );
      setSource(loaded);
      setResult(null);
      setSavedCurrent(false);
      setZoomed(false);
    } catch {
      toast.error(t("processError"));
    }
  }

  function handleSaveToAssets() {
    if (!userId || !source || !result) return;
    const entry: SavedUpscaledAsset = {
      id: `upscale_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      name: source.name,
      originalDataUrl: source.dataUrl,
      enhancedDataUrl: result.enhancedDataUrl,
      originalWidth: result.originalWidth,
      originalHeight: result.originalHeight,
      outputWidth: result.outputWidth,
      outputHeight: result.outputHeight,
      scale,
      preset,
      format,
      fileSizeBytes: result.fileSizeBytes,
      createdAt: new Date().toISOString(),
    };
    saveUpscaledAsset(entry, userId);
    setSavedCurrent(true);
    toast.success(t("savedToast"));
  }

  function handleSelectHistoryItem(item: SavedUpscaledAsset) {
    const restoredSource: LoadedSourceImage = {
      name: item.name,
      dataUrl: item.originalDataUrl,
      width: item.originalWidth,
      height: item.originalHeight,
    };
    setSource(restoredSource);
    setScale(item.scale);
    setPreset(item.preset);
    setFormat(item.format);
    setResult({
      enhancedDataUrl: item.enhancedDataUrl,
      originalWidth: item.originalWidth,
      originalHeight: item.originalHeight,
      outputWidth: item.outputWidth,
      outputHeight: item.outputHeight,
      fileSizeBytes: item.fileSizeBytes,
    });
    setResultSettingsKey(
      `${item.name}|${item.originalWidth}|${item.scale}|${item.preset}|${item.format}`
    );
    setZoomed(false);
  }

  const downloadFilename = source
    ? `kizoven-${scale}x-${source.name.replace(/\.[^.]+$/, "")}.${format}`
    : `kizoven-enhanced.${format}`;

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6 pb-12">
      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        className="hidden"
        onChange={(e) => {
          void handleFileSelect(e.target.files?.[0]);
          e.target.value = "";
        }}
      />

      {/* Studio Header */}
      <BlurFade delay={0.02} duration={0.35}>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-xs font-semibold tracking-wider text-primary uppercase">
                {t("eyebrow")}
              </p>
              <Badge
                variant="outline"
                className="rounded-full border-primary/30 bg-accent text-[11px] font-medium text-accent-foreground"
              >
                {t("previewModeBadge")}
              </Badge>
            </div>
            <h1 className="font-heading text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              {t("heading")}
            </h1>
            <p className="max-w-xl text-sm text-muted-foreground">
              {t("body")}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => void openAssetsPicker()}
              className="rounded-full"
            >
              <FolderOpen className="size-4 text-primary" />
              {t("pickFromAssets")}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => fileInputRef.current?.click()}
              className="rounded-full"
            >
              <Upload className="size-4" />
              {source ? t("replaceImage") : t("chooseFile")}
            </Button>
          </div>
        </div>
      </BlurFade>

      {/* Main 2-Column Workbench */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_340px]">
        {/* Left: Seamless Comparison Stage */}
        <section
          onDragOver={(e) => {
            e.preventDefault();
            setIsDraggingFile(true);
          }}
          onDragLeave={() => setIsDraggingFile(false)}
          onDrop={handleDrop}
          className={cn(
            "studio-stage relative flex min-h-[420px] flex-col overflow-hidden bg-slate-950 text-slate-100 sm:min-h-[520px]",
            isDraggingFile &&
              "ring-2 ring-primary ring-offset-2 ring-offset-background"
          )}
        >
          {!source ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-6 px-6 py-12 text-center">
              <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/15 text-primary ring-1 ring-primary/30">
                <ImagePlus className="size-8" />
              </div>
              <div className="space-y-1.5">
                <h2 className="font-heading text-xl font-semibold text-white">
                  {t("dropTitle")}
                </h2>
                <p className="text-sm text-slate-400">{t("dropSubtitle")}</p>
              </div>
              <div className="flex flex-wrap items-center justify-center gap-3">
                <Button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className="cta-pill bg-primary text-white hover:bg-primary-hover"
                >
                  <Upload className="size-4" />
                  {t("chooseFile")}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => void openAssetsPicker()}
                  className="rounded-full border-slate-700 bg-slate-900 text-slate-100 hover:bg-slate-800 hover:text-white"
                >
                  <FolderOpen className="size-4 text-primary" />
                  {t("pickFromAssets")}
                </Button>
              </div>
              <div className="flex flex-wrap items-center justify-center gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => void handleLoadSample("portrait")}
                  className="rounded-full border border-slate-800 bg-slate-900/90 px-3.5 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-primary/50 hover:text-white"
                >
                  {t("trySamplePortrait")}
                </button>
                <button
                  type="button"
                  onClick={() => void handleLoadSample("scene")}
                  className="rounded-full border border-slate-800 bg-slate-900/90 px-3.5 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-primary/50 hover:text-white"
                >
                  {t("trySampleScene")}
                </button>
              </div>
            </div>
          ) : (
            <>
              {/* Stage Top HUD */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-slate-900/80 px-4 py-2.5 text-xs">
                <div className="flex min-w-0 items-center gap-2.5">
                  <span className="max-w-[180px] truncate font-medium text-white sm:max-w-[260px]">
                    {source.name}
                  </span>
                  <span className="font-tabular rounded-full bg-white/10 px-2.5 py-0.5 text-[11px] text-slate-200">
                    {source.width}×{source.height}
                    {targetDims
                      ? ` → ${targetDims.width}×${targetDims.height}`
                      : ""}
                  </span>
                </div>

                <div className="flex items-center gap-2">
                  {result && (
                    <button
                      type="button"
                      onClick={() => setZoomed((z) => !z)}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition-colors",
                        zoomed
                          ? "bg-primary text-white"
                          : "bg-white/10 text-slate-200 hover:bg-white/20"
                      )}
                    >
                      {zoomed ? (
                        <Minimize2 className="size-3.5" />
                      ) : (
                        <Maximize2 className="size-3.5" />
                      )}
                      {zoomed ? t("zoomExit") : t("zoomToggle")}
                    </button>
                  )}
                </div>
              </div>

              {/* Main Visual Canvas */}
              <div className="relative flex flex-1 items-center justify-center overflow-hidden p-3 sm:p-5">
                {result ? (
                  zoomed ? (
                    <div className="grid h-[420px] w-full grid-cols-1 gap-3 overflow-auto sm:grid-cols-2">
                      <div className="relative overflow-auto rounded-xl border border-white/10 bg-black/50 p-2">
                        <span className="sticky top-2 left-2 z-10 inline-block rounded-full bg-black/75 px-2.5 py-0.5 text-[11px] font-medium text-slate-200">
                          {t("beforeLabel")} ({source.width}×{source.height})
                        </span>
                        <img
                          src={source.dataUrl}
                          alt={t("beforeLabel")}
                          style={{
                            width: `${result.outputWidth}px`,
                            maxWidth: "none",
                          }}
                          className="mt-2 rounded-md"
                        />
                      </div>
                      <div className="relative overflow-auto rounded-xl border border-primary/40 bg-black/50 p-2">
                        <span className="sticky top-2 left-2 z-10 inline-block rounded-full bg-primary px-2.5 py-0.5 text-[11px] font-semibold text-white">
                          {t("afterLabel", { scale })} ({result.outputWidth}×
                          {result.outputHeight})
                        </span>
                        <img
                          src={result.enhancedDataUrl}
                          alt={t("afterLabel", { scale })}
                          style={{
                            width: `${result.outputWidth}px`,
                            maxWidth: "none",
                          }}
                          className="mt-2 rounded-md"
                        />
                      </div>
                    </div>
                  ) : (
                    <div className="relative flex h-[380px] w-full items-center justify-center sm:h-[460px]">
                      <ImageComparison className="h-full w-full rounded-xl bg-black/40">
                        {/* Motion-Primitives position="right" reveals left half (Before); position="left" reveals right half (After) */}
                        <ImageComparisonImage
                          src={source.dataUrl}
                          alt={t("beforeLabel")}
                          position="right"
                          className="object-contain"
                        />
                        <ImageComparisonImage
                          src={result.enhancedDataUrl}
                          alt={t("afterLabel", { scale })}
                          position="left"
                          className="object-contain"
                        />
                        <ImageComparisonSlider className="w-0.5 bg-primary shadow-[0_0_16px_rgba(59,130,246,0.9)]">
                          <div className="absolute top-1/2 left-1/2 flex size-9 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-primary text-white shadow-lg">
                            <MoveHorizontal className="size-4" />
                          </div>
                        </ImageComparisonSlider>
                      </ImageComparison>

                      <span className="pointer-events-none absolute top-3 left-3 rounded-full bg-black/70 px-2.5 py-1 text-[11px] font-medium text-slate-200 backdrop-blur-sm">
                        {t("beforeLabel")}
                      </span>
                      <span className="pointer-events-none absolute top-3 right-3 rounded-full bg-primary/90 px-2.5 py-1 text-[11px] font-semibold text-white backdrop-blur-sm">
                        {t("afterLabel", { scale })}
                      </span>
                    </div>
                  )
                ) : (
                  <div className="relative flex h-[380px] w-full items-center justify-center sm:h-[460px]">
                    <img
                      src={source.dataUrl}
                      alt={source.name}
                      className="max-h-full max-w-full rounded-xl object-contain"
                    />
                    {enhancing && (
                      <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 rounded-xl bg-slate-950/65 backdrop-blur-[2px]">
                        <Loader2 className="size-8 animate-spin text-primary" />
                        <span className="text-sm font-medium text-white">
                          {t("enhancingAction")}
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Stage Footer Hint */}
              <div className="flex items-center justify-between border-t border-white/10 bg-slate-900/70 px-4 py-2 text-[11px] text-slate-400">
                <span>{result ? t("sliderHint") : t("dropSubtitle")}</span>
                {result && (
                  <span className="font-tabular text-slate-300">
                    {formatBytes(result.fileSizeBytes)}
                  </span>
                )}
              </div>
            </>
          )}
        </section>

        {/* Right: Studio Controls Rail */}
        <aside className="studio-surface flex flex-col gap-5 p-5">
          {/* Scale Selector */}
          <div className="space-y-2.5">
            <label className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              {t("scaleTitle")}
            </label>
            <div className="grid grid-cols-2 gap-2.5">
              {(
                [
                  {
                    value: 2 as UpscaleScale,
                    title: t("scale2xTitle"),
                    note: t("scale2xNote"),
                  },
                  {
                    value: 4 as UpscaleScale,
                    title: t("scale4xTitle"),
                    note: t("scale4xNote"),
                  },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setScale(opt.value)}
                  className={cn(
                    "flex flex-col items-start gap-1 rounded-xl border p-3 text-left transition-all",
                    scale === opt.value
                      ? "border-primary bg-accent/80 ring-1 ring-primary/30"
                      : "border-border bg-background/60 hover:border-primary/40"
                  )}
                >
                  <span className="font-heading text-base font-bold text-foreground">
                    {opt.title}
                  </span>
                  <span className="text-[11px] leading-snug text-muted-foreground">
                    {opt.note}
                  </span>
                </button>
              ))}
            </div>
          </div>

          {/* Target Resolution Preview */}
          {source && targetDims && (
            <div className="flex items-center justify-between rounded-xl bg-muted/60 px-3.5 py-2.5 text-xs">
              <span className="text-muted-foreground">
                {t("dimensionsLabel")}
              </span>
              <span className="font-tabular font-semibold text-foreground">
                {targetDims.width} × {targetDims.height} px
              </span>
            </div>
          )}

          {/* Enhancement Preset */}
          <div className="space-y-2">
            <label className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              {t("presetTitle")}
            </label>
            <div className="flex flex-col gap-1.5">
              {(
                [
                  { id: "balanced", label: t("presetBalanced") },
                  { id: "portrait", label: t("presetPortrait") },
                  { id: "crisp", label: t("presetCrisp") },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setPreset(item.id)}
                  className={cn(
                    "flex items-center justify-between rounded-xl border px-3.5 py-2.5 text-sm font-medium transition-colors",
                    preset === item.id
                      ? "border-primary bg-accent text-accent-foreground"
                      : "border-border bg-background/60 text-foreground hover:border-primary/35"
                  )}
                >
                  <span>{item.label}</span>
                  {preset === item.id && (
                    <Check className="size-4 text-primary" />
                  )}
                </button>
              ))}
            </div>
          </div>

          {/* Output Format */}
          <div className="space-y-2">
            <label className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              {t("formatTitle")}
            </label>
            <div className="grid grid-cols-3 gap-2">
              {(["png", "webp", "jpeg"] as const).map((fmt) => (
                <button
                  key={fmt}
                  type="button"
                  onClick={() => setFormat(fmt)}
                  className={cn(
                    "font-tabular rounded-xl border py-2 text-xs font-semibold uppercase transition-colors",
                    format === fmt
                      ? "border-primary bg-accent text-accent-foreground"
                      : "border-border bg-background/60 text-muted-foreground hover:text-foreground"
                  )}
                >
                  {fmt}
                </button>
              ))}
            </div>
          </div>

          {/* Honest Preview-Mode Credit Note */}
          <div className="rounded-xl border border-primary/20 bg-accent/50 p-3.5 text-xs">
            <p className="font-semibold text-foreground">
              {t("creditNoticeTitle")}
            </p>
            <p className="mt-1 leading-relaxed text-muted-foreground">
              {t("creditNoticeBody")}
            </p>
          </div>

          {/* Primary Enhance & Export Actions */}
          <div className="mt-auto flex flex-col gap-2.5 pt-1">
            <Button
              type="button"
              disabled={!source || enhancing}
              onClick={() => void handleRunEnhance()}
              className="cta-pill h-11 w-full bg-primary text-sm font-semibold text-primary-foreground hover:bg-primary-hover"
            >
              {enhancing ? (
                <>
                  <Loader2 className="size-4 animate-spin" />
                  {t("enhancingAction")}
                </>
              ) : isResultStale ? (
                <>
                  <RefreshCw className="size-4" />
                  {t("reEnhanceAction", { scale })}
                </>
              ) : (
                <>
                  <Sparkles className="size-4" />
                  {t("enhanceAction")}
                </>
              )}
            </Button>

            {result && (
              <div className="grid grid-cols-2 gap-2">
                <Button
                  render={
                    <a
                      href={result.enhancedDataUrl}
                      download={downloadFilename}
                    />
                  }
                  variant="outline"
                  className="rounded-full"
                >
                  <Download className="size-4" />
                  {t("downloadAction", { format: format.toUpperCase() })}
                </Button>

                <Button
                  type="button"
                  variant="outline"
                  disabled={!userId || savedCurrent}
                  onClick={handleSaveToAssets}
                  className="rounded-full"
                >
                  <BookmarkCheck className="size-4 text-primary" />
                  {savedCurrent
                    ? t("savedToAssetsLabel")
                    : t("saveToAssetsAction")}
                </Button>
              </div>
            )}
          </div>
        </aside>
      </div>

      {/* Bottom Session History Strip */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-heading text-base font-semibold text-foreground">
            {t("historyHeading")}
          </h2>
          {history.length > 0 && (
            <Link
              href="/assets"
              className="text-xs font-medium text-primary hover:underline"
            >
              View in Assets
            </Link>
          )}
        </div>

        {history.length === 0 ? (
          <p className="rounded-2xl border border-dashed border-border px-4 py-6 text-center text-xs text-muted-foreground">
            {t("historyEmpty")}
          </p>
        ) : (
          <div className="flex gap-3 overflow-x-auto pb-2">
            {history.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => handleSelectHistoryItem(item)}
                className="group flex w-44 shrink-0 flex-col overflow-hidden rounded-xl border border-border bg-card text-left transition-colors hover:border-primary/45"
              >
                <div className="relative aspect-[16/10] w-full overflow-hidden bg-slate-950">
                  <img
                    src={item.enhancedDataUrl}
                    alt={item.name}
                    className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-105"
                  />
                  <span className="font-tabular absolute top-1.5 left-1.5 rounded-full bg-primary px-2 py-0.5 text-[10px] font-semibold text-white">
                    {item.scale}x
                  </span>
                </div>
                <div className="p-2.5">
                  <p className="truncate text-xs font-medium text-foreground">
                    {item.name}
                  </p>
                  <p className="font-tabular text-[11px] text-muted-foreground">
                    {item.outputWidth}×{item.outputHeight}
                  </p>
                </div>
              </button>
            ))}
          </div>
        )}
      </section>

      {/* Pick from Assets Dialog */}
      <Dialog open={pickerOpen} onOpenChange={setPickerOpen}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle className="font-heading">
              {t("assetsPickerTitle")}
            </DialogTitle>
            <DialogDescription>{t("assetsPickerSubtitle")}</DialogDescription>
          </DialogHeader>

          <Tabs defaultValue="clips" className="w-full">
            <TabsList className="w-full">
              <TabsTrigger value="clips" className="flex-1">
                {t("assetsPickerClipTab")}
              </TabsTrigger>
              <TabsTrigger value="samples" className="flex-1">
                {t("assetsPickerSamplesTab")}
              </TabsTrigger>
            </TabsList>

            <TabsContent value="clips" className="mt-4">
              {pickerLoading ? (
                <div className="flex items-center justify-center py-10">
                  <Loader2 className="size-5 animate-spin text-primary" />
                </div>
              ) : clipPosters.length === 0 ? (
                <p className="py-8 text-center text-sm text-muted-foreground">
                  {t("assetsPickerEmpty")}
                </p>
              ) : (
                <div className="grid max-h-[50vh] grid-cols-2 gap-3 overflow-y-auto pr-1 sm:grid-cols-3">
                  {clipPosters.map((poster) => (
                    <button
                      key={poster.id}
                      type="button"
                      onClick={() => void handlePickPoster(poster)}
                      className="group flex flex-col overflow-hidden rounded-xl border border-border bg-card text-left transition-colors hover:border-primary"
                    >
                      <div className="aspect-[9/12] w-full overflow-hidden bg-slate-950">
                        <img
                          src={poster.posterUrl}
                          alt={poster.title}
                          crossOrigin="use-credentials"
                          className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-105"
                        />
                      </div>
                      <div className="p-2">
                        <p className="truncate text-xs font-medium text-foreground">
                          {poster.title}
                        </p>
                        <p className="truncate text-[11px] text-muted-foreground">
                          {poster.projectTitle}
                        </p>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </TabsContent>

            <TabsContent value="samples" className="mt-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <button
                  type="button"
                  onClick={() => void handleLoadSample("portrait")}
                  className="flex flex-col gap-1.5 rounded-xl border border-border bg-muted/40 p-4 text-left transition-colors hover:border-primary"
                >
                  <span className="font-heading text-sm font-semibold text-foreground">
                    {t("trySamplePortrait")}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    480×320 soft studio portrait to test face & rim sharpness
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => void handleLoadSample("scene")}
                  className="flex flex-col gap-1.5 rounded-xl border border-border bg-muted/40 p-4 text-left transition-colors hover:border-primary"
                >
                  <span className="font-heading text-sm font-semibold text-foreground">
                    {t("trySampleScene")}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    480×320 architectural skyline with fine geometric edges
                  </span>
                </button>
              </div>
            </TabsContent>
          </Tabs>
        </DialogContent>
      </Dialog>
    </div>
  );
}
