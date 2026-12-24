"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Clock,
  Download,
  FileVideo,
  Link2,
  Loader2,
  Play,
  RotateCcw,
  Scissors,
  SlidersHorizontal,
  Sparkles,
  Upload,
  X,
  XCircle,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { DisplayPanel } from "@/components/ui/display-panel";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { clipperApi } from "@/lib/clipper-api";
import { translateErrorCode } from "@/lib/error-messages";
import { cn } from "@/lib/utils";
import type {
  AnglePreset,
  FramingMode,
  OutputResolution,
  ProbeResponse,
  ProcessMode,
  SubtitlePreset,
} from "@/types/clipper";

type PilotViewState = "idle" | "analyzing" | "review" | "exporting";

interface DemoDraftMoment {
  id: string;
  title: string;
  hook: string;
  reason: string;
  durationSec: number;
  score: number;
  isPeak: boolean;
}

const PILOT_DRAFT_MOMENTS: DemoDraftMoment[] = [
  {
    id: "clip_01",
    title: "Why Short Hooks Decide 80% of Viewer Retention",
    hook: "Most creators lose half their audience before second three...",
    reason: "High contrast thesis + clear 3-step visual breakdown.",
    durationSec: 38,
    score: 94,
    isPeak: true,
  },
  {
    id: "clip_02",
    title: "Live Breakdown: Switching from Auto to Manual Review",
    hook: "Here is how you avoid paying for filler clips automatically...",
    reason: "Actionable workflow demonstration with strong pacing.",
    durationSec: 46,
    score: 89,
    isPeak: true,
  },
  {
    id: "clip_03",
    title: "Framing Mistakes in Two-Speaker Podcasts",
    hook: "If the camera cuts one beat late, the punchline disappears...",
    reason: "Relatable production tip with punchy ending.",
    durationSec: 31,
    score: 84,
    isPeak: false,
  },
  {
    id: "clip_04",
    title: "Subtitle Readability on Small Phone Screens",
    hook: "Three words per line beats a wall of captions every time.",
    durationSec: 27,
    reason: "Concise tactical rule with clean vocal emphasis.",
    score: 81,
    isPeak: false,
  },
];

