import * as React from "react";
import { cn } from "@/lib/utils";

interface DisplayPanelProps extends React.ComponentProps<"section"> {
  eyebrow?: string;
  statusLabel?: string;
  statusTone?: "idle" | "active" | "warning" | "success" | "error";
  rightSlot?: React.ReactNode;
  showGrid?: boolean;
  corners?: boolean;
}

const STATUS_DOT: Record<NonNullable<DisplayPanelProps["statusTone"]>, string> = {
  idle: "bg-display-muted",
  active: "bg-display-accent",
  warning: "bg-[#f4c16c]",
  success: "bg-[#71d9a5]",
  error: "bg-[#ff8b83]",
};

export function DisplayPanel({
  eyebrow,
  statusLabel,
  statusTone = "idle",
  rightSlot,
  showGrid = false,
  corners = true,
  className,
  children,
  ...props
}: DisplayPanelProps) {
  return (
    <section
      data-slot="display-panel"
      className={cn(
        "kz-display relative overflow-hidden",
        showGrid && "kz-display-grid",
        className
      )}
      {...props}
    >
      {corners && (
        <>
          <span
            aria-hidden="true"
            className="pointer-events-none absolute top-2 left-2 size-2 border-t border-l border-display-muted/45"
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute top-2 right-2 size-2 border-t border-r border-display-muted/45"
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute bottom-2 left-2 size-2 border-b border-l border-display-muted/45"
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute right-2 bottom-2 size-2 border-r border-b border-display-muted/45"
          />
        </>
      )}

      {(eyebrow || statusLabel || rightSlot) && (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-display-border bg-display-surface/90 px-4 py-2.5">
          <div className="flex items-center gap-2.5">
            {eyebrow && (
              <span className="font-mono-tabular text-[11px] leading-[16px] font-medium tracking-[0.06em] text-display-muted uppercase">
                {eyebrow}
              </span>
            )}
            {statusLabel && (
              <span className="inline-flex items-center gap-1.5 rounded-[2px] border border-display-border bg-display-bg px-2 py-0.5 font-mono-tabular text-[11px] leading-[16px] font-medium text-display-text">
                <span
                  aria-hidden="true"
                  className={cn("size-1.5 rounded-full", STATUS_DOT[statusTone])}
                />
                {statusLabel}
              </span>
            )}
          </div>
          {rightSlot && <div className="flex items-center gap-2">{rightSlot}</div>}
        </header>
      )}

      <div className="relative p-4 sm:p-5">{children}</div>
    </section>
  );
}
