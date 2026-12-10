"use client";

import * as React from "react";
import { Loader2, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { toast } from "sonner";
import { useAuthSession } from "@/components/auth/AuthSessionProvider";
import { Button } from "@/components/ui/button";
import {
  Drawer,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerHeader,
  DrawerTitle,
} from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { InsufficientCreditsError } from "@/lib/billing-api";
import { ClipperApiError, clipperApi } from "@/lib/clipper-api";
import { buildMergedWordEdits } from "@/components/clipper/clipper-helpers";
import { cn } from "@/lib/utils";
import type {
  ClipEditorPayload,
  ClipOverrides,
  FramingMode,
  JobSnapshot,
  OutputResolution,
  SubtitlePreset,
} from "@/types/clipper";

interface ClipQuickEditDrawerProps {
  jobId: string;
  clipId: string | null;
  onClose: () => void;
  onUpdated: (snapshot: JobSnapshot) => void;
}

export function ClipQuickEditDrawer({
  jobId,
  clipId,
  onClose,
  onUpdated,
}: ClipQuickEditDrawerProps) {
  const t = useTranslations("project.editor");
  const tClipper = useTranslations("clipper");
  const tCredits = useTranslations("credits");
  const { refreshBilling } = useAuthSession();

  const [loading, setLoading] = React.useState(false);
  const [payload, setPayload] = React.useState<ClipEditorPayload | null>(null);
  const [captionStyle, setCaptionStyle] =
    React.useState<SubtitlePreset>("viral_pop");
  const [framingMode, setFramingMode] =
    React.useState<FramingMode>("single_smart");
  const [resolution, setResolution] = React.useState<OutputResolution>("720p");
  const [trimStart, setTrimStart] = React.useState<string>("");
  const [trimEnd, setTrimEnd] = React.useState<string>("");
  const [editedWords, setEditedWords] = React.useState<Record<string, string>>(
    {}
  );
  const [editingWordKey, setEditingWordKey] = React.useState<string | null>(
    null
  );
  const [saving, setSaving] = React.useState(false);

  const onCloseRef = React.useRef(onClose);
  const tRef = React.useRef(t);
  React.useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);
  React.useEffect(() => {
    tRef.current = t;
  }, [t]);

  React.useEffect(() => {
    if (!clipId) return;
    let cancelled = false;
    const controller = new AbortController();
    Promise.resolve().then(() => {
      if (!cancelled) {
        setLoading(true);
        setPayload(null);
      }
    });

    clipperApi
      .getClipEditor(jobId, clipId, { signal: controller.signal })
      .then((res) => {
        if (cancelled) return;
        setPayload(res);
        setCaptionStyle(res.effective_settings.subtitle_preset);
        setFramingMode(res.effective_settings.framing_mode);
        setResolution(res.effective_settings.output_resolution);
        setTrimStart(String(res.overrides.trim_start_sec ?? res.start));
        setTrimEnd(String(res.overrides.trim_end_sec ?? res.end));
        const wordMap: Record<string, string> = {};
        for (const edit of res.overrides.word_edits ?? []) {
          wordMap[`${edit.start_ms}:${edit.end_ms}`] = edit.text;
        }
        setEditedWords(wordMap);
        setEditingWordKey(null);
      })
      .catch((err) => {
        if (!cancelled && !controller.signal.aborted) {
          toast.error(
            err instanceof ClipperApiError
              ? err.detail
              : tRef.current("subtitle")
          );
          onCloseRef.current();
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [clipId, jobId]);

  async function handleSaveAndUpdate() {
    if (!payload || !clipId) return;
    setSaving(true);
    try {
      const wordEdits = buildMergedWordEdits(
        payload.clip_words,
        payload.overrides.word_edits,
        editedWords
      );

      const startNum = trimStart.trim() === "" ? Number.NaN : Number(trimStart);
      const endNum = trimEnd.trim() === "" ? Number.NaN : Number(trimEnd);
      const overrides: Partial<ClipOverrides> = {
        subtitle_preset: captionStyle,
        framing_mode: framingMode,
        output_resolution: resolution,
        word_edits: wordEdits,
        ...(Number.isFinite(startNum) ? { trim_start_sec: startNum } : {}),
        ...(Number.isFinite(endNum) ? { trim_end_sec: endNum } : {}),
      };

      const updatedSnapshot = await clipperApi.rerenderClip(
        jobId,
        clipId,
        overrides
      );
      toast.success(t("updatedToast"));
      onUpdated(updatedSnapshot);
      onClose();
    } catch (err) {
      toast.error(
        err instanceof InsufficientCreditsError
          ? tCredits("insufficient")
          : err instanceof ClipperApiError
            ? err.detail
            : t("subtitle")
      );
    } finally {
      refreshBilling();
      setSaving(false);
    }
  }

  return (
    <Drawer
      open={Boolean(clipId)}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      swipeDirection="right"
    >
      <DrawerContent className="p-0 sm:max-w-lg">
        <DrawerHeader className="flex flex-row items-start justify-between border-b border-border px-5 py-4">
          <div>
            <DrawerTitle className="font-heading text-lg font-bold">
              {payload?.title || t("title")}
            </DrawerTitle>
            <DrawerDescription className="mt-1 text-xs text-muted-foreground">
              {t("subtitle")}
            </DrawerDescription>
          </div>
          <DrawerClose
            render={
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Close"
              />
            }
          >
            <X className="size-4" />
          </DrawerClose>
        </DrawerHeader>

        <div className="flex-1 space-y-6 overflow-y-auto p-5">
          {loading || !payload ? (
            <div className="flex items-center justify-center py-16">
              <Loader2 className="size-6 animate-spin text-primary" />
            </div>
          ) : (
            <>
              {/* Caption Style */}
              <div className="space-y-2">
                <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                  {t("captionStyle")}
                </p>
                <div className="grid grid-cols-2 gap-2">
                  {(
                    [
                      { id: "viral_pop", label: tClipper("captionViral") },
                      {
                        id: "clean_karaoke",
                        label: tClipper("captionKaraoke"),
                      },
                      {
                        id: "boxed_highlight",
                        label: tClipper("captionBoxed"),
                      },
                      { id: "none", label: tClipper("captionNone") },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => setCaptionStyle(opt.id)}
                      className={cn(
                        "rounded-lg border px-3 py-2 text-xs font-medium",
                        captionStyle === opt.id
                          ? "border-primary bg-accent text-primary"
                          : "border-border bg-card text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Framing & Resolution */}
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                    {t("framingMode")}
                  </p>
                  <div className="flex flex-col gap-1.5">
                    {(
                      [
                        {
                          id: "single_smart",
                          label: tClipper("framingSpeaker"),
                        },
                        { id: "fit_blur", label: tClipper("framingFull") },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setFramingMode(opt.id)}
                        className={cn(
                          "rounded-lg border px-3 py-2 text-left text-xs font-medium",
                          framingMode === opt.id
                            ? "border-primary bg-accent text-primary"
                            : "border-border bg-card text-muted-foreground"
                        )}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2">
                  <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                    {t("resolution")}
                  </p>
                  <div className="flex flex-col gap-1.5">
                    {(["720p", "1080p"] as const).map((resOpt) => (
                      <button
                        key={resOpt}
                        type="button"
                        onClick={() => setResolution(resOpt)}
                        className={cn(
                          "font-tabular rounded-lg border px-3 py-2 text-left text-xs font-medium",
                          resolution === resOpt
                            ? "border-primary bg-accent text-primary"
                            : "border-border bg-card text-muted-foreground"
                        )}
                      >
                        {resOpt}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* Outer Trim */}
              <div className="space-y-2 border-t border-border/80 pt-4">
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <label
                      htmlFor="trim-start-input"
                      className="text-xs font-medium text-muted-foreground"
                    >
                      {t("trimStart")}
                    </label>
                    <Input
                      id="trim-start-input"
                      type="number"
                      step="0.5"
                      min={payload.min_trim_start_sec}
                      max={payload.max_trim_start_sec}
                      value={trimStart}
                      onChange={(ev) => setTrimStart(ev.target.value)}
                      className="font-tabular h-9 rounded-lg"
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="trim-end-input"
                      className="text-xs font-medium text-muted-foreground"
                    >
                      {t("trimEnd")}
                    </label>
                    <Input
                      id="trim-end-input"
                      type="number"
                      step="0.5"
                      min={payload.min_trim_end_sec}
                      max={payload.max_trim_end_sec}
                      value={trimEnd}
                      onChange={(ev) => setTrimEnd(ev.target.value)}
                      className="font-tabular h-9 rounded-lg"
                    />
                  </div>
                </div>
                <p className="font-tabular text-[11px] text-muted-foreground">
                  {t("trimBounds", {
                    min: payload.min_trim_start_sec.toFixed(1),
                    max: payload.max_trim_end_sec.toFixed(1),
                  })}
                </p>
              </div>

              {/* Word-level Transcript Polish */}
              {payload.clip_words.length > 0 && (
                <div className="space-y-2.5 border-t border-border/80 pt-4">
                  <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                    {t("wordsHeading")}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {payload.clip_words.map((word) => {
                      const key = `${word.start_ms}:${word.end_ms}`;
                      const currentText = editedWords[key] ?? word.text;
                      const modified = currentText.trim() !== word.orig_word;
                      if (editingWordKey === key) {
                        return (
                          <input
                            key={key}
                            type="text"
                            autoFocus
                            aria-label={t("wordInputLabel")}
                            value={currentText}
                            onChange={(ev) =>
                              setEditedWords((prev) => ({
                                ...prev,
                                [key]: ev.target.value,
                              }))
                            }
                            onBlur={() => setEditingWordKey(null)}
                            onKeyDown={(ev) => {
                              if (ev.key === "Enter" || ev.key === "Escape") {
                                setEditingWordKey(null);
                              }
                            }}
                            className="h-7 w-24 rounded border border-primary bg-background px-1.5 text-xs text-foreground outline-none"
                          />
                        );
                      }
                      return (
                        <button
                          key={key}
                          type="button"
                          onClick={() => setEditingWordKey(key)}
                          className={cn(
                            "rounded border px-2 py-0.5 text-xs transition-colors",
                            modified
                              ? "border-primary bg-accent font-medium text-primary"
                              : "border-border bg-card text-foreground hover:border-primary/50"
                          )}
                        >
                          {currentText}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        <div className="border-t border-border px-5 py-4">
          <Button
            type="button"
            size="lg"
            disabled={loading || saving || !payload}
            onClick={() => void handleSaveAndUpdate()}
            className="cta-pill h-11 w-full font-semibold hover:bg-[var(--primary-hover)]"
          >
            {saving && <Loader2 className="size-4 animate-spin" />}
            <span>{saving ? t("savingAction") : t("saveAndUpdate")}</span>
          </Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}
