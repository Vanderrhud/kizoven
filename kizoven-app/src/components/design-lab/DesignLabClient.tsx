"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Info,
  Play,
  Scissors,
  SlidersHorizontal,
  Sparkles,
  XCircle,
} from "lucide-react";
import { useTranslations } from "next-intl";
import { KizovenLogo } from "@/components/brand/KizovenLogo";
import { LocaleSwitcher } from "@/components/layout/LocaleSwitcher";
import { ThemeSwitcher } from "@/components/layout/ThemeSwitcher";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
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
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";

const SURFACE_SWATCHES = [
  { token: "--bg", name: "Canvas", cls: "bg-background" },
  { token: "--surface-1", name: "Surface 1", cls: "bg-surface-1" },
  { token: "--surface-2", name: "Surface 2", cls: "bg-surface-2" },
  { token: "--surface-3", name: "Surface 3", cls: "bg-surface-3" },
  { token: "--primary", name: "Violet", cls: "bg-primary text-primary-foreground" },
  { token: "--accent", name: "Cyber Lime", cls: "bg-accent text-accent-foreground" },
  { token: "--graphite", name: "Graphite", cls: "bg-graphite text-graphite-foreground" },
  { token: "--display-bg", name: "Display", cls: "bg-display-bg text-display-text" },
];

