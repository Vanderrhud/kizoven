"use client";

import { Progress as ProgressPrimitive } from "@base-ui/react/progress";
import { cn } from "@/lib/utils";

interface ProgressProps extends Omit<ProgressPrimitive.Root.Props, "value"> {
  value?: number | null;
  size?: "sm" | "md";
  tone?: "primary" | "accent" | "success";
  indeterminate?: boolean;
}

function Progress({
  className,
  children,
  value = null,
  size = "sm",
  tone = "primary",
  indeterminate = false,
  ...props
}: ProgressProps) {
  return (
    <ProgressPrimitive.Root
      value={indeterminate ? null : value}
      data-slot="progress"
      className={cn("flex w-full flex-col gap-1.5", className)}
      {...props}
    >
      {children}
      <ProgressTrack size={size}>
        {indeterminate ? (
          <div
            data-slot="progress-indicator"
            className={cn(
              "kz-progress-indeterminate h-full w-1/3 rounded-[2px]",
              tone === "accent"
                ? "bg-display-accent"
                : tone === "success"
                  ? "bg-status-success"
                  : "bg-primary-emphasis"
            )}
          />
        ) : (
          <ProgressIndicator tone={tone} />
        )}
      </ProgressTrack>
    </ProgressPrimitive.Root>
  );
}

function ProgressTrack({
  className,
  size = "sm",
  ...props
}: ProgressPrimitive.Track.Props & { size?: "sm" | "md" }) {
  return (
    <ProgressPrimitive.Track
      className={cn(
        "relative flex w-full items-center overflow-hidden rounded-[2px] bg-surface-3",
        size === "md" ? "h-2" : "h-1",
        className
      )}
      data-slot="progress-track"
      {...props}
    />
  );
}

function ProgressIndicator({
  className,
  tone = "primary",
  ...props
}: ProgressPrimitive.Indicator.Props & {
  tone?: "primary" | "accent" | "success";
}) {
  return (
    <ProgressPrimitive.Indicator
      data-slot="progress-indicator"
      className={cn(
        "h-full rounded-[2px] transition-[width] duration-[180ms] ease-[var(--ease-standard)]",
        tone === "accent"
          ? "bg-display-accent"
          : tone === "success"
            ? "bg-status-success"
            : "bg-primary-emphasis",
        className
      )}
      {...props}
    />
  );
}

function ProgressLabel({
  className,
  ...props
}: ProgressPrimitive.Label.Props) {
  return (
    <ProgressPrimitive.Label
      className={cn("text-[12px] leading-[16px] font-medium", className)}
      data-slot="progress-label"
      {...props}
    />
  );
}

function ProgressValue({
  className,
  ...props
}: ProgressPrimitive.Value.Props) {
  return (
    <ProgressPrimitive.Value
      className={cn(
        "font-mono-tabular ml-auto text-[12px] leading-[16px] text-muted-foreground",
        className
      )}
      data-slot="progress-value"
      {...props}
    />
  );
}

export {
  Progress,
  ProgressTrack,
  ProgressIndicator,
  ProgressLabel,
  ProgressValue,
};