function formatDuration(sec: number): string {
  const safe = Math.max(0, Math.floor(sec));
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function AutoClipperPilot() {
  const router = useRouter();
  const t = useTranslations("clipper");
  const tErrors = useTranslations("errors");
  const { billing } = useAuthSession();

  // Intake & config state
  const [sourceMode, setSourceMode] = React.useState<"url" | "upload">("url");
  const [urlInput, setUrlInput] = React.useState("");
  const [probing, setProbing] = React.useState(false);
  const [probeResult, setProbeResult] = React.useState<ProbeResponse | null>(
    null
  );
  const [probeError, setProbeError] = React.useState<string | null>(null);
  const probeAbortRef = React.useRef<AbortController | null>(null);

  const [selectedFile, setSelectedFile] = React.useState<File | null>(null);
  const fileInputRef = React.useRef<HTMLInputElement | null>(null);

  // Core config (Auto default, Review optional)
  const [processMode, setProcessMode] = React.useState<ProcessMode>("auto");
  const [subtitlePreset, setSubtitlePreset] =
    React.useState<SubtitlePreset>("viral_pop");
  const [advancedOpen, setAdvancedOpen] = React.useState(false);

  // 9 Advanced options (collapsed by default)
  const [anglePreset, setAnglePreset] =
    React.useState<AnglePreset>("auto_viral");
  const [framingMode, setFramingMode] =
    React.useState<FramingMode>("single_smart");
  const [outputResolution, setOutputResolution] =
    React.useState<OutputResolution>("720p");
  const [minClipSec, setMinClipSec] = React.useState(20);
  const [maxClipSec, setMaxClipSec] = React.useState(60);
  const [minClips, setMinClips] = React.useState("");
  const [maxClips, setMaxClips] = React.useState("");
  const [customBrief, setCustomBrief] = React.useState("");
  const [keyterms, setKeyterms] = React.useState("");

  const [submitting, setSubmitting] = React.useState(false);
  const [formError, setFormError] = React.useState<string | null>(null);

  // Pilot visual state switcher (allows inspecting real Engine 1 / Review / Engine 2 states cleanly)
  const [viewState, setViewState] = React.useState<PilotViewState>("idle");
  const [selectedDraftIds, setSelectedDraftIds] = React.useState<string[]>([
    "clip_01",
    "clip_02",
  ]);

  const analysisRate = billing?.rates.analysis_per_minute ?? null;
  const exportRate = billing?.rates.render_per_clip[outputResolution] ?? null;

  const estimatedAnalysisCredits =
    analysisRate !== null && probeResult?.duration_sec
      ? Math.ceil(probeResult.duration_sec / 60) * analysisRate
      : null;

  const selectedExportCost =
    exportRate !== null ? selectedDraftIds.length * exportRate : null;

  function toggleDraftSelection(id: string) {
    setSelectedDraftIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  }

  async function handleProbeUrl() {
    const trimmed = urlInput.trim();
    if (!trimmed) {
      setProbeError(tErrors("invalid_url"));
      return;
    }
    probeAbortRef.current?.abort();
    const controller = new AbortController();
    probeAbortRef.current = controller;
    setProbing(true);
    setProbeError(null);
    try {
      const data = await clipperApi.probeSource(
        { source_url: trimmed },
        { signal: controller.signal }
      );
      setProbeResult(data);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setProbeError(t("probeHint"));
      }
    } finally {
      setProbing(false);
    }
  }

  function handleCancelProbe() {
    probeAbortRef.current?.abort();
    setProbing(false);
  }

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0] ?? null;
    if (!file) return;
    const lower = file.name.toLowerCase();
    if (
      !lower.endsWith(".mp4") &&
      !lower.endsWith(".mov") &&
      !lower.endsWith(".webm")
    ) {
      setFormError(tErrors("unsupported_media"));
      return;
    }
    setFormError(null);
    setSelectedFile(file);
  }

  async function handleStartSubmit(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);

    if (sourceMode === "url" && !urlInput.trim()) {
      setFormError(tErrors("invalid_url"));
      return;
    }
    if (sourceMode === "upload" && !selectedFile) {
      setFormError(tErrors("unsupported_media"));
      return;
    }
    if (maxClipSec <= minClipSec) {
      setFormError(tErrors("duration_out_of_range"));
      return;
    }

    setSubmitting(true);
    try {
      const parsedKeyterms = keyterms
        .split(",")
        .map((k) => k.trim())
        .filter(Boolean);

      const created = await clipperApi.createJob({
        source_type:
          sourceMode === "upload"
            ? "uploaded_media"
            : urlInput.includes("youtu")
              ? "youtube_url"
              : "external_url",
        source_uri:
          sourceMode === "upload" ? selectedFile!.name : urlInput.trim(),
        title: probeResult?.title ?? selectedFile?.name ?? undefined,
        min_clip_sec: minClipSec,
        max_clip_sec: maxClipSec,
        job_config: {
          process_mode: processMode,
          min_clips: minClips ? Number(minClips) : 2,
          max_clips: maxClips ? Number(maxClips) : 6,
          min_clip_sec: minClipSec,
          max_clip_sec: maxClipSec,
          angle_preset: anglePreset,
          custom_brief: customBrief.trim(),
          keyterms: parsedKeyterms,
          framing_mode: framingMode,
          subtitle_preset: subtitlePreset,
          output_resolution: outputResolution,
        },
      });
      router.push(`/clipper/${created.job_id}`);
    } catch (err) {
      const code =
        typeof err === "object" && err !== null && "code" in err
          ? String((err as { code?: unknown }).code ?? "")
          : null;
      const msg = translateErrorCode(code, (k) => tErrors(k));
      setFormError(msg);
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  }

  const isIntakeFocus = viewState === "idle";

  return (
    <div className="space-y-6">
      {/* Page Title & Pilot State Switcher */}
      <div className="flex flex-col gap-4 border-b border-border pb-5 lg:flex-row lg:items-end lg:justify-between">
        <div className="space-y-1.5">
          <div className="flex items-center gap-2">
            <Badge variant="graphite">{t("eyebrow")}</Badge>
            <span className="font-mono-tabular text-[11px] font-medium text-muted-foreground">
              9:16 VERTICAL STUDIO
            </span>
          </div>
          <h1 className="font-display-wide text-[32px] leading-[38px] font-bold sm:text-[40px] sm:leading-[48px]">
            {t("title")}
          </h1>
          <p className="max-w-[62ch] text-[15px] leading-[22px] text-muted-foreground">
            {t("subtitle")}
          </p>
        </div>

        {/* Pilot P1 State Switcher (lets founder inspect all 4 workflow states immediately) */}
        <div className="flex flex-col gap-1.5">
          <span className="font-mono-tabular text-[10px] font-medium tracking-[0.06em] text-muted-foreground uppercase">
            {t("previewSwitchLabel")}
          </span>
          <div
            role="group"
            aria-label={t("previewSwitchLabel")}
            className="inline-flex flex-wrap items-center gap-1 rounded-[6px] border border-border bg-surface-2 p-1"
          >
            {(
              [
                { id: "idle", label: "INTAKE" },
                { id: "analyzing", label: "ENGINE 1" },
                { id: "review", label: "REVIEW" },
                { id: "exporting", label: "ENGINE 2" },
              ] as const
            ).map((tab) => {
              const active = viewState === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setViewState(tab.id)}
                  className={cn(
                    "font-control h-8 max-sm:min-h-10 cursor-pointer rounded-[4px] border px-2.5 text-[11px] font-bold transition-colors",
                    active
                      ? "border-border-selected bg-surface-1 text-foreground"
                      : "border-transparent text-muted-foreground hover:text-foreground"
                  )}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Main Split Workspace:
          - Intake state: 360px control column + flexible recessed obsidian display on >=1280px
          - Active monitor / review / export state: full-width monitor focus per cheatsheet! */}
      <div
        className={cn(
          "flex flex-col gap-6",
          isIntakeFocus && "xl:flex-row xl:items-start"
        )}
      >
        {/* Control Layer (Source + Configuration) — full 360px column in intake, collapsible summary once job starts */}
        {isIntakeFocus ? (
          <form
            onSubmit={handleStartSubmit}
            className="w-full space-y-5 rounded-[12px] border border-border bg-surface-1 p-4 sm:p-5 xl:w-[360px] xl:shrink-0"
          >
            {/* 01 Source Intake */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="font-tech-label text-[11px] font-bold text-muted-foreground">
                  {t("sourceSection")}
                </span>
                <span className="font-mono-tabular text-[11px] text-muted-foreground">
                  10S - 3H
                </span>
              </div>

              <Tabs
                value={sourceMode}
                onValueChange={(v) => {
                  if (v === "url" || v === "upload") setSourceMode(v);
                }}
              >
                <TabsList className="w-full">
                  <TabsTrigger value="url">
                    <Link2 className="size-3.5" strokeWidth={1.75} />
                    <span>{t("modeTabs.url")}</span>
                  </TabsTrigger>
                  <TabsTrigger value="upload">
                    <Upload className="size-3.5" strokeWidth={1.75} />
                    <span>{t("modeTabs.upload")}</span>
                  </TabsTrigger>
                </TabsList>

                <TabsContent value="url" className="space-y-2.5 pt-1">
                  <Label
                    htmlFor="clipper-url"
                    className="text-[12px] font-medium text-muted-foreground"
                  >
                    {t("urlLabel")}
                  </Label>
                  <div className="flex gap-2">
                    <Input
                      id="clipper-url"
                      type="url"
                      value={urlInput}
                      onChange={(e) => setUrlInput(e.target.value)}
                      placeholder={t("urlPlaceholder")}
                      aria-invalid={Boolean(probeError)}
                    />
                    {probing ? (
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={handleCancelProbe}
                      >
                        {t("cancelProbe")}
                      </Button>
                    ) : (
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => void handleProbeUrl()}
                      >
                        {t("probeAction")}
                      </Button>
                    )}
                  </div>
                  <p className="text-[12px] leading-[16px] text-muted-foreground">
                    {probeError ?? t("probeHint")}
                  </p>
                </TabsContent>

                <TabsContent value="upload" className="space-y-2.5 pt-1">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".mp4,.mov,.webm,video/mp4,video/quicktime,video/webm"
                    onChange={handleFileChange}
                    className="sr-only"
                  />
                  <div className="flex min-h-[120px] flex-col items-center justify-center gap-2.5 rounded-[6px] border border-dashed border-border-strong bg-surface-2/60 p-4 text-center sm:min-h-[144px]">
                    {selectedFile ? (
                      <>
                        <Badge variant="accent">{t("fileReadyBadge")}</Badge>
                        <div className="flex items-center gap-2 text-[13px] font-medium text-foreground">
                          <FileVideo className="size-4 shrink-0 text-primary-emphasis" />
                          <span className="max-w-[220px] truncate">
                            {selectedFile.name}
                          </span>
                        </div>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => setSelectedFile(null)}
                        >
                          <X className="size-3.5" />
                          <span>{t("clearFile")}</span>
                        </Button>
                      </>
                    ) : (
                      <>
                        <Upload
                          className="size-5 text-muted-foreground"
                          strokeWidth={1.75}
                        />
                        <div className="space-y-1">
                          <p className="text-[13px] font-medium text-foreground">
                            {t("dropzoneTitle")}
                          </p>
                          <p className="text-[12px] leading-[16px] text-muted-foreground">
                            {t("dropzoneSubtitle")}
                          </p>
                        </div>
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          onClick={() => fileInputRef.current?.click()}
                        >
                          {t("selectFile")}
                        </Button>
                      </>
                    )}
                  </div>
                </TabsContent>
              </Tabs>
            </div>

            {/* 02 Primary Run Configuration */}
            <div className="space-y-4 border-t border-border pt-4">
              <span className="font-tech-label block text-[11px] font-bold text-muted-foreground">
                {t("configSection")}
              </span>

              {/* Auto / Review Selective Keycap Mode */}
              <div className="space-y-2">
                <Label className="text-[12px] font-medium text-muted-foreground">
                  {t("processModeLabel")}
                </Label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    aria-pressed={processMode === "auto"}
                    onClick={() => setProcessMode("auto")}
                    className={cn(
                      "font-control kz-keycap flex h-10 max-sm:h-11 cursor-pointer items-center justify-center gap-2 rounded-[6px] border text-[13px] font-bold",
                      processMode === "auto"
                        ? "border-[#4e1cc2] bg-primary text-primary-foreground"
                        : "border-border-strong bg-surface-2 text-foreground hover:bg-surface-3"
                    )}
                  >
                    <Sparkles className="size-3.5" strokeWidth={1.75} />
                    <span>{t("modeAuto")}</span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={processMode === "review"}
                    onClick={() => setProcessMode("review")}
                    className={cn(
                      "font-control kz-keycap flex h-10 max-sm:h-11 cursor-pointer items-center justify-center gap-2 rounded-[6px] border text-[13px] font-bold",
                      processMode === "review"
                        ? "border-[#93bd00] bg-accent text-accent-foreground"
                        : "border-border-strong bg-surface-2 text-foreground hover:bg-surface-3"
                    )}
                  >
                    <SlidersHorizontal className="size-3.5" strokeWidth={1.75} />
                    <span>{t("modeReview")}</span>
                  </button>
                </div>
                <p className="text-[12px] leading-[16px] text-muted-foreground">
                  {processMode === "auto"
                    ? t("modeAutoDesc")
                    : t("modeReviewDesc")}
                </p>
              </div>

              {/* Primary Subtitle Preset */}
              <div className="space-y-1.5">
                <Label className="text-[12px] font-medium text-muted-foreground">
                  {t("primaryPresetLabel")}
                </Label>
                <Select
                  value={subtitlePreset}
                  onValueChange={(v) => {
                    if (v) setSubtitlePreset(v as SubtitlePreset);
                  }}
                >
                  <SelectTrigger>
                    <SelectValue>{t(`presets.${subtitlePreset}`)}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="viral_pop">
                      {t("presets.viral_pop")}
                    </SelectItem>
                    <SelectItem value="clean_karaoke">
                      {t("presets.clean_karaoke")}
                    </SelectItem>
                    <SelectItem value="boxed_highlight">
                      {t("presets.boxed_highlight")}
                    </SelectItem>
                    <SelectItem value="none">{t("presets.none")}</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              {/* Collapsible 9 Advanced Settings (Closed by Default!) */}
              <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen}>
                <CollapsibleTrigger
                  render={
                    <button
                      type="button"
                      className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-[6px] border border-border bg-surface-2 px-3 py-2.5 text-left transition-colors hover:bg-surface-3"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <span className="font-tech-label block text-[11px] font-bold text-foreground">
                          {t("advancedToggle")}
                        </span>
                        <span className="block truncate font-mono-tabular text-[11px] text-muted-foreground">
                          {t("advancedSummary", {
                            angle: t(`angles.${anglePreset}`),
                            framing: t(`framings.${framingMode}`),
                            resolution: outputResolution,
                            minSec: minClipSec,
                            maxSec: maxClipSec,
                          })}
                        </span>
                      </div>
                      <ChevronDown
                        className={cn(
                          "size-4 shrink-0 text-muted-foreground transition-transform duration-[180ms]",
                          advancedOpen && "rotate-180"
                        )}
                        strokeWidth={1.75}
                      />
                    </button>
                  }
                />

                <CollapsibleContent className="space-y-3 pt-3">
                  <div className="space-y-1.5">
                    <Label className="text-[12px] text-muted-foreground">
                      {t("angleLabel")}
                    </Label>
                    <Select
                      value={anglePreset}
                      onValueChange={(v) => {
                        if (v) setAnglePreset(v as AnglePreset);
                      }}
                    >
                      <SelectTrigger>
                        <SelectValue>{t(`angles.${anglePreset}`)}</SelectValue>
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto_viral">
                          {t("angles.auto_viral")}
                        </SelectItem>
                        <SelectItem value="controversy">
                          {t("angles.controversy")}
                        </SelectItem>
                        <SelectItem value="education">
                          {t("angles.education")}
                        </SelectItem>
                        <SelectItem value="comedy">
                          {t("angles.comedy")}
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div className="space-y-1.5">
                      <Label className="text-[12px] text-muted-foreground">
                        {t("framingLabel")}
                      </Label>
                      <Select
                        value={framingMode}
                        onValueChange={(v) => {
                          if (v) setFramingMode(v as FramingMode);
                        }}
                      >
                        <SelectTrigger>
                          <SelectValue>
                            {t(`framings.${framingMode}`)}
                          </SelectValue>
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="single_smart">
                            {t("framings.single_smart")}
                          </SelectItem>
                          <SelectItem value="fit_blur">
                            {t("framings.fit_blur")}
                          </SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1.5">
                      <Label className="text-[12px] text-muted-foreground">
                        {t("resolutionLabel")}
                      </Label>
                      <Select
                        value={outputResolution}
                        onValueChange={(v) => {
                          if (v) setOutputResolution(v as OutputResolution);
                        }}
                      >
                        <SelectTrigger>
                          <SelectValue>{outputResolution}</SelectValue>
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="720p">720p</SelectItem>
                          <SelectItem value="1080p">1080p</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                  <p className="text-[11px] leading-[15px] text-muted-foreground">
                    {t("resolutionNote")}
                  </p>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div className="space-y-1">
                      <Label
                        htmlFor="min-clip-sec"
                        className="text-[12px] text-muted-foreground"
                      >
                        {t("minDurationLabel")}
                      </Label>
                      <Input
                        id="min-clip-sec"
                        type="number"
                        min={5}
                        max={300}
                        value={minClipSec}
                        onChange={(e) => setMinClipSec(Number(e.target.value))}
                        className="font-mono-tabular"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label
                        htmlFor="max-clip-sec"
                        className="text-[12px] text-muted-foreground"
                      >
                        {t("maxDurationLabel")}
                      </Label>
                      <Input
                        id="max-clip-sec"
                        type="number"
                        min={10}
                        max={600}
                        value={maxClipSec}
                        onChange={(e) => setMaxClipSec(Number(e.target.value))}
                        className="font-mono-tabular"
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div className="space-y-1">
                      <Label
                        htmlFor="min-clips"
                        className="text-[12px] text-muted-foreground"
                      >
                        {t("minClipsLabel")}
                      </Label>
                      <Input
                        id="min-clips"
                        type="number"
                        min={1}
                        max={100}
                        placeholder={t("autoPlaceholder")}
                        value={minClips}
                        onChange={(e) => setMinClips(e.target.value)}
                        className="font-mono-tabular"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label
                        htmlFor="max-clips"
                        className="text-[12px] text-muted-foreground"
                      >
                        {t("maxClipsLabel")}
                      </Label>
                      <Input
                        id="max-clips"
                        type="number"
                        min={1}
                        max={100}
                        placeholder={t("autoPlaceholder")}
                        value={maxClips}
                        onChange={(e) => setMaxClips(e.target.value)}
                        className="font-mono-tabular"
                      />
                    </div>
                  </div>

                  <div className="space-y-1">
                    <Label
                      htmlFor="custom-brief"
                      className="text-[12px] text-muted-foreground"
                    >
                      {t("briefLabel")}
                    </Label>
                    <Textarea
                      id="custom-brief"
                      rows={2}
                      value={customBrief}
                      onChange={(e) => setCustomBrief(e.target.value)}
                      placeholder={t("briefPlaceholder")}
                    />
                  </div>

                  <div className="space-y-1">
                    <Label
                      htmlFor="keyterms"
                      className="text-[12px] text-muted-foreground"
                    >
                      {t("keytermsLabel")}
                    </Label>
                    <Input
                      id="keyterms"
                      value={keyterms}
                      onChange={(e) => setKeyterms(e.target.value)}
                      placeholder={t("keytermsPlaceholder")}
                    />
                  </div>
                </CollapsibleContent>
              </Collapsible>
            </div>

            {/* Credit Estimate Summary (Honest Separation: Analysis vs Clip Export) */}
            <div className="space-y-2 border-t border-border pt-4">
              <span className="font-tech-label block text-[11px] font-bold text-muted-foreground">
                {t("costSection")}
              </span>
              <div className="space-y-1.5 rounded-[6px] border border-border bg-surface-2/70 p-3 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground">
                    {t("analysisRateLabel")}
                  </span>
                  <span className="font-mono-tabular font-medium text-foreground">
                    {analysisRate !== null
                      ? t("creditsPerMin", { rate: analysisRate })
                      : t("rateUnknown")}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground">
                    {t("exportRateLabel", { resolution: outputResolution })}
                  </span>
                  <span className="font-mono-tabular shrink-0 font-medium text-foreground">
                    {exportRate !== null
                      ? t("creditsPerClip", { rate: exportRate })
                      : t("exportRateUnknown")}
                  </span>
                </div>
                {estimatedAnalysisCredits !== null && (
                  <div className="flex items-center justify-between gap-2 border-t border-border pt-1.5 font-medium">
                    <span>{t("estimatedAnalysisLabel")}</span>
                    <span className="font-mono-tabular text-primary-emphasis">
                      {estimatedAnalysisCredits} CR
                    </span>
                  </div>
                )}
              </div>
            </div>

            {formError && (
              <Alert variant="destructive">
                <XCircle strokeWidth={1.75} />
                <AlertDescription>{formError}</AlertDescription>
              </Alert>
            )}

            <Button
              type="submit"
              variant="primary"
              size="lg"
              disabled={submitting}
              className="w-full"
            >
              {submitting ? (
                <>
                  <Loader2 className="size-4 animate-spin" />
                  <span>{t("startingAction")}</span>
                </>
              ) : (
                <>
                  <Scissors className="size-4" strokeWidth={1.75} />
                  <span>{t("startAction")}</span>
                </>
              )}
            </Button>
          </form>
        ) : (
          /* Compact Active Config Strip when Monitor / Review / Export takes Full Width */
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-border bg-surface-1 px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <Badge variant="graphite">
                {processMode === "auto" ? t("modeAuto") : t("modeReview")}
              </Badge>
              <span className="font-mono-tabular text-muted-foreground">
                {t(`presets.${subtitlePreset}`)} · {t(`angles.${anglePreset}`)} ·{" "}
                {outputResolution}
              </span>
            </div>
            <div className="flex items-center gap-2">
              {viewState === "analyzing" && (
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={() => setViewState("idle")}
                >
                  {t("cancelProjectAction")}
                </Button>
              )}
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setViewState("idle")}
              >
                {t("sourceSection")}
              </Button>
            </div>
          </div>
        )}

        {/* Right / Full-Width Display Layer (Recessed Obsidian Monitor + Workflow Output) */}
        <div className="min-w-0 flex-1 space-y-5">
          {/* Recessed Obsidian 2-Engine Telemetry Panel */}
          <DisplayPanel
            eyebrow={t("monitorEyebrow")}
            statusLabel={t(`monitorStates.${viewState}`)}
            statusTone={
              viewState === "idle"
                ? "idle"
                : viewState === "review"
                  ? "warning"
                  : "active"
            }
            showGrid={viewState === "idle" || viewState === "analyzing"}
            rightSlot={
              <span className="font-mono-tabular text-[11px] text-display-muted">
                {viewState === "idle"
                  ? "0 ACTIVE RUNS"
                  : viewState === "analyzing"
                    ? "ENGINE 1 / 2 OF 3"
                    : viewState === "review"
                      ? "4 DRAFTS READY"
                      : "2 READY · 1 ACTIVE · 1 FAILED"}
              </span>
            }
          >
            {viewState === "idle" && (
              <div className="space-y-5">
                {probeResult ? (
                  <div className="flex flex-col gap-4 rounded-[8px] border border-display-border bg-display-surface p-4 sm:flex-row sm:items-center">
                    <div className="flex h-[54px] w-[96px] shrink-0 items-center justify-center overflow-hidden rounded-[4px] border border-display-border bg-display-bg font-mono-tabular text-[11px] text-display-muted">
                      16:9
                    </div>
                    <div className="min-w-0 flex-1 space-y-1">
                      <p className="truncate font-display text-[16px] font-bold text-display-text">
                        {probeResult.title ?? urlInput}
                      </p>
                      <div className="flex flex-wrap items-center gap-3 font-mono-tabular text-[12px] text-display-muted">
                        <span className="inline-flex items-center gap-1">
                          <Clock className="size-3.5 text-display-accent" />
                          {formatDuration(probeResult.duration_sec)}
                        </span>
                        {probeResult.channel && <span>{probeResult.channel}</span>}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2 py-2">
                    <p className="font-display text-[20px] leading-[26px] font-bold text-display-text">
                      {t("idleDisplayTitle")}
                    </p>
                    <p className="max-w-[58ch] text-[14px] leading-[20px] text-display-muted">
                      {t("idleDisplayBody")}
                    </p>
                  </div>
                )}

                {/* Two-Engine Architecture Overview inside Obsidian Screen */}
                <div className="grid grid-cols-1 gap-3">
                  <div className="space-y-2.5 rounded-[6px] border border-display-border bg-display-surface/90 p-3.5">
                    <span className="font-mono-tabular text-[11px] font-medium text-display-primary">
                      {t("engine1Title")}
                    </span>
                    <div className="grid grid-cols-3 gap-2">
                      {(["ingestor", "transcriber", "curator"] as const).map(
                        (st) => (
                          <div
                            key={st}
                            className="min-w-0 rounded-[4px] border border-display-border bg-display-bg px-2.5 py-2"
                          >
                            <p className="font-mono-tabular text-[10px] text-display-muted">
                              {t("stageStatus.pending")}
                            </p>
                            <p className="font-control mt-0.5 text-[11px] leading-[16px] font-bold text-display-text">
                              {t(`stages.${st}`)}
                            </p>
                          </div>
                        )
                      )}
                    </div>
                  </div>

                  <div className="space-y-2.5 rounded-[6px] border border-display-border bg-display-surface/90 p-3.5">
                    <span className="font-mono-tabular text-[11px] font-medium text-display-accent">
                      {t("engine2Title")}
                    </span>
                    <div className="grid grid-cols-3 gap-1.5 font-mono-tabular text-[11px]">
                      <div className="rounded-[4px] border border-display-border bg-display-bg px-2.5 py-2">
                        <span className="block text-[10px] text-display-muted">
                          DRAFT
                        </span>
                        <span className="text-[16px] font-medium text-display-text">
                          0
                        </span>
                      </div>
                      <div className="rounded-[4px] border border-display-border bg-display-bg px-2.5 py-2">
                        <span className="block text-[10px] text-display-muted">
                          ACTIVE
                        </span>
                        <span className="text-[16px] font-medium text-display-text">
                          0
                        </span>
                      </div>
                      <div className="rounded-[4px] border border-display-border bg-display-bg px-2.5 py-2">
                        <span className="block text-[10px] text-display-muted">
                          READY
                        </span>
                        <span className="text-[16px] font-medium text-display-text">
                          0
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
                <p className="font-mono-tabular text-[11px] text-display-muted">
                  {t("queueNote")}
                </p>
              </div>
            )}

            {viewState === "analyzing" && (
              <div className="space-y-4">
                <div className="space-y-2">
                  <span className="font-mono-tabular text-[11px] font-medium text-display-primary">
                    {t("engine1Title")}
                  </span>
                  <div className="grid gap-2.5 sm:grid-cols-3">
                    {(
                      [
                        { id: "ingestor", status: "completed" },
                        { id: "transcriber", status: "running" },
                        { id: "curator", status: "pending" },
                      ] as const
                    ).map((stage) => (
                      <div
                        key={stage.id}
                        className={cn(
                          "rounded-[6px] border bg-display-surface p-3",
                          stage.status === "running"
                            ? "border-display-accent"
                            : "border-display-border"
                        )}
                      >
                        <div className="flex items-center justify-between font-mono-tabular text-[11px]">
                          <span
                            className={cn(
                              stage.status === "completed"
                                ? "text-[#71d9a5]"
                                : stage.status === "running"
                                  ? "text-display-accent"
                                  : "text-display-muted"
                            )}
                          >
                            {t(`stageStatus.${stage.status}`)}
                          </span>
                          {stage.status === "completed" && (
                            <CheckCircle2 className="size-3.5 text-[#71d9a5]" />
                          )}
                          {stage.status === "running" && (
                            <span className="size-2 rounded-full bg-display-accent" />
                          )}
                        </div>
                        <p className="font-control mt-1.5 text-[13px] font-bold text-display-text">
                          {t(`stages.${stage.id}`)}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>

                <Progress
                  indeterminate
                  size="md"
                  tone="accent"
                  className="[&_[data-slot=progress-track]]:bg-display-grid"
                />

                <p className="font-mono-tabular text-[11px] text-display-muted">
                  {t("queueNote")}
                </p>
              </div>
            )}

            {viewState === "review" && (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <span className="font-mono-tabular text-[11px] text-[#71d9a5]">
                    {t("engine1Title")} · 3 / 3 {t("stageStatus.completed")}
                  </span>
                  <p className="font-display text-[18px] font-bold text-display-text">
                    {t("reviewHeading")}
                  </p>
                </div>
                <span className="font-mono-tabular text-[24px] leading-[32px] font-medium text-display-accent">
                  {PILOT_DRAFT_MOMENTS.length} DRAFTS
                </span>
              </div>
            )}

            {viewState === "exporting" && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono-tabular text-[11px] text-[#71d9a5]">
                    {t("engine1Title")} · 3 / 3 {t("stageStatus.completed")}
                  </span>
                  <span className="font-mono-tabular text-[12px] text-display-accent">
                    {t("engine2Title")}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 font-mono-tabular">
                  <div className="rounded-[6px] border border-display-border bg-display-surface p-2.5">
                    <span className="block text-[10px] text-display-muted">
                      READY
                    </span>
                    <span className="text-[20px] font-medium text-[#71d9a5]">
                      2
                    </span>
                  </div>
                  <div className="rounded-[6px] border border-display-accent/60 bg-display-surface p-2.5">
                    <span className="block text-[10px] text-display-muted">
                      EXPORTING
                    </span>
                    <span className="text-[20px] font-medium text-display-accent">
                      1
                    </span>
                  </div>
                  <div className="rounded-[6px] border border-[#ff8b83]/60 bg-display-surface p-2.5">
                    <span className="block text-[10px] text-display-muted">
                      FAILED
                    </span>
                    <span className="text-[20px] font-medium text-[#ff8b83]">
                      1
                    </span>
                  </div>
                  <div className="rounded-[6px] border border-display-border bg-display-surface p-2.5">
                    <span className="block text-[10px] text-display-muted">
                      RESOLUTION
                    </span>
                    <span className="text-[20px] font-medium text-display-text">
                      {outputResolution}
                    </span>
                  </div>
                </div>
              </div>
            )}
          </DisplayPanel>

          {/* REVIEW MODE: Honest Draft Metadata Selection (NO empty playable 9:16 placeholders!) */}
          {viewState === "review" && (
            <div className="space-y-4">
              <Alert variant="warning">
                <AlertTriangle strokeWidth={1.75} />
                <AlertTitle>{t("lowBalanceTitle")}</AlertTitle>
                <AlertDescription>{t("lowBalanceBody")}</AlertDescription>
              </Alert>

              <p className="text-[13px] text-muted-foreground">
                {t("reviewSubtitle")}
              </p>

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-border-strong bg-surface-1 px-4 py-3">
                <div className="flex flex-wrap items-center gap-3">
                  <Badge variant="primary">
                    {t("selectedCount", { count: selectedDraftIds.length })}
                  </Badge>
                  <span className="font-mono-tabular text-[13px] text-muted-foreground">
                    {selectedExportCost !== null
                      ? `${selectedExportCost} CR`
                      : t("exportRateUnknown")}
                  </span>
                </div>
                <Button
                  type="button"
                  variant="accent"
                  disabled={selectedDraftIds.length === 0}
                  onClick={() => setViewState("exporting")}
                >
                  <Play className="size-4 fill-current" />
                  <span>{t("exportSelectedAction")}</span>
                </Button>
              </div>

              <div className="divide-y divide-border overflow-hidden rounded-[12px] border border-border bg-surface-1">
                {PILOT_DRAFT_MOMENTS.map((moment) => {
                  const checked = selectedDraftIds.includes(moment.id);
                  return (
                    <div
                      key={moment.id}
                      onClick={() => toggleDraftSelection(moment.id)}
                      className={cn(
                        "flex cursor-pointer flex-col gap-3 p-4 transition-colors sm:flex-row sm:items-start sm:justify-between",
                        checked ? "bg-surface-2/80" : "hover:bg-surface-2/40"
                      )}
                    >
                      <div className="flex items-start gap-3">
                        <div
                          className="pt-0.5"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <Checkbox
                            checked={checked}
                            onCheckedChange={() =>
                              toggleDraftSelection(moment.id)
                            }
                            aria-label={moment.title}
                          />
                        </div>
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="font-display text-[16px] leading-[22px] font-bold text-foreground">
                              {moment.title}
                            </h3>
                            {moment.isPeak && (
                              <Badge variant="accent">{t("heatmapPeak")}</Badge>
                            )}
                          </div>
                          <p className="text-[14px] leading-[20px] text-foreground/90">
                            &ldquo;{moment.hook}&rdquo;
                          </p>
                          <p className="text-[12px] leading-[18px] text-muted-foreground">
                            {moment.reason}
                          </p>
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-4 pl-7 sm:flex-col sm:items-end sm:gap-1 sm:pl-0">
                        <div className="flex items-baseline gap-1.5">
                          <span className="font-mono-tabular text-[10px] text-muted-foreground">
                            {t("viralityLabel")}
                          </span>
                          <span className="font-mono-tabular text-[20px] leading-[24px] font-medium text-primary-emphasis">
                            {moment.score}
                          </span>
                        </div>
                        <span className="font-mono-tabular text-[12px] text-muted-foreground">
                          {formatDuration(moment.durationSec)}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* ENGINE 2: Independent Parallel Clip Export Grid (4/3/2/1 cols, partial failure safe) */}
          {viewState === "exporting" && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {PILOT_DRAFT_MOMENTS.map((moment, idx) => {
                const status =
                  idx < 2 ? "ready" : idx === 2 ? "exporting" : "failed";
                return (
                  <article
                    key={moment.id}
                    className="flex flex-col justify-between gap-3 rounded-[12px] border border-border bg-surface-1 p-3"
                  >
                    <div className="space-y-2.5">
                      {/* 9:16 Recessed Obsidian Media Frame */}
                      <div className="relative flex aspect-[9/16] w-full flex-col justify-between overflow-hidden rounded-[8px] border border-display-border bg-display-bg p-3 text-display-text">
                        <div className="flex items-center justify-between">
                          <Badge
                            variant={
                              status === "ready"
                                ? "display-success"
                                : status === "exporting"
                                  ? "display-info"
                                  : "display-error"
                            }
                          >
                            {t(`clipStatus.${status}`)}
                          </Badge>
                          <span className="font-mono-tabular text-[11px] text-display-muted">
                            {formatDuration(moment.durationSec)}
                          </span>
                        </div>

                        <div className="flex flex-col items-center justify-center gap-2 text-center">
                          {status === "ready" && (
                            <div className="flex size-11 items-center justify-center rounded-[6px] border border-display-border bg-display-surface text-display-accent">
                              <Play className="size-5 fill-current" />
                            </div>
                          )}
                          {status === "exporting" && (
                            <div className="w-full space-y-2 px-2">
                              <span className="font-mono-tabular text-[11px] text-display-accent">
                                EXPORTING 9:16
                              </span>
                              <Progress
                                indeterminate
                                size="sm"
                                tone="accent"
                                className="[&_[data-slot=progress-track]]:bg-display-grid"
                              />
                            </div>
                          )}
                          {status === "failed" && (
                            <XCircle className="size-7 text-[#ff8b83]" />
                          )}
                        </div>

                        <div className="flex items-center justify-between font-mono-tabular text-[10px] text-display-muted">
                          <span>{outputResolution}</span>
                          <span>
                            {t("viralityLabel")} {moment.score}
                          </span>
                        </div>
                      </div>

                      <div className="space-y-1">
                        <h3 className="line-clamp-2 font-display text-[15px] leading-[20px] font-bold text-foreground">
                          {moment.title}
                        </h3>
                        <p className="line-clamp-2 text-[12px] leading-[18px] text-muted-foreground">
                          {moment.hook}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 border-t border-border pt-2.5">
                      {status === "ready" && (
                        <>
                          <Button
                            type="button"
                            variant="graphite"
                            size="sm"
                            className="flex-1"
                          >
                            <SlidersHorizontal className="size-3.5" />
                            <span>{t("quickFixAction")}</span>
                          </Button>
                          <Button
                            type="button"
                            variant="secondary"
                            size="icon-sm"
                            aria-label={t("downloadClipAction")}
                          >
                            <Download className="size-4" strokeWidth={1.75} />
                          </Button>
                        </>
                      )}
                      {status === "exporting" && (
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          disabled
                          className="w-full"
                        >
                          {t("clipStatus.exporting")}
                        </Button>
                      )}
                      {status === "failed" && (
                        <Button
                          type="button"
                          variant="destructive"
                          size="sm"
                          className="w-full"
                        >
                          <RotateCcw className="size-3.5" />
                          <span>{t("retryClipAction")}</span>
                        </Button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