export function DesignLabClient() {
  const t = useTranslations("designLab");
  const [trimRange, setTrimRange] = React.useState<number[]>([14, 58]);
  const [uppercaseSub, setUppercaseSub] = React.useState(true);
  const [checkedClip, setCheckedClip] = React.useState(true);
  const [preset, setPreset] = React.useState("viral_pop");

  return (
    <div className="min-h-dvh bg-background text-foreground">
      {/* Top Instrument Bar */}
      <header className="sticky top-0 z-30 border-b border-border bg-surface-1">
        <div className="mx-auto flex h-14 max-w-[1280px] items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <KizovenLogo />
            <span className="hidden h-4 w-px bg-border sm:inline-block" />
            <Badge variant="graphite" className="hidden sm:inline-flex">
              {t("badge")}
            </Badge>
          </div>
          <div className="flex items-center gap-2">
            <LocaleSwitcher />
            <ThemeSwitcher compact />
            <Link
              href="/clipper"
              className="font-control kz-keycap inline-flex h-8 max-sm:min-h-10 items-center gap-1.5 rounded-[6px] border border-[#4e1cc2] bg-primary px-3 text-[12px] font-bold text-primary-foreground hover:bg-primary-hover"
            >
              <span>PILOT P1</span>
              <ArrowRight className="size-3.5" strokeWidth={2} />
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1280px] space-y-8 px-4 py-6 sm:px-6 sm:py-8">
        {/* Hero Header */}
        <section className="flex flex-col gap-2 border-b border-border pb-6">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="accent">KZ-02</Badge>
            <span className="font-mono-tabular text-[12px] text-muted-foreground">
              WARM STONE CERAMIC / OBSIDIAN DARK / ELECTRIC VIOLET x CYBER LIME
            </span>
          </div>
          <h1 className="font-display-wide text-[32px] leading-[38px] font-extrabold sm:text-[40px] sm:leading-[48px]">
            {t("title")}
          </h1>
          <p className="max-w-[65ch] text-[15px] leading-[24px] text-muted-foreground">
            {t("subtitle")}
          </p>
        </section>

        {/* 01 Surfaces & Palette */}
        <section className="space-y-4">
          <h2 className="font-tech-label text-[12px] font-bold text-muted-foreground">
            {t("sections.surfaces")}
          </h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
            {SURFACE_SWATCHES.map((s) => (
              <div
                key={s.token}
                className="flex flex-col overflow-hidden rounded-[8px] border border-border bg-surface-1"
              >
                <div
                  className={`flex h-16 items-end p-2 font-mono-tabular text-[11px] font-medium ${s.cls}`}
                >
                  {s.name}
                </div>
                <div className="border-t border-border px-2 py-1.5 font-mono-tabular text-[11px] text-muted-foreground">
                  {s.token}
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 02 Typography */}
        <section className="space-y-4 border-t border-border pt-6">
          <h2 className="font-tech-label text-[12px] font-bold text-muted-foreground">
            {t("sections.typography")}
          </h2>
          <div className="grid gap-4 rounded-[12px] border border-border bg-surface-1 p-4 sm:grid-cols-2 sm:p-5">
            <div className="space-y-3">
              <div>
                <p className="font-mono-tabular text-[11px] text-muted-foreground">
                  DISPLAY WIDE / SAIRA WDTH 125% / 800
                </p>
                <p className="font-display-wide text-[36px] leading-[40px] font-extrabold">
                  KIZOVEN KZ-02
                </p>
              </div>
              <div>
                <p className="font-mono-tabular text-[11px] text-muted-foreground">
                  HEADING H2 / SAIRA WDTH 100% / 700
                </p>
                <p className="font-display text-[24px] leading-[30px] font-bold">
                  Two-Engine Video Production
                </p>
              </div>
              <div>
                <p className="font-mono-tabular text-[11px] text-muted-foreground">
                  CONTROL LABEL / OPEN GORTON 700 (ASCII ONLY)
                </p>
                <p className="font-control text-[14px] leading-[20px] font-bold uppercase">
                  AUTO / REVIEW / EXPORT / QUICK-FIX / 1080P
                </p>
              </div>
            </div>
            <div className="space-y-3 border-t border-border pt-3 sm:border-t-0 sm:border-l sm:pt-0 sm:pl-5">
              <div>
                <p className="font-mono-tabular text-[11px] text-muted-foreground">
                  BODY / IBM PLEX SANS 400 &amp; 600
                </p>
                <p className="text-[16px] leading-[24px] text-foreground">
                  Matte ceramic surfaces stay calm while functional keycaps and
                  recessed obsidian displays carry telemetry and action.
                </p>
              </div>
              <div>
                <p className="font-mono-tabular text-[11px] text-muted-foreground">
                  DIGITAL READOUT / IBM PLEX MONO TABULAR-NUMS
                </p>
                <div className="mt-1 flex flex-wrap items-baseline gap-4">
                  <span className="font-mono-tabular text-[32px] leading-[40px] font-medium">
                    1,240 CR
                  </span>
                  <span className="font-mono-tabular text-[20px] leading-[28px] font-medium text-muted-foreground">
                    00:14.20 / 00:58.00
                  </span>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 03 Tactile Keycaps */}
        <section className="space-y-4 border-t border-border pt-6">
          <h2 className="font-tech-label text-[12px] font-bold text-muted-foreground">
            {t("sections.keycaps")}
          </h2>
          <div className="flex flex-wrap items-center gap-3 rounded-[12px] border border-border bg-surface-1 p-4 sm:p-5">
            <Button variant="primary">
              <Scissors className="size-4" strokeWidth={1.75} />
              <span>START ANALYSIS</span>
            </Button>
            <Button variant="accent">
              <Play className="size-4 fill-current" />
              <span>EXPORT SELECTED</span>
            </Button>
            <Button variant="graphite">
              <SlidersHorizontal className="size-4" strokeWidth={1.75} />
              <span>QUICK-FIX</span>
            </Button>
            <Button variant="secondary">SECONDARY KEYCAP</Button>
            <Button variant="outline">OUTLINE</Button>
            <Button variant="ghost">GHOST</Button>
            <Button variant="destructive">CANCEL RUN</Button>
            <Button variant="primary" disabled>
              DISABLED
            </Button>
          </div>
        </section>

        {/* 04 Inputs, Sliders & Controls */}
        <section className="space-y-4 border-t border-border pt-6">
          <h2 className="font-tech-label text-[12px] font-bold text-muted-foreground">
            {t("sections.controls")}
          </h2>
          <div className="grid gap-4 rounded-[12px] border border-border bg-surface-1 p-4 sm:grid-cols-2 sm:p-5">
            <div className="space-y-3">
              <div className="space-y-1.5">
                <Label htmlFor="lab-url" className="font-tech-label text-[11px] font-bold text-muted-foreground">
                  SOURCE URL
                </Label>
                <Input
                  id="lab-url"
                  defaultValue="https://www.youtube.com/watch?v=dQw4w9WgXcQ"
                />
              </div>
              <div className="space-y-1.5">
                <Label className="font-tech-label text-[11px] font-bold text-muted-foreground">
                  SUBTITLE PRESET
                </Label>
                <Select value={preset} onValueChange={(v) => v && setPreset(v)}>
                  <SelectTrigger>
                    <SelectValue>
                      {preset === "viral_pop"
                        ? "Viral Pop"
                        : preset === "clean_karaoke"
                          ? "Clean Karaoke"
                          : preset === "boxed_highlight"
                            ? "Boxed Highlight"
                            : "No Subtitles"}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="viral_pop">Viral Pop</SelectItem>
                    <SelectItem value="clean_karaoke">Clean Karaoke</SelectItem>
                    <SelectItem value="boxed_highlight">Boxed Highlight</SelectItem>
                    <SelectItem value="none">No Subtitles</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="lab-brief" className="font-tech-label text-[11px] font-bold text-muted-foreground">
                  EDITORIAL BRIEF
                </Label>
                <Textarea
                  id="lab-brief"
                  rows={3}
                  defaultValue="Prioritize sharp product demos and quotable insights under 45 seconds."
                />
              </div>
            </div>

            <div className="space-y-4">
              <Tabs defaultValue="url">
                <TabsList className="w-full">
                  <TabsTrigger value="url">URL</TabsTrigger>
                  <TabsTrigger value="upload">UPLOAD</TabsTrigger>
                  <TabsTrigger value="review">REVIEW</TabsTrigger>
                </TabsList>
                <TabsContent value="url" className="text-[13px] text-muted-foreground">
                  Segmented keycap tabs use crisp 1px borders and selected purple frame.
                </TabsContent>
                <TabsContent value="upload" className="text-[13px] text-muted-foreground">
                  Resumable chunked upload supports pause, resume, and abort before sealing.
                </TabsContent>
                <TabsContent value="review" className="text-[13px] text-muted-foreground">
                  Pick exact draft moments before spending clip export credits.
                </TabsContent>
              </Tabs>

              <div className="space-y-2 border-t border-border pt-3">
                <div className="flex items-center justify-between">
                  <span className="font-tech-label text-[11px] font-bold text-muted-foreground">
                    TRIM RANGE (2-THUMB)
                  </span>
                  <span className="font-mono-tabular text-[12px] text-foreground">
                    00:{String(trimRange[0]).padStart(2, "0")}.0 — 00:
                    {String(trimRange[1]).padStart(2, "0")}.0
                  </span>
                </div>
                <Slider
                  value={trimRange}
                  onValueChange={(val) =>
                    setTrimRange(Array.isArray(val) ? [...val] : [val])
                  }
                  min={0}
                  max={90}
                />
              </div>

              <div className="flex flex-wrap items-center gap-6 border-t border-border pt-3">
                <label className="inline-flex cursor-pointer items-center gap-2.5 text-[14px]">
                  <Checkbox
                    checked={checkedClip}
                    onCheckedChange={(v) => setCheckedClip(Boolean(v))}
                  />
                  <span>Select clip #01</span>
                </label>
                <label className="inline-flex cursor-pointer items-center gap-2.5 text-[14px]">
                  <Switch
                    checked={uppercaseSub}
                    onCheckedChange={setUppercaseSub}
                  />
                  <span>Uppercase subtitles</span>
                </label>
              </div>
            </div>
          </div>
        </section>

        {/* 05 Badges, Progress & Alerts */}
        <section className="space-y-4 border-t border-border pt-6">
          <h2 className="font-tech-label text-[12px] font-bold text-muted-foreground">
            {t("sections.status")}
          </h2>
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-4 rounded-[12px] border border-border bg-surface-1 p-4 sm:p-5">
              <div className="flex flex-wrap gap-2">
                <Badge variant="neutral">QUEUED</Badge>
                <Badge variant="info">ANALYZING</Badge>
                <Badge variant="warning">AWAITING SELECTION</Badge>
                <Badge variant="success">READY</Badge>
                <Badge variant="error">FAILED</Badge>
                <Badge variant="primary">SELECTED</Badge>
                <Badge variant="accent">ACTIVE</Badge>
              </div>
              <div className="space-y-3">
                <Progress value={68} size="md">
                  <div className="flex items-center justify-between text-[12px]">
                    <span className="font-mono-tabular text-muted-foreground">
                      CHUNK UPLOAD (DETERMINATE)
                    </span>
                    <span className="font-mono-tabular font-medium">68%</span>
                  </div>
                </Progress>
                <Progress indeterminate size="md">
                  <div className="flex items-center justify-between text-[12px]">
                    <span className="font-mono-tabular text-muted-foreground">
                      ENGINE 1 TRANSCRIBING (NO FAKE ETA)
                    </span>
                    <span className="font-mono-tabular text-status-info">
                      ACTIVE
                    </span>
                  </div>
                </Progress>
              </div>
            </div>

            <div className="space-y-2.5">
              <Alert variant="warning">
                <AlertTriangle strokeWidth={1.75} />
                <AlertTitle>Auto mode paused due to credit balance</AlertTitle>
                <AlertDescription>
                  Analysis completed and drafts are preserved. Pick clips within
                  your available balance.
                </AlertDescription>
              </Alert>
              <Alert variant="destructive">
                <XCircle strokeWidth={1.75} />
                <AlertTitle>Clip export failed (1 of 4)</AlertTitle>
                <AlertDescription>
                  3 clips remain ready to download. Credits for the failed clip
                  were refunded automatically.
                </AlertDescription>
              </Alert>
              <div className="grid grid-cols-2 gap-2.5">
                <Alert variant="success">
                  <CheckCircle2 strokeWidth={1.75} />
                  <AlertTitle>Draft saved</AlertTitle>
                </Alert>
                <Alert variant="info">
                  <Info strokeWidth={1.75} />
                  <AlertTitle>1080p verified</AlertTitle>
                </Alert>
              </div>
            </div>
          </div>
        </section>

        {/* 06 Recessed Obsidian Display Specimen */}
        <section className="space-y-4 border-t border-border pt-6 pb-8">
          <h2 className="font-tech-label text-[12px] font-bold text-muted-foreground">
            {t("sections.display")}
          </h2>
          <DisplayPanel
            eyebrow="KZ-02 // RECESSED OBSIDIAN TELEMETRY"
            statusLabel="ENGINE 2 ACTIVE"
            statusTone="active"
            showGrid
            rightSlot={
              <span className="font-mono-tabular text-[12px] text-display-accent">
                3 / 4 READY
              </span>
            }
          >
            <div className="grid gap-4 md:grid-cols-12">
              <div className="space-y-3 md:col-span-8">
                <div className="grid grid-cols-3 gap-2">
                  {[
                    { code: "01", name: "INGEST", state: "DONE", done: true },
                    { code: "02", name: "TRANSCRIBE", state: "DONE", done: true },
                    { code: "03", name: "CURATE", state: "DONE", done: true },
                  ].map((st) => (
                    <div
                      key={st.code}
                      className="rounded-[6px] border border-display-border bg-display-surface p-3"
                    >
                      <div className="flex items-center justify-between font-mono-tabular text-[11px] text-display-muted">
                        <span>{st.code}</span>
                        <span className="text-[#71d9a5]">{st.state}</span>
                      </div>
                      <p className="font-control mt-1 text-[13px] font-bold text-display-text">
                        {st.name}
                      </p>
                    </div>
                  ))}
                </div>
                <div className="rounded-[6px] border border-display-border bg-display-surface p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono-tabular text-[11px] text-display-muted">
                      PARALLEL CLIP EXPORT QUEUE
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-[2px] bg-display-accent px-1.5 py-0.5 font-mono-tabular text-[11px] font-semibold text-[#222428]">
                      <Sparkles className="size-3" />
                      STREAM LIVE
                    </span>
                  </div>
                  <div className="mt-3 flex items-baseline justify-between">
                    <span className="font-mono-tabular text-[28px] leading-[34px] font-medium text-display-text">
                      00:42.8
                    </span>
                    <span className="font-mono-tabular text-[12px] text-display-primary">
                      9:16 · 1080P · VIRAL POP
                    </span>
                  </div>
                </div>
              </div>

              {/* 9:16 Media Stage Specimen */}
              <div className="flex justify-center md:col-span-4">
                <div className="relative flex aspect-[9/16] w-full max-w-[170px] flex-col justify-between rounded-[8px] border border-display-border bg-[#07080b] p-3">
                  <div className="flex items-center justify-between font-mono-tabular text-[10px] text-display-muted">
                    <span>9:16</span>
                    <span className="text-display-accent">CLEAN</span>
                  </div>
                  <div className="space-y-1 text-center">
                    <span className="inline-block rounded-[2px] bg-primary px-2 py-0.5 font-sans text-[11px] font-black tracking-wide text-white uppercase">
                      PRECISION CLIPS
                    </span>
                    <p className="font-mono-tabular text-[10px] text-display-muted">
                      PINNED SUBTITLE PREVIEW
                    </p>
                  </div>
                  <div className="h-1 w-full overflow-hidden rounded-[2px] bg-display-grid">
                    <div className="h-full w-2/3 bg-display-accent" />
                  </div>
                </div>
              </div>
            </div>
          </DisplayPanel>
        </section>
      </main>
    </div>
  );
}
