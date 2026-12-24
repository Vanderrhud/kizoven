"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import {
  LOCALE_COOKIE_NAME,
  LOCALE_LABELS,
  SUPPORTED_LOCALES,
  type AppLocale,
} from "@/i18n/config";
import { cn } from "@/lib/utils";

function writeLocaleCookie(next: AppLocale) {
  const doc = globalThis.document;
  if (!doc) return;
  doc.cookie = `${LOCALE_COOKIE_NAME}=${next}; path=/; max-age=31536000; samesite=lax`;
}

interface LocaleSwitcherProps {
  className?: string;
}

export function LocaleSwitcher({ className }: LocaleSwitcherProps) {
  const router = useRouter();
  const locale = useLocale() as AppLocale;
  const t = useTranslations("header");
  const [pending, startTransition] = React.useTransition();

  function selectLocale(next: AppLocale) {
    if (next === locale) return;
    writeLocaleCookie(next);
    startTransition(() => {
      router.refresh();
    });
  }

  return (
    <div
      role="group"
      aria-label={t("switchLocale")}
      className={cn(
        "inline-flex items-center rounded-[6px] border border-border-strong bg-surface-2 p-0.5",
        className
      )}
    >
      {SUPPORTED_LOCALES.map((item) => {
        const active = item === locale;
        return (
          <button
            key={item}
            type="button"
            disabled={pending}
            aria-pressed={active}
            onClick={() => selectLocale(item)}
            className={cn(
              "font-control inline-flex h-7 max-sm:min-h-9 min-w-[34px] cursor-pointer items-center justify-center rounded-[4px] px-2 text-[12px] leading-none font-bold transition-colors",
              active
                ? "border border-border-selected bg-surface-1 text-foreground"
                : "border border-transparent text-muted-foreground hover:text-foreground"
            )}
          >
            {LOCALE_LABELS[item]}
          </button>
        );
      })}
    </div>
  );
}
