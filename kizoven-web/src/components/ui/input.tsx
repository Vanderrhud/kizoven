import * as React from "react";
import { Input as InputPrimitive } from "@base-ui/react/input";
import { cn } from "@/lib/utils";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <InputPrimitive
      type={type}
      data-slot="input"
      className={cn(
        "h-10 max-sm:h-11 w-full min-w-0 rounded-[6px] border border-border-strong bg-surface-1 px-3 py-2 text-[14px] leading-[20px] max-sm:text-[16px] text-foreground shadow-[var(--elevation-1)] transition-colors outline-none placeholder:text-muted-foreground",
        "focus-visible:border-border-selected focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-border-selected",
        "disabled:pointer-events-none disabled:cursor-not-allowed disabled:border-border disabled:bg-surface-3 disabled:text-muted-foreground disabled:opacity-100",
        "aria-invalid:border-status-error",
        "file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-foreground",
        className
      )}
      {...props}
    />
  );
}

export { Input };
