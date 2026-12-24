import { cn } from "@/lib/utils";

interface KizovenLogoProps {
  compact?: boolean;
  className?: string;
}

export function KizovenLogo({ compact = false, className }: KizovenLogoProps) {
  return (
    <span className={cn("inline-flex items-center gap-2.5 select-none", className)}>
      <svg
        width="24"
        height="24"
        viewBox="0 0 32 32"
        fill="none"
        aria-hidden="true"
        className="shrink-0"
      >
        <rect width="32" height="32" rx="6" fill="#111216" />
        <rect x="6" y="6" width="5" height="5" fill="#F2F3F5" />
        <rect x="6" y="13.5" width="5" height="5" fill="#F2F3F5" />
        <rect x="6" y="21" width="5" height="5" fill="#F2F3F5" />
        <rect x="13.5" y="13.5" width="5" height="5" fill="#6325E8" />
        <rect x="21" y="6" width="5" height="5" fill="#BCF000" />
        <rect x="21" y="21" width="5" height="5" fill="#F2F3F5" />
      </svg>
      {!compact && (
        <span className="font-display-wide text-[20px] leading-none font-extrabold tracking-[-0.02em] text-foreground">
          KIZOVEN
        </span>
      )}
    </span>
  );
}
