import * as React from "react";
import { cn } from "@/lib/utils";

function Textarea({
  className,
  ...props
}: React.ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "min-h-[96px] w-full min-w-0 resize-y rounded-[6px] border border-border-strong bg-surface-1 p-3 text-[14px] leading-[20px] max-sm:text-[16px] text-foreground shadow-[var(--elevation-1)] transition-colors outline-none placeholder:text-muted-foreground",
        "focus-visible:border-border-selected focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-border-selected",
        "disabled:pointer-events-none disabled:cursor-not-allowed disabled:border-border disabled:bg-surface-3 disabled:text-muted-foreground disabled:opacity-100",
        "aria-invalid:border-status-error",
        className
      )}
      {...props}
    />
  );
}

export { Textarea };
