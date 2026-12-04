"use client";

import * as React from "react";
import { Link2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { Input } from "@/components/ui/input";
import { ShimmerButton } from "@/components/ui/shimmer-button";

interface VideoUrlHandoffFormProps {
  appUrl: string;
}

function normalizeHttpUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : `https://${trimmed}`;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    if (!parsed.hostname || !parsed.hostname.includes(".")) {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

export function VideoUrlHandoffForm({ appUrl }: VideoUrlHandoffFormProps) {
  const t = useTranslations("videoClipperPage");
  const [url, setUrl] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);

  function handleSubmit(ev: React.FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    const valid = normalizeHttpUrl(url);
    if (!valid) {
      setError(t("urlInvalid"));
      return;
    }
    setError(null);
    const target = `${appUrl.replace(/\/+$/, "")}/clipper?url=${encodeURIComponent(valid)}`;
    window.location.href = target;
  }

  return (
    <div className="w-full max-w-xl space-y-3">
      <form
        onSubmit={handleSubmit}
        noValidate
        className="flex flex-col gap-2.5 sm:flex-row sm:items-center"
      >
        <div className="relative flex-1">
          <Link2 className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-primary" />
          <Input
            type="url"
            value={url}
            onChange={(ev) => {
              setUrl(ev.target.value);
              if (error) setError(null);
            }}
            placeholder={t("urlPlaceholder")}
            aria-label={t("urlPlaceholder")}
            className="h-11 rounded-full border-border/80 bg-card pl-10 text-sm shadow-none focus-visible:border-primary"
          />
        </div>
        <ShimmerButton
          type="submit"
          background="#3B82F6"
          shimmerColor="#dbeafe"
          borderRadius="9999px"
          shimmerDuration="2.6s"
          className="h-11 shrink-0 px-6 text-sm font-semibold shadow-[0_10px_28px_-8px_rgba(59,130,246,0.65)]"
        >
          <span>{t("urlAction")}</span>
        </ShimmerButton>
      </form>

      {error && (
        <p role="alert" className="text-xs font-medium text-destructive">
          {error}
        </p>
      )}

      <div>
        <a
          href={`${appUrl.replace(/\/+$/, "")}/clipper`}
          className="text-xs font-medium text-muted-foreground transition-colors hover:text-primary"
        >
          {t("uploadFallback")}
        </a>
      </div>
    </div>
  );
}
