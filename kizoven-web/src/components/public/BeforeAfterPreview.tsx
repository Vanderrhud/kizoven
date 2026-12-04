"use client";

import * as React from "react";
import { MoveHorizontal, Sparkles } from "lucide-react";
import { useTranslations } from "next-intl";
import { BorderBeam } from "@/components/ui/border-beam";

export function BeforeAfterPreview() {
  const t = useTranslations("imageUpscalerPage");
  const [split, setSplit] = React.useState(52);

  return (
    <div className="w-full space-y-3">
      <div className="studio-stage relative aspect-[16/10] w-full overflow-hidden bg-slate-950 text-white select-none">
        <BorderBeam
          size={160}
          duration={8}
          borderWidth={1.5}
          colorFrom="#3B82F6"
          colorTo="#93C5FD"
        />
        {/* Sharp 4x Layer (Right / Full background) */}
        <div className="absolute inset-0 flex flex-col justify-between bg-slate-950 p-5">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_55%_45%,rgba(59,130,246,0.32),transparent_62%)]"
          />
          <div className="relative flex items-center justify-end">
            <span className="inline-flex items-center gap-1 font-tabular text-[11px] font-semibold text-primary uppercase">
              <Sparkles className="size-3" />
              {t("afterTag")}
            </span>
          </div>

          <div className="relative flex flex-1 items-center justify-center">
            <svg
              viewBox="0 0 220 120"
              className="h-32 w-56 text-white"
              aria-hidden="true"
            >
              <circle
                cx="110"
                cy="44"
                r="24"
                fill="rgba(59,130,246,0.22)"
                stroke="#3B82F6"
                strokeWidth="2.5"
              />
              <path
                d="M66 106 C66 80 154 80 154 106"
                fill="rgba(255,255,255,0.12)"
                stroke="#F8FAFC"
                strokeWidth="2.5"
                strokeLinecap="round"
              />
              <circle cx="101" cy="40" r="2.5" fill="#F8FAFC" />
              <circle cx="119" cy="40" r="2.5" fill="#F8FAFC" />
              <path
                d="M101 51 Q110 58 119 51"
                fill="none"
                stroke="#F8FAFC"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </div>

          <div className="relative flex items-center justify-end font-tabular text-xs text-slate-200">
            1920 × 1200
          </div>
        </div>

        {/* Low-Res Before Layer (Left clipped by slider %) */}
        <div
          className="absolute inset-0 flex flex-col justify-between bg-slate-900 p-5"
          style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }}
        >
          <div className="flex items-center justify-start">
            <span className="font-tabular text-[11px] font-medium text-slate-400 uppercase">
              {t("beforeTag")}
            </span>
          </div>

          <div className="flex flex-1 items-center justify-center blur-[2.5px] opacity-80">
            <svg
              viewBox="0 0 220 120"
              className="h-32 w-56 text-slate-300"
              aria-hidden="true"
            >
              <circle
                cx="110"
                cy="44"
                r="24"
                fill="rgba(148,163,184,0.22)"
                stroke="#94A3B8"
                strokeWidth="3"
              />
              <path
                d="M66 106 C66 80 154 80 154 106"
                fill="rgba(148,163,184,0.12)"
                stroke="#94A3B8"
                strokeWidth="3"
                strokeLinecap="round"
              />
            </svg>
          </div>

          <div className="flex items-center justify-start font-tabular text-xs text-slate-400">
            480 × 300
          </div>
        </div>

        {/* Hairline Vertical Split Handle */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 w-px bg-primary"
          style={{ left: `${split}%` }}
        >
          <div className="absolute top-1/2 left-1/2 flex size-8 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border border-primary bg-slate-950 text-white shadow-md">
            <MoveHorizontal className="size-4 text-primary" />
          </div>
        </div>

        {/* Accessible Range Overlay */}
        <input
          type="range"
          min={10}
          max={90}
          value={split}
          onChange={(ev) => setSplit(Number(ev.target.value))}
          aria-label={t("sliderLabel")}
          className="absolute inset-0 z-10 h-full w-full cursor-ew-resize opacity-0"
        />
      </div>

      <p className="text-center font-tabular text-xs text-muted-foreground">
        {t("sliderLabel")} ({split}%)
      </p>
    </div>
  );
}
